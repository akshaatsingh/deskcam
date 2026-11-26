# DeskCam — Wireless Phone Webcam (No Mobile App Needed)

[![CI](https://github.com/akshaatsingh/deskcam/actions/workflows/ci.yml/badge.svg)](https://github.com/akshaatsingh/deskcam/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/akshaatsingh/deskcam)](https://github.com/akshaatsingh/deskcam/releases/latest)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)

Turn any **iPhone or Android phone** into a smooth **60 FPS wireless virtual webcam** for Zoom, Google Meet, Microsoft Teams, Discord, and OBS Studio — **with zero mobile app installation** and real-time AI background blur & wallpapers.

---

## Screenshots

### Desktop App (Apple Pro Dark Mode)
![DeskCam Desktop UI](docs/screenshots/desktop_home.png)

### Real-Time Background Wallpapers & Blur
![DeskCam Wallpaper Picker](docs/screenshots/desktop_wallpaper.png)

### Mobile Web Client (No App Install Required)
<p align="center">
  <img src="docs/screenshots/mobile_ui.png" alt="DeskCam Mobile Web UI" width="320" />
</p>

---

## Features

- **Zero Mobile App Install:** Scan a QR code with your phone's built-in camera to open a full-screen mobile camera page over local HTTPS.
- **Smooth 60 FPS Streaming:** WebRTC (`aiortc`) with automatic low-latency WebSocket fallback, pipelined frame capture, and 60 FPS motion interpolation on 30 Hz front cameras.
- **Real-Time AI Background Blur & Wallpapers:** MediaPipe person segmentation with smoothed edges around hair and shoulders, adjustable blur strength, 4 built-in studio wallpapers, and custom image upload.
- **Phone Controls:** Front / Back camera switch, Flashlight toggle, Full Screen / Actual Frame view toggle, and Save Phone Battery (Eco) mode.
- **Virtual Webcam & OBS Support:** Outputs directly via `pyvirtualcam` (`OBS Virtual Camera` / `v4l2loopback`) plus a one-click **Pop Out Clean Feed** window for OBS Studio Window Capture.

---

## Download & One-Click Setup

### Option 1: Direct Installer (Easiest — Windows / macOS / Linux)
1. Go to the **[Releases](https://github.com/akshaatsingh/deskcam/releases/latest)** page of this repository.
2. Download the file for your OS:
   - **Windows:** `DeskCam-Setup-Windows.exe` (double-click to install, creates a Desktop icon) or `DeskCam-Portable-Windows.zip`
   - **macOS:** `DeskCam-macOS.zip`
   - **Linux:** `DeskCam-Linux.tar.gz`

> *Maintainer note:* Pushing a version tag (`git tag v1.0.0 && git push origin v1.0.0`) automatically builds and publishes these installers via [`.github/workflows/release.yml`](.github/workflows/release.yml).

### Option 2: Download ZIP & Run 1-Click Setup Script (No Terminal Knowledge Needed)

1. Click the green **`<> Code`** button on GitHub → **Download ZIP**, and extract the folder.
2. **Windows:** Double-click **`DeskCam-Setup.bat`**
   - Automatically creates a virtual environment, installs all dependencies, adds a **DeskCam** shortcut to your Desktop, and launches the app!
   - Next time, just double-click **`DeskCam-Start.bat`** (or the Desktop shortcut).
3. **macOS / Linux:**
   ```bash
   chmod +x setup.sh
   ./setup.sh
   ```

### Option 3: Manual Setup (Developers)

```powershell
# Windows PowerShell
git clone https://github.com/akshaatsingh/deskcam.git
cd deskcam
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py
```

```bash
# macOS / Linux
git clone https://github.com/akshaatsingh/deskcam.git
cd deskcam
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python main.py
```

---

## One-Time Virtual Camera Driver Setup

To appear as a selectable webcam inside Zoom, Google Meet, Microsoft Teams, and Discord:

- **Windows:** Install [OBS Studio](https://obsproject.com/download) (free). Its installer automatically registers **OBS Virtual Camera** (you do not need to keep OBS open).
- **macOS:** Install [OBS Studio](https://obsproject.com/download), open it once, and click **Start Virtual Camera** inside OBS to activate the macOS camera extension.
- **Linux:** Install and load `v4l2loopback`:
  ```bash
  sudo apt install v4l2loopback-dkms
  sudo modprobe v4l2loopback devices=1 video_nr=10 card_label="DeskCam" exclusive_caps=1
  ```

---

## How to Use (3 Simple Steps)

1. **Scan QR with Phone:**
   - Make sure your phone and PC are on the **same Wi-Fi network** (or connect your PC to your phone's **Mobile Hotspot**).
   - Scan the QR code shown in DeskCam (or click **Copy Link** / **Open Link**).
   - Accept the one-time local HTTPS security prompt on your phone, then tap **Start Camera**.
2. **Choose Background:**
   - Pick **Normal**, **Blur** (adjust **Blur Strength** slider), or **Wallpaper** (select a built-in background or click **+ Upload Your Own Image**).
   - Use **Rotate 90°** or **Mirror** beneath the Live Preview if needed.
3. **Turn On Virtual Cam:**
   - Click **Start Virtual Camera**, then select **OBS Virtual Camera** (or **DeskCam**) in Zoom, Google Meet, Microsoft Teams, Discord, or OBS Studio.
   - *(If Windows Application Control blocks `pyvirtualcam`, click **Pop Out Clean Feed** → capture **DeskCam Clean Feed** in OBS Studio → click **Start Virtual Camera** inside OBS.)*

---

## Troubleshooting (iPhone & Android)

- **Why is the same Wi-Fi required?**
  DeskCam streams video straight from your phone to your PC's local IP (`https://<LAN-IP>:8443`) for low latency and full privacy—no cloud server is used. If you don't have a router, turn on your **phone's Mobile Hotspot** and connect your PC to it.
- **iPhone (iOS Safari):**
  1. Turn off VPN or iCloud Private Relay if the page won't open.
  2. On the local HTTPS prompt, tap **Show Details → visit this website**.
  3. Allow **Camera** access (*Settings → Safari → Camera → Allow*).
- **Android (Chrome):**
  1. Pause any active VPN app.
  2. On the local HTTPS prompt, tap **Advanced → Proceed to ... (unsafe)**.
  3. Allow **Camera** access when prompted (or tap the icon left of the URL bar → *Permissions → Camera*).
- **Page doesn't load on office/campus Wi-Fi:**
  Public or institutional Wi-Fi networks often enable *Client Isolation*, blocking device-to-device traffic. Connect your PC to your phone's **Mobile Hotspot** instead, and allow Python through **Windows Defender Firewall** if asked.

---

## Architecture & Engineering Trade-Offs

```text
Phone Browser (Safari / Chrome)
   ├── WebRTC (aiortc) OR 60 FPS Pipelined WebSocket JPEG (wss://<LAN-IP>:8443/?token=...)
   ▼
FastAPI + Uvicorn (Local Self-Signed HTTPS via cryptography)
   ├── FrameBuffer (threading.Condition zero-sleep wakeup)
   ▼
VideoProcessor
   ├── Main frame path: Rotate/Flip + cv2.blendLinear SIMD composite
   ├── Async background thread: MediaPipe SelfieSegmenter (256px + temporal EMA + edge feather)
   ▼
Output Targets
   ├── Live Preview / Pop-Out Clean Feed (tk.Canvas + OpenCV RGB resize)
   └── Virtual Camera (pyvirtualcam 1280x720 @ 60 FPS)
```

### Key Design Decisions
- **WebRTC with Automatic WebSocket Fallback:** Mobile `getUserMedia()` requires HTTPS, so DeskCam generates a SAN-matched local certificate via `cryptography` on startup. WebRTC (`aiortc`) is preferred when supported, with automatic fallback to pipelined WebSocket JPEG streaming when corporate/OS policies (such as Windows Application Control) block native WebRTC DLLs.
- **Asynchronous Segmentation vs. Inline Inference:** Running MediaPipe synchronously on every frame capped blur/wallpaper output at ~21–30 FPS. Decoupling segmentation onto a background thread at `256px` while compositing at full frame rate via `cv2.blendLinear` keeps the main pipeline above **90+ FPS**.
- **`tk.Canvas` RGB Rendering vs. `CTkImage` RGBA:** Replacing per-frame PIL RGBA `putalpha` + `CTkImage` updates (`24.41 ms/frame`) with OpenCV resize + `ImageTk.PhotoImage` on `tk.Canvas` reduced desktop UI render time to **`3.67 ms/frame`**.

### Measured Local Performance (`960×540` input → `1280×720` output, CPU)

| Pipeline Stage | Frame Time | Throughput |
|---|---|---|
| `VideoProcessor` — Normal | `7.03 ms` | **142.2 FPS** |
| `VideoProcessor` — Blur | `10.97 ms` | **91.1 FPS** |
| `VideoProcessor` — Wallpaper | `8.54 ms` | **117.1 FPS** |
| Desktop `tk.Canvas` Preview Render | `3.67 ms` | **272.4 FPS** |

---

## Automated Tests

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest -v
```

---

## Limitations & Next Steps

- **Same Local Network Required:** Streams directly over LAN Wi-Fi / Mobile Hotspot without a cloud relay; institutional Wi-Fi with AP Client Isolation requires a phone hotspot.
- **Windows Smart App Control:** Blocks unsigned third-party `.pyd` binaries (`aiortc` / `pyvirtualcam`) on locked-down Windows 11 machines—handled via automatic WebSocket fallback and **Pop Out Clean Feed** + OBS Studio's signed Virtual Camera.
- **Next Steps:** Add GPU/DirectML execution provider option for MediaPipe and optional audio mic routing.

---

## Project Structure

```text
deskcam/
├── main.py                  # Desktop UI, QR pairing, processing loop & OBS Clean Feed
├── server.py                # Local HTTPS FastAPI server, self-signed SSL, WebRTC & WebSocket
├── video_processor.py       # Async MediaPipe segmentation, edge smoothing, blur & wallpapers
├── virtual_cam.py           # Cross-platform pyvirtualcam wrapper & driver diagnostics
├── ui_theme.py              # Apple Pro Dark Mode palette, status pills & modals
├── mobile_client.html       # Single-file full-screen mobile web camera client
├── requirements.txt         # Python dependencies
├── DeskCam-Setup.bat        # Windows 1-click installer & Desktop shortcut creator
├── DeskCam-Start.bat        # Windows 1-click launcher
├── setup.sh                 # macOS / Linux 1-click setup & launcher
├── deskcam.spec             # PyInstaller bundle configuration
├── installer.iss            # Inno Setup script for DeskCam-Setup-Windows.exe
├── .github/workflows/
│   └── release.yml          # GitHub Actions CI to build Windows/macOS/Linux releases
└── docs/screenshots/        # App screenshots for README
```
