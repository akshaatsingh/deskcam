"""Automated unit and integration tests for DeskCam."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server import FrameBuffer, MobileServer, ensure_self_signed_cert  # noqa: E402
from video_processor import OUTPUT_HEIGHT, OUTPUT_WIDTH, VideoProcessor, fit_contain_bgr, fit_cover_bgr  # noqa: E402
from virtual_cam import VirtualCamManager, friendly_driver_error  # noqa: E402


def test_self_signed_cert_generation_and_reuse(tmp_path: Path) -> None:
    cert1, key1 = ensure_self_signed_cert(tmp_path, "192.168.1.42")
    assert cert1.exists() and key1.exists()
    mtime1 = cert1.stat().st_mtime

    # Same IP should reuse cached certificate without regenerating
    cert2, key2 = ensure_self_signed_cert(tmp_path, "192.168.1.42")
    assert cert1 == cert2 and key1 == key2
    assert cert2.stat().st_mtime == mtime1


def test_frame_buffer_lifecycle() -> None:
    buf = FrameBuffer()
    assert buf.get_status() == {
        "paired": False,
        "streaming": False,
        "transport": "none",
        "fps": 0,
        "battery_saver": False,
    }

    buf.client_connected()
    assert buf.get_status()["paired"] is True

    frame = np.zeros((120, 160, 3), dtype=np.uint8)
    buf.push_frame(frame, "websocket")
    st = buf.get_status()
    assert st["streaming"] is True
    assert st["transport"] == "websocket"
    assert st["fps"] >= 1

    seq, latest = buf.get_latest()
    assert seq >= 1 and latest is not None and latest.shape == (120, 160, 3)

    buf.update_meta(camera_active=False)
    assert buf.get_status()["streaming"] is False
    buf.client_disconnected()
    assert buf.get_status()["paired"] is False


def test_server_auth_and_websocket_video(tmp_path: Path) -> None:
    srv = MobileServer(ROOT / "mobile_client.html", tmp_path, preferred_port=0)
    client = TestClient(srv.app)
    token = srv.pairing_url.split("token=")[-1]

    # Invalid / missing token rejected
    assert client.get("/").status_code == 403
    assert client.get("/?token=wrong0").status_code == 403
    assert client.get("/api/status?token=wrong0").status_code == 403

    # Valid token serves mobile client & status
    ok_page = client.get(f"/?token={token}")
    assert ok_page.status_code == 200
    assert "Start Camera" in ok_page.text

    ok_status = client.get(f"/api/status?token={token}")
    assert ok_status.status_code == 200
    assert ok_status.json()["ok"] is True

    # WebSocket control + video stream pushes valid JPEG into FrameBuffer
    ok, jpeg = cv2.imencode(".jpg", np.full((90, 160, 3), 128, dtype=np.uint8))
    assert ok
    with client.websocket_connect(f"/ws/control?token={token}") as cws:
        cws.send_json({"type": "camera_started", "batterySaver": True})
        with client.websocket_connect(f"/ws/video?token={token}") as vws:
            vws.send_bytes(jpeg.tobytes())
        st = srv.frame_buffer.get_status()
        assert st["paired"] is True
        assert st["streaming"] is True
        assert st["battery_saver"] is True


def test_video_processor_transforms_and_wallpapers() -> None:
    vp = VideoProcessor()
    try:
        assert len(vp.get_builtin_wallpapers()) == 4
        portrait = np.zeros((320, 180, 3), dtype=np.uint8)

        native = vp.process_frame(portrait, fit_output=False)
        assert native.shape == (320, 180, 3) and native.dtype == np.uint8

        assert vp.rotate_90() == 90
        rotated = vp.process_frame(portrait, fit_output=False)
        assert rotated.shape == (180, 320, 3)

        vp.reset_view()
        fitted = vp.process_frame(portrait, fit_output=True)
        assert fitted.shape == (OUTPUT_HEIGHT, OUTPUT_WIDTH, 3)

        vp.set_mode("blur")
        vp.set_blur_strength(0.8)
        assert vp.process_frame(portrait, fit_output=False).shape == (320, 180, 3)

        vp.set_mode("wallpaper")
        vp.set_builtin_wallpaper("ocean_gradient")
        assert vp.process_frame(portrait, fit_output=False).shape == (320, 180, 3)
    finally:
        vp.close()


def test_fit_helpers() -> None:
    src = np.zeros((400, 200, 3), dtype=np.uint8)
    assert fit_cover_bgr(src, 300, 300).shape == (300, 300, 3)
    assert fit_contain_bgr(src, 640, 360).shape == (360, 640, 3)


def test_virtual_cam_friendly_errors() -> None:
    msg = friendly_driver_error(RuntimeError("missing"))
    assert len(msg) > 20
    mgr = VirtualCamManager()
    assert mgr.is_running is False
    ok, err_msg = mgr.start()
    if not ok:
        assert isinstance(err_msg, str) and len(err_msg) > 10
    else:
        mgr.stop()
