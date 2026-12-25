"""
QuickPrint Termux Worker for Lenovo Tab M10 (LTE/SIM) + HP DeskJet 4530 series.
Polls your cloud server for verified paid jobs and sends them directly to the HP printer
over Wi-Fi Hotspot using pure-Python IPP (no CUPS installation required on Android).
"""
import os
import struct
import time
import urllib.request
import urllib.error
from pathlib import Path

CLOUD_URL = os.getenv("CLOUD_URL", "https://your-quickprint-app.onrender.com").rstrip("/")
WORKER_TOKEN = os.getenv("WORKER_TOKEN", "change-this-secret-token")
PRINTER_IP = os.getenv("PRINTER_IP", "192.168.43.100")  # Check Connected Devices in Hotspot settings
PRINTER_IPP_URL = f"http://{PRINTER_IP}:631/ipp/print"
POLL_SECONDS = 3

TMP_DIR = Path("tmp_jobs")
TMP_DIR.mkdir(exist_ok=True)


def _ipp_attr(tag: int, name: str, value: bytes) -> bytes:
    nb = name.encode("utf-8")
    return struct.pack(">BH", tag, len(nb)) + nb + struct.pack(">H", len(value)) + value


def build_ipp_print_job(pdf_bytes: bytes, color: str, sides: str, copies: int, job_name: str) -> bytes:
    """Builds a minimal IPP 1.1 Print-Job request supported by HP DeskJet 4530."""
    header = struct.pack(">BBHI", 1, 1, 0x0002, 1)  # IPP 1.1, op Print-Job (0x0002), req id 1

    op_attrs = b"\x01"  # operation-attributes-tag
    op_attrs += _ipp_attr(0x47, "attributes-charset", b"utf-8")
    op_attrs += _ipp_attr(0x48, "attributes-natural-language", b"en")
    op_attrs += _ipp_attr(0x45, "printer-uri", f"ipp://{PRINTER_IP}:631/ipp/print".encode("utf-8"))
    op_attrs += _ipp_attr(0x42, "requesting-user-name", b"quickprint")
    op_attrs += _ipp_attr(0x42, "job-name", job_name.encode("utf-8")[:64])
    op_attrs += _ipp_attr(0x49, "document-format", b"application/pdf")

    job_attrs = b"\x02"  # job-attributes-tag
    job_attrs += _ipp_attr(0x21, "copies", struct.pack(">i", max(1, copies)))
    sides_val = b"two-sided-long-edge" if sides == "double" else b"one-sided"
    job_attrs += _ipp_attr(0x44, "sides", sides_val)
    color_val = b"color" if color == "color" else b"monochrome"
    job_attrs += _ipp_attr(0x44, "print-color-mode", color_val)

    return header + op_attrs + job_attrs + b"\x03" + pdf_bytes


def send_pdf_ipp(pdf_path: Path, color: str, sides: str, copies: int, job_name: str):
    pdf_bytes = pdf_path.read_bytes()
    payload = build_ipp_print_job(pdf_bytes, color, sides, copies, job_name)
    req = urllib.request.Request(
        PRINTER_IPP_URL,
        data=payload,
        headers={"Content-Type": "application/ipp"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = resp.read()
        if len(raw) >= 4:
            status_code = struct.unpack(">H", raw[2:4])[0]
            if status_code >= 0x0100:
                raise RuntimeError(f"HP printer returned IPP status 0x{status_code:04X}")


def api_json(path: str, method: str = "GET", body: dict = None):
    import json
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {WORKER_TOKEN}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{CLOUD_URL}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_file(url: str, dest: Path):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {WORKER_TOKEN}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        dest.write_bytes(resp.read())


def run():
    print(f"[QuickPrint Tab Worker] Polling {CLOUD_URL} -> HP Printer {PRINTER_IPP_URL}")
    while True:
        try:
            data = api_json("/api/next-job")
            job = data.get("job")
            if not job:
                time.sleep(POLL_SECONDS)
                continue

            job_id = job["job_id"]
            color = job["color"]
            sides = job["sides"]
            copies = int(job["copies"])
            count = int(job["file_count"])

            print(f"-> Job {job_id}: {count} file(s), {color}, {sides}, {copies}x")
            api_json(
                f"/api/job-status/{job_id}",
                method="POST",
                body={
                    "status": "printing",
                    "message": f"Printing {job['pages'] * copies} page(s) ({color.upper()}, {sides}).",
                },
            )

            for idx in range(count):
                local_pdf = TMP_DIR / f"{job_id}_{idx}.pdf"
                download_file(f"{CLOUD_URL}/api/job-file/{job_id}/{idx}", local_pdf)
                send_pdf_ipp(local_pdf, color, sides, copies, f"QP-{job_id}-{idx}")
                local_pdf.unlink(missing_ok=True)

            api_json(
                f"/api/job-status/{job_id}",
                method="POST",
                body={"status": "completed", "message": "Done! Please collect your copy from the output tray."},
            )
            print(f"   [OK] Job {job_id} sent to HP DeskJet 4530.")
        except Exception as exc:
            print(f"   [ERR] {exc}")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    run()
