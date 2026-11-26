"""Local HTTPS FastAPI server with self-signed SSL, QR session tokens, WebRTC, and WebSocket fallback."""

from __future__ import annotations

import asyncio
from collections import deque
import datetime
import ipaddress
import json
import logging
import secrets
import socket
import threading
import time
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

logger = logging.getLogger("deskcam.server")

try:
    from aiortc import RTCPeerConnection, RTCSessionDescription

    AIORTC_AVAILABLE = True
except Exception as exc:
    RTCPeerConnection = None  # type: ignore
    RTCSessionDescription = None  # type: ignore
    AIORTC_AVAILABLE = False
    logger.warning("aiortc unavailable (%s). Using WebSocket streaming.", exc)


def get_lan_ip() -> str:
    """Detect the active LAN IPv4 address via OS routing table."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()

    try:
        ip = socket.gethostbyname(socket.gethostname())
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return "127.0.0.1"


def find_available_port(preferred_port: int = 8443) -> int:
    for port in (preferred_port, 8444, 8445, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", port))
                return s.getsockname()[1]
            except OSError:
                continue
    return preferred_port


def _cert_valid_for_ip(cert_path: Path, lan_ip: str) -> bool:
    try:
        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        if cert.not_valid_after_utc - datetime.datetime.now(datetime.timezone.utc) < datetime.timedelta(days=7):
            return False
        san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        return lan_ip in {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
    except Exception:
        return False


def ensure_self_signed_cert(cert_dir: Path, lan_ip: str) -> tuple[Path, Path]:
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "deskcam_cert.pem"
    key_path = cert_dir / "deskcam_key.pem"

    if cert_path.exists() and key_path.exists() and _cert_valid_for_ip(cert_path, lan_ip):
        return cert_path, key_path

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "DeskCam Local")])
    san: list[x509.GeneralName] = [
        x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]
    if lan_ip != "127.0.0.1":
        san.append(x509.IPAddress(ipaddress.ip_address(lan_ip)))

    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


class FrameBuffer:
    """Thread-safe holder for the latest mobile camera frame with instant wakeups for 60+ FPS."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._frame_bgr: Optional[np.ndarray] = None
        self._seq = 0
        self._last_frame_at = 0.0
        self._transport = "none"
        self._paired_clients = 0
        self._camera_active = False
        self._battery_saver = False
        self._fps_times: deque[float] = deque(maxlen=150)

    def push_frame(self, frame_bgr: np.ndarray, transport: str) -> None:
        now = time.monotonic()
        with self._cond:
            self._frame_bgr = frame_bgr
            self._seq += 1
            self._last_frame_at = now
            self._transport = transport
            self._camera_active = True
            self._fps_times.append(now)
            cutoff = now - 1.0
            while self._fps_times and self._fps_times[0] < cutoff:
                self._fps_times.popleft()
            self._cond.notify_all()

    def wait_for_frame(self, last_seq: int, timeout: float = 0.016) -> tuple[int, Optional[np.ndarray]]:
        with self._cond:
            if self._seq == last_seq:
                self._cond.wait(timeout=timeout)
            return self._seq, self._frame_bgr

    def clear_stream(self) -> None:
        with self._cond:
            self._frame_bgr = None
            self._seq += 1
            self._camera_active = False
            self._transport = "none"
            self._fps_times.clear()
            self._cond.notify_all()

    def client_connected(self) -> None:
        with self._cond:
            self._paired_clients += 1

    def client_disconnected(self) -> None:
        with self._cond:
            self._paired_clients = max(0, self._paired_clients - 1)
            if self._paired_clients == 0:
                self._frame_bgr = None
                self._seq += 1
                self._camera_active = False
                self._transport = "none"
                self._fps_times.clear()
                self._cond.notify_all()

    def update_meta(self, *, camera_active: Optional[bool] = None, battery_saver: Optional[bool] = None) -> None:
        with self._cond:
            if camera_active is not None:
                self._camera_active = camera_active
                if not camera_active:
                    self._frame_bgr = None
                    self._seq += 1
                    self._transport = "none"
                    self._fps_times.clear()
                    self._cond.notify_all()
            if battery_saver is not None:
                self._battery_saver = battery_saver

    def get_latest(self) -> tuple[int, Optional[np.ndarray]]:
        with self._cond:
            return self._seq, self._frame_bgr

    def get_status(self) -> dict:
        now = time.monotonic()
        with self._cond:
            cutoff = now - 1.0
            while self._fps_times and self._fps_times[0] < cutoff:
                self._fps_times.popleft()
            live = self._camera_active and (now - self._last_frame_at) < 4.0
            return {
                "paired": self._paired_clients > 0,
                "streaming": live,
                "transport": self._transport if live else "none",
                "fps": len(self._fps_times) if live else 0,
                "battery_saver": self._battery_saver,
            }


class WebRTCOffer(BaseModel):
    sdp: str
    type: str


class MobileServer:
    """Manages local HTTPS server, short session token, WebRTC, and WebSocket video."""

    def __init__(self, html_path: Path, cert_dir: Path, preferred_port: int = 8443) -> None:
        self.html_path = html_path
        self.lan_ip = get_lan_ip()
        self.port = find_available_port(preferred_port)
        self.cert_path, self.key_path = ensure_self_signed_cert(cert_dir, self.lan_ip)

        self.frame_buffer = FrameBuffer()
        self._token_lock = threading.Lock()
        self._session_token = secrets.token_hex(3)

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._uvicorn: Optional[uvicorn.Server] = None
        self._thread: Optional[threading.Thread] = None
        self._pcs: set = set()
        self._tasks: set[asyncio.Task] = set()
        self._sockets: set[WebSocket] = set()
        self.app = self._build_app()

    @property
    def pairing_url(self) -> str:
        with self._token_lock:
            token = self._session_token
        return f"https://{self.lan_ip}:{self.port}/?token={token}"

    def _valid_token(self, token: Optional[str]) -> bool:
        if not token:
            return False
        with self._token_lock:
            return secrets.compare_digest(token.strip(), self._session_token)

    def reset_session(self) -> str:
        with self._token_lock:
            self._session_token = secrets.token_hex(3)
            new_token = self._session_token
        self.frame_buffer.clear_stream()
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._close_clients(4001), self._loop)
        return new_token

    async def _close_clients(self, code: int = 4001) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        for pc in list(self._pcs):
            try:
                await pc.close()
            except Exception:
                pass
        self._pcs.clear()
        for ws in list(self._sockets):
            try:
                await ws.close(code=code)
            except Exception:
                pass
        self._sockets.clear()

    def _build_app(self) -> FastAPI:
        app = FastAPI(title="DeskCam", docs_url=None, redoc_url=None)

        @app.get("/", response_class=HTMLResponse)
        async def index(token: Optional[str] = Query(default=None)):
            if not self._valid_token(token):
                return HTMLResponse(
                    content=(
                        "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
                        "<title>DeskCam — Link Expired</title>"
                        "<style>body{font-family:-apple-system,system-ui,sans-serif;background:#000;color:#f5f5f7;"
                        "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0;padding:24px;}"
                        ".card{max-width:380px;background:#1c1c1e;border:1px solid #38383a;border-radius:20px;"
                        "padding:24px;text-align:center;}h2{margin:0 0 8px;}p{color:#8e8e93;line-height:1.5;margin:0;}</style></head>"
                        "<body><div class='card'><h2>Pairing Link Expired</h2>"
                        "<p>Please scan the current QR code or copy the latest link from DeskCam on your PC.</p>"
                        "</div></body></html>"
                    ),
                    status_code=403,
                )
            return HTMLResponse(
                content=self.html_path.read_text(encoding="utf-8"),
                headers={"Cache-Control": "no-store, max-age=0"},
            )

        @app.get("/api/status")
        async def status(token: Optional[str] = Query(default=None)):
            if not self._valid_token(token):
                raise HTTPException(status_code=403, detail="Invalid pairing token")
            return JSONResponse({"ok": True, "webrtc_enabled": AIORTC_AVAILABLE})

        @app.post("/api/webrtc/offer")
        async def webrtc_offer(offer: WebRTCOffer, token: Optional[str] = Query(default=None)):
            if not self._valid_token(token):
                raise HTTPException(status_code=403, detail="Invalid pairing token")
            if not AIORTC_AVAILABLE:
                raise HTTPException(status_code=501, detail="WebRTC unavailable")

            pc = RTCPeerConnection()
            self._pcs.add(pc)

            @pc.on("connectionstatechange")
            async def on_state():
                if pc.connectionState in ("failed", "closed"):
                    self._pcs.discard(pc)
                    try:
                        await pc.close()
                    except Exception:
                        pass

            @pc.on("track")
            def on_track(track):
                if track.kind != "video":
                    return

                async def read_frames():
                    try:
                        while True:
                            frame = await track.recv()
                            self.frame_buffer.push_frame(frame.to_ndarray(format="bgr24"), "webrtc")
                    except Exception:
                        pass

                task = asyncio.create_task(read_frames())
                self._tasks.add(task)
                task.add_done_callback(lambda t: self._tasks.discard(t))

            await pc.setRemoteDescription(RTCSessionDescription(sdp=offer.sdp, type=offer.type))
            answer = await pc.createAnswer()
            await pc.setLocalDescription(answer)
            return JSONResponse({"sdp": pc.localDescription.sdp, "type": pc.localDescription.type})

        @app.websocket("/ws/control")
        async def ws_control(ws: WebSocket, token: Optional[str] = Query(default=None)):
            if not self._valid_token(token):
                await ws.close(code=4003)
                return
            await ws.accept()
            self._sockets.add(ws)
            self.frame_buffer.client_connected()
            try:
                while True:
                    msg = json.loads(await ws.receive_text())
                    mtype = msg.get("type")
                    if mtype == "camera_started":
                        self.frame_buffer.update_meta(camera_active=True, battery_saver=msg.get("batterySaver"))
                    elif mtype == "camera_stopped":
                        self.frame_buffer.update_meta(camera_active=False)
                    elif mtype == "battery_saver":
                        self.frame_buffer.update_meta(battery_saver=bool(msg.get("enabled")))
                    elif mtype in ("hello", "camera_updated"):
                        self.frame_buffer.update_meta(battery_saver=msg.get("batterySaver"))
            except (WebSocketDisconnect, Exception):
                pass
            finally:
                self._sockets.discard(ws)
                self.frame_buffer.client_disconnected()

        @app.websocket("/ws/video")
        async def ws_video(ws: WebSocket, token: Optional[str] = Query(default=None)):
            if not self._valid_token(token):
                await ws.close(code=4003)
                return
            await ws.accept()
            self._sockets.add(ws)
            try:
                while True:
                    data = await ws.receive_bytes()
                    bgr = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if bgr is not None:
                        self.frame_buffer.push_frame(bgr, "websocket")
            except (WebSocketDisconnect, Exception):
                pass
            finally:
                self._sockets.discard(ws)

        return app

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        ready = threading.Event()

        def _run():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._loop = loop
            server = uvicorn.Server(
                uvicorn.Config(
                    self.app,
                    host="0.0.0.0",
                    port=self.port,
                    ssl_certfile=str(self.cert_path),
                    ssl_keyfile=str(self.key_path),
                    log_level="warning",
                    access_log=False,
                )
            )
            self._uvicorn = server

            async def _serve():
                ready.set()
                await server.serve()

            try:
                loop.run_until_complete(_serve())
            finally:
                loop.run_until_complete(self._close_clients(1001))
                loop.close()

        self._thread = threading.Thread(target=_run, name="deskcam-https", daemon=True)
        self._thread.start()
        ready.wait(timeout=3.0)
        logger.info("Mobile HTTPS server running at %s", self.pairing_url)

    def stop(self) -> None:
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._close_clients(1001), self._loop)
        if self._uvicorn is not None:
            self._uvicorn.should_exit = True
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.5)
