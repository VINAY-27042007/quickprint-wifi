import hashlib
import hmac
import os
import re
import time
import uuid
from collections import deque
from pathlib import Path
from flask import Flask, jsonify, request, send_file
from PIL import Image
import razorpay

UPLOAD_DIR = Path("uploads")
UPLOAD_DIR.mkdir(exist_ok=True)

SHOP_NAME = os.getenv("SHOP_NAME", "QuickPrint Wi-Fi")
UPI_ID = os.getenv("UPI_ID", "8184839427@ybl")
PRINTER_NAME = os.getenv("PRINTER_NAME", "HPB84BD9 (HP DeskJet 4530 series)")
STATION_URL = os.getenv("STATION_URL", "https://quickprint-wifi.onrender.com")

# Optional bank transfer details (set via Render Environment Variables, NOT in GitHub)
BANK_HOLDER = os.getenv("BANK_HOLDER", "")
BANK_NAME = os.getenv("BANK_NAME", "")
BANK_ACCOUNT = os.getenv("BANK_ACCOUNT", "")
BANK_IFSC = os.getenv("BANK_IFSC", "")

DEMO_MODE = os.getenv("DEMO_MODE", "true").lower() == "true"
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
WORKER_TOKEN = os.getenv("WORKER_TOKEN", "00000000")

RAZORPAY_READY = bool(RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET)
rzp_client = razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET)) if (not DEMO_MODE and RAZORPAY_READY) else None

app = Flask(__name__)

# In-memory job store (for multi-worker production, replace with SQLite/Redis)
jobs = {}
job_queue = deque()
kiosk_state = {
    "status": "idle",        # idle | printing | completed | error
    "message": "Ready for the next customer.",
    "updated_at": time.time(),
}


def count_pdf_pages(pdf_path: Path, fallback: int = 1) -> int:
    try:
        from pypdf import PdfReader
        return max(1, len(PdfReader(str(pdf_path)).pages))
    except Exception:
        try:
            raw = pdf_path.read_bytes().decode("latin1", errors="ignore")
            hits = re.findall(r"/Type\s*/Page[^s]", raw)
            if hits:
                return len(hits)
        except Exception:
            pass
    return max(1, fallback)


def prepare_printable_pages(src: Path, color: str) -> list:
    """Converts uploaded PDFs/images into HP-compatible JPEG pages (fixes IPP 0x040A!)."""
    ext = src.suffix.lower()
    out_paths = []
    if ext == ".pdf":
        try:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(str(src))
            for i in range(len(pdf)):
                page = pdf[i]
                img = page.render(scale=2.0).to_pil().convert("L" if color == "bw" else "RGB")
                out = src.with_name(f"{src.stem}_p{i}.jpg")
                img.convert("RGB").save(out, "JPEG", quality=92)
                out_paths.append(str(out))
            pdf.close()
            src.unlink(missing_ok=True)
            if out_paths:
                return out_paths
        except Exception:
            return [str(src)]
    if ext in {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}:
        img = Image.open(src).convert("L" if color == "bw" else "RGB")
        out = src.with_name(f"{src.stem}_p0.jpg")
        img.convert("RGB").save(out, "JPEG", quality=92)
        try:
            src.unlink(missing_ok=True)
        except Exception:
            pass
        return [str(out)]
    return [str(src)]


def check_worker_auth() -> bool:
    auth = request.headers.get("Authorization", "")
    return auth == f"Bearer {WORKER_TOKEN}"


@app.get("/")
@app.get("/kiosk")
@app.get("/admin")
def serve_app():
    return send_file("smartprint_kiosk.html")


@app.get("/api/config")
def api_config():
    return jsonify({
        "shop_name": SHOP_NAME,
        "upi_id": UPI_ID,
        "printer_name": PRINTER_NAME,
        "station_url": STATION_URL,
        "bank_holder": BANK_HOLDER,
        "bank_name": BANK_NAME,
        "bank_account": BANK_ACCOUNT,
        "bank_ifsc": BANK_IFSC,
        "demo_mode": DEMO_MODE,
        "razorpay_ready": RAZORPAY_READY,
    })


@app.get("/api/kiosk-status")
def api_kiosk_status():
    return jsonify({
        "status": kiosk_state["status"],
        "message": kiosk_state["message"],
        "queued_count": len(job_queue),
        "updated_at": kiosk_state["updated_at"],
    })


@app.post("/api/create-order")
def create_order():
    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "No files uploaded"}), 400

    color = request.form.get("color", "bw")
    sides = request.form.get("sides", "single")
    copies = max(1, min(99, int(request.form.get("copies", 1))))
    client_pages = max(1, int(request.form.get("pages", 1)))

    job_id = uuid.uuid4().hex[:10]
    saved_paths = []
    server_pages = 0

    for idx, f in enumerate(files):
        ext = Path(f.filename or "file.pdf").suffix.lower() or ".pdf"
        dest = UPLOAD_DIR / f"{job_id}_{idx}{ext}"
        f.save(dest)
        page_paths = prepare_printable_pages(dest, color)
        saved_paths.extend(page_paths)
        server_pages += len(page_paths)

    pages = max(server_pages, 1) if server_pages > 0 else client_pages
    rate = 10 if color == "color" else 2
    amount_inr = pages * copies * rate

    job_meta = {
        "job_id": job_id,
        "paths": saved_paths,
        "color": color,
        "sides": sides,
        "copies": copies,
        "pages": pages,
        "amount_inr": amount_inr,
        "status": "pending_payment",
        "created_at": time.time(),
    }

    if DEMO_MODE:
        jobs[job_id] = job_meta
        return jsonify({
            "demo": True,
            "job_id": job_id,
            "amount_inr": amount_inr,
            "pages": pages,
        })

    if not rzp_client:
        return jsonify({
            "error": "Live payment mode is on, but RAZORPAY_KEY_ID or RAZORPAY_KEY_SECRET is missing in Render Environment Variables."
        }), 500

    order = rzp_client.order.create({
        "amount": amount_inr * 100,
        "currency": "INR",
        "receipt": f"QP-{job_id}",
        "payment_capture": 1,
    })
    job_meta["job_id"] = order["id"]
    jobs[order["id"]] = job_meta
    return jsonify({
        "demo": False,
        "job_id": order["id"],
        "razorpay_order_id": order["id"],
        "razorpay_key_id": RAZORPAY_KEY_ID,
        "amount_paise": order["amount"],
        "amount_inr": amount_inr,
        "pages": pages,
    })


@app.post("/api/verify-and-print")
def verify_and_print():
    data = request.get_json(force=True) or {}
    job_id = data.get("job_id")
    job = jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job not found"}), 404

    if job["status"] in {"queued", "printing", "completed"}:
        return jsonify({"status": job["status"], "printer": PRINTER_NAME, "amount_inr": job["amount_inr"]})

    if not DEMO_MODE:
        body = f"{data.get('razorpay_order_id', '')}|{data.get('razorpay_payment_id', '')}".encode()
        expected = hmac.new(RAZORPAY_KEY_SECRET.encode(), body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, data.get("razorpay_signature", "")):
            return jsonify({"error": "Invalid Razorpay signature"}), 400

    job["status"] = "queued"
    job_queue.append(job_id)
    kiosk_state["status"] = "printing"
    kiosk_state["message"] = f"Queued {job['pages'] * job['copies']} page(s) ({job['color'].upper()}, {job['sides']})."
    kiosk_state["updated_at"] = time.time()

    return jsonify({
        "status": "queued",
        "printer": PRINTER_NAME,
        "amount_inr": job["amount_inr"],
    })


@app.get("/api/next-job")
def next_job():
    if not check_worker_auth():
        return jsonify({"error": "Unauthorized"}), 401
    if not job_queue:
        return jsonify({"job": None})

    job_id = job_queue.popleft()
    job = jobs.get(job_id)
    if not job:
        return jsonify({"job": None})

    job["status"] = "printing"
    return jsonify({
        "job": {
            "job_id": job_id,
            "file_count": len(job["paths"]),
            "color": job["color"],
            "sides": job["sides"],
            "copies": job["copies"],
            "pages": job["pages"],
            "amount_inr": job["amount_inr"],
        }
    })


@app.get("/api/job-file/<job_id>/<int:index>")
def job_file(job_id, index):
    if not check_worker_auth():
        return jsonify({"error": "Unauthorized"}), 401
    job = jobs.get(job_id)
    if not job or index < 0 or index >= len(job["paths"]):
        return jsonify({"error": "File not found"}), 404
    return send_file(job["paths"][index], as_attachment=True)


@app.post("/api/job-status/<job_id>")
def update_job_status(job_id):
    if not check_worker_auth():
        return jsonify({"error": "Unauthorized"}), 401
    data = request.get_json(force=True) or {}
    status = data.get("status", "completed")
    message = data.get("message", "")

    job = jobs.get(job_id)
    if job:
        job["status"] = status
        if status == "completed":
            for p_str in job["paths"]:
                try:
                    Path(p_str).unlink(missing_ok=True)
                except Exception:
                    pass

    kiosk_state["status"] = status
    kiosk_state["message"] = message or ("Please collect your printed pages!" if status == "completed" else "")
    kiosk_state["updated_at"] = time.time()
    return jsonify({"ok": True})


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port)
