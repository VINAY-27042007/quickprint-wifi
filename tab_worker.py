"""
QuickPrint Termux Worker for Lenovo Tab M10 + HP DeskJet 4530 series.
Sends verified paid jobs over Wi-Fi IPP 2.0 using pure Python (zero pip installs on Android).
Supports image/jpeg (native on HP DeskJet 4530!), image/png, and application/pdf.
"""
import json
import os
import struct
import time
import urllib.error
import urllib.request
from pathlib import Path

CLOUD_URL = os.getenv("CLOUD_URL", "https://quickprint-wifi.onrender.com").rstrip("/")
WORKER_TOKEN = os.getenv("WORKER_TOKEN", "00000000")
PRINTER_IP = os.getenv("PRINTER_IP", "192.168.31.206")
PRINTER_IPP_URL = f"http://{PRINTER_IP}:631/ipp/print"
POLL_SECONDS = 3

TMP_DIR = Path("tmp_jobs")
TMP_DIR.mkdir(exist_ok=True)


def detect_mime(data: bytes) -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"%PDF"):
        return "application/pdf"
    return "image/jpeg"


def _ipp_attr(tag: int, name: str, value: bytes) -> bytes:
    nb = name.encode("utf-8")
    return struct.pack(">BH", tag, len(nb)) + nb + struct.pack(">H", len(value)) + value


def build_ipp_print_job(doc_bytes: bytes, doc_format: str, color: str, sides: str, copies: int, job_name: str) -> bytes:
    # IPP 2.0, operation Print-Job (0x0002), request-id 1
    header = struct.pack(">BBHI", 2, 0, 0x0002, 1)

    op_attrs = b"\x01"  # operation-attributes-tag
    op_attrs += _ipp_attr(0x47, "attributes-charset", b"utf-8")
    op_attrs += _ipp_attr(0x48, "attributes-natural-language", b"en")
    op_attrs += _ipp_attr(0x45, "printer-uri", f"ipp://{PRINTER_IP}:631/ipp/print".encode("utf-8"))
    op_attrs += _ipp_attr(0x42, "requesting-user-name", b"quickprint")
    op_attrs += _ipp_attr(0x42, "job-name", job_name.encode("utf-8")[:64])
    op_attrs += _ipp_attr(0x49, "document-format", doc_format.encode("utf-8"))

    job_attrs = b"\x02"  # job-attributes-tag
    job_attrs += _ipp_attr(0x21, "copies", struct.pack(">i", max(1, copies)))
    if doc_format == "application/pdf":
        sides_val = b"two-sided-long-edge" if sides == "double" else b"one-sided"
        job_attrs += _ipp_attr(0x44, "sides", sides_val)
    color_val = b"color" if color == "color" else b"monochrome"
    job_attrs += _ipp_attr(0x44, "print-color-mode", color_val)

    return header + op_attrs + job_attrs + b"\x03" + doc_bytes


def send_doc_ipp(file_path: Path, color: str, sides: str, copies: int, job_name: str):
    doc_bytes = file_path.read_bytes()
    doc_format = detect_mime(doc_bytes)
    payload = build_ipp_print_job(doc_bytes, doc_format, color, sides, copies, job_name)
    req = urllib.request.Request(
        PRINTER_IPP_URL,
        data=payload,
        headers={"Content-Type": "application/ipp"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        raw = resp.read()
        if len(raw) >= 4:
            status_code = struct.unpack(">H", raw[2:4])[0]
            if status_code >= 0x0100:
                raise RuntimeError(f"HP printer returned IPP status 0x{status_code:04X} (sent {doc_format})")
    return doc_format


def api_json(path: str, method: str = "GET", body: dict = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Authorization": f"Bearer {WORKER_TOKEN}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{CLOUD_URL}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_file(url: str, dest: Path):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {WORKER_TOKEN}"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        dest.write_bytes(resp.read())


def run():
    print(f"[QuickPrint Tab Worker v2] Polling {CLOUD_URL} -> HP Printer {PRINTER_IPP_URL}")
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
                local_file = TMP_DIR / f"{job_id}_{idx}.bin"
                download_file(f"{CLOUD_URL}/api/job-file/{job_id}/{idx}", local_file)
                fmt = send_doc_ipp(local_file, color, sides, copies, f"QP-{job_id}-{idx}")
                print(f"   [OK] Sent page {idx + 1}/{count} as {fmt}")
                local_file.unlink(missing_ok=True)

            api_json(
                f"/api/job-status/{job_id}",
                method="POST",
                body={"status": "completed", "message": "Done! Please collect your copy from the output tray."},
            )
            print(f"   [DONE] Job {job_id} printed on HP DeskJet 4530!")
        except Exception as exc:
            print(f"   [ERR] {exc}")
            time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    run()
