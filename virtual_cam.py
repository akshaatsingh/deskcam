"""Cross-platform virtual webcam output via pyvirtualcam with plain-English diagnostics."""

from __future__ import annotations

import logging
import platform
import threading
from typing import Optional

import cv2
import numpy as np

logger = logging.getLogger("deskcam.virtual_cam")


def friendly_driver_error(raw_error: Optional[Exception] = None) -> str:
    system = platform.system()
    if system == "Windows":
        return (
            "No virtual camera driver found. Install OBS Studio (free, includes OBS Virtual Camera) "
            "and click Start Virtual Camera again."
        )
    if system == "Darwin":
        return (
            "No virtual camera extension found. Install OBS Studio, open it once, and click "
            "'Start Virtual Camera' inside OBS to register the macOS camera extension."
        )
    if system == "Linux":
        return (
            "v4l2loopback is not loaded. Run:\n"
            "sudo modprobe v4l2loopback devices=1 video_nr=10 card_label=\"DeskCam\" exclusive_caps=1"
        )
    return f"Could not start a virtual camera ({raw_error})."


class VirtualCamManager:
    """Thread-safe wrapper around pyvirtualcam.Camera."""

    def __init__(self, width: int = 1280, height: int = 720, fps: int = 30):
        self.width = width
        self.height = height
        self.fps = fps
        self._lock = threading.Lock()
        self._cam = None
        self._device_name: Optional[str] = None
        self._last_error: Optional[str] = None

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._cam is not None

    @property
    def device_name(self) -> Optional[str]:
        with self._lock:
            return self._device_name

    @property
    def last_error(self) -> Optional[str]:
        with self._lock:
            return self._last_error

    def start(self) -> tuple[bool, str]:
        with self._lock:
            if self._cam is not None:
                return True, f"Streaming to {self._device_name or 'Virtual Camera'}"

            try:
                import pyvirtualcam
            except ModuleNotFoundError:
                msg = "pyvirtualcam is not installed. Run: python -m pip install pyvirtualcam"
                self._last_error = msg
                return False, msg
            except ImportError as exc:
                err_text = str(exc)
                if "Application Control" in err_text or "DLL load failed" in err_text:
                    msg = (
                        "Windows Application Control blocked pyvirtualcam's native DLL. "
                        "Use 'Open Clean Feed + OBS' below or allow .venv binaries in Windows Security."
                    )
                else:
                    msg = f"Could not load pyvirtualcam ({err_text})."
                self._last_error = msg
                logger.error("pyvirtualcam import failed: %s", exc)
                return False, msg

            try:
                cam = pyvirtualcam.Camera(
                    width=self.width,
                    height=self.height,
                    fps=self.fps,
                    fmt=pyvirtualcam.PixelFormat.RGB,
                )
                self._cam = cam
                self._device_name = getattr(cam, "device", None) or "Virtual Camera"
                self._last_error = None
                return True, f"Streaming to {self._device_name}"
            except Exception as exc:
                msg = friendly_driver_error(exc)
                self._last_error = msg
                self._cam = None
                self._device_name = None
                logger.warning("Virtual camera start failed: %s", exc)
                return False, msg

    def send_frame(self, rgb_frame: np.ndarray) -> None:
        with self._lock:
            cam = self._cam
        if cam is None:
            return
        if rgb_frame.shape[1] != self.width or rgb_frame.shape[0] != self.height:
            rgb_frame = cv2.resize(rgb_frame, (self.width, self.height), interpolation=cv2.INTER_LINEAR)
        if not rgb_frame.flags["C_CONTIGUOUS"]:
            rgb_frame = np.ascontiguousarray(rgb_frame)
        try:
            cam.send(rgb_frame)
        except Exception as exc:
            logger.error("Virtual camera send error: %s", exc)
            self.stop()
            with self._lock:
                self._last_error = "Virtual camera stopped unexpectedly. Click Start Virtual Camera to reconnect."

    def stop(self) -> None:
        with self._lock:
            cam = self._cam
            self._cam = None
            self._device_name = None
        if cam is not None:
            try:
                cam.close()
            except Exception:
                pass
