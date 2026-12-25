# QuickPrint Wi-Fi — Lenovo Tab M10 (SIM/LTE) + HP DeskJet 4530 Setup

## 1. Deploy the Cloud Server (Free on Render)
1. Upload `cloud_server.py`, `smartprint_kiosk.html`, `requirements.txt`, and `render.yaml` to a GitHub repo.
2. Create a new **Blueprint / Web Service** on Render pointing to that repo.
3. Copy your permanent URL (e.g. `https://quickprint-wifi.onrender.com`) and the generated `WORKER_TOKEN`.
4. Test first with `DEMO_MODE=true`. When ready for live UPI, set `DEMO_MODE=false`, `RAZORPAY_KEY_ID`, and `RAZORPAY_KEY_SECRET`.

## 2. Connect HP DeskJet 4530 to Lenovo Tab M10 Hotspot
1. Turn on **Mobile Hotspot** on the Lenovo Tab M10 (SIM 4G data). Set auto-off to **Never**.
2. Connect **HP DeskJet 4530 (`HPB84BD9`)** to that hotspot Wi-Fi.
3. Open **Connected devices** in Hotspot settings and note the HP printer's IP address (e.g. `192.168.43.100`).

## 3. Run the Print Worker in Termux (on Lenovo Tab M10)
1. Install **Termux** from F-Droid (not Play Store).
2. Set **Battery > Unrestricted** for Termux and run:
   ```bash
   pkg update && pkg install python -y
   termux-wake-lock
   export CLOUD_URL="https://your-quickprint-app.onrender.com"
   export WORKER_TOKEN="your-worker-token"
   export PRINTER_IP="192.168.43.100"
   python tab_worker.py
   ```

## 4. Open the Kiosk Screen on Lenovo Tab M10
1. Open your permanent `https://...onrender.com` URL in Chrome or **Fully Kiosk Browser**.
2. Go to **Setup** > save your Shop Name, UPI ID, and **HPB84BD9 (HP DeskJet 4530 series)**.
3. Go to **Station QR** > paste your permanent URL.
4. Go to **Kiosk Screen** > tap **Full Screen**!
