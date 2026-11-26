"""High-FPS video transforms, asynchronous MediaPipe segmentation, and background effects."""

from __future__ import annotations

import logging
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

logger = logging.getLogger("deskcam.video")

OUTPUT_WIDTH = 1280
OUTPUT_HEIGHT = 720
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/"
    "image_segmenter/selfie_segmenter/float16/latest/selfie_segmenter.tflite"
)


@dataclass(frozen=True)
class BuiltinWallpaper:
    id: str
    name: str
    image_bgr: np.ndarray
    thumbnail_pil: Image.Image


def _make_gradient(w: int, h: int, top_rgb: tuple[int, int, int], bottom_rgb: tuple[int, int, int]) -> Image.Image:
    t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    c1 = np.array(top_rgb, dtype=np.float32)[None, None, :]
    c2 = np.array(bottom_rgb, dtype=np.float32)[None, None, :]
    grad = np.broadcast_to(c1 * (1.0 - t) + c2 * t, (h, w, 3))
    return Image.fromarray(np.clip(grad, 0, 255).astype(np.uint8), mode="RGB")


def _generate_builtin_wallpapers(w: int = OUTPUT_WIDTH, h: int = OUTPUT_HEIGHT) -> dict[str, BuiltinWallpaper]:
    def soft_studio() -> Image.Image:
        img = _make_gradient(w, h, (216, 212, 206), (72, 76, 84))
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(overlay).ellipse([int(w * 0.2), int(h * 0.05), int(w * 0.8), int(h * 0.78)], fill=(255, 252, 246, 110))
        return Image.alpha_composite(img.convert("RGBA"), overlay.filter(ImageFilter.GaussianBlur(45))).convert("RGB")

    def minimal_desk() -> Image.Image:
        img = _make_gradient(w, h, (238, 234, 226), (208, 202, 192))
        draw = ImageDraw.Draw(img, "RGBA")
        draw.rectangle([0, int(h * 0.78), w, h], fill=(166, 132, 98, 235))
        return img.filter(ImageFilter.GaussianBlur(10))

    def ocean_gradient() -> Image.Image:
        img = _make_gradient(w, h, (16, 36, 82), (22, 118, 152))
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(overlay).ellipse([int(w * 0.12), int(h * 0.1), int(w * 0.58), int(h * 0.85)], fill=(56, 189, 248, 60))
        return Image.alpha_composite(img.convert("RGBA"), overlay.filter(ImageFilter.GaussianBlur(48))).convert("RGB")

    def warm_loft() -> Image.Image:
        img = _make_gradient(w, h, (30, 27, 46), (88, 48, 44))
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(overlay).ellipse([int(w * 0.62), int(h * 0.08), int(w * 0.90), int(h * 0.54)], fill=(251, 191, 36, 75))
        return Image.alpha_composite(img.convert("RGBA"), overlay.filter(ImageFilter.GaussianBlur(42))).convert("RGB")

    specs = [
        ("soft_studio", "Soft Studio", soft_studio),
        ("minimal_desk", "Minimal Desk", minimal_desk),
        ("ocean_gradient", "Ocean Gradient", ocean_gradient),
        ("warm_loft", "Warm Loft", warm_loft),
    ]
    out: dict[str, BuiltinWallpaper] = {}
    for wp_id, name, fn in specs:
        pil_img = fn()
        bgr = cv2.cvtColor(np.array(pil_img, dtype=np.uint8), cv2.COLOR_RGB2BGR)
        out[wp_id] = BuiltinWallpaper(wp_id, name, bgr, pil_img.resize((160, 90), Image.Resampling.LANCZOS))
    return out


def fit_cover_bgr(image_bgr: np.ndarray, target_w: int, target_h: int) -> np.ndarray:
    h, w = image_bgr.shape[:2]
    if w == target_w and h == target_h:
        return image_bgr
    scale = max(target_w / w, target_h / h)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = cv2.resize(image_bgr, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    x0, y0 = (nw - target_w) // 2, (nh - target_h) // 2
    return resized[y0 : y0 + target_h, x0 : x0 + target_w].copy()


def fit_contain_bgr(frame_bgr: np.ndarray, target_w: int = OUTPUT_WIDTH, target_h: int = OUTPUT_HEIGHT) -> np.ndarray:
    h, w = frame_bgr.shape[:2]
    if w == target_w and h == target_h:
        return frame_bgr
    scale = min(target_w / w, target_h / h)
    nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    resized = cv2.resize(frame_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((target_h, target_w, 3), (10, 8, 8), dtype=np.uint8)
    x0, y0 = (target_w - nw) // 2, (target_h - nh) // 2
    canvas[y0 : y0 + nh, x0 : x0 + nw] = resized
    return canvas


class VideoProcessor:
    """60+ FPS video processor using async background segmentation + fast SIMD blending."""

    def __init__(self, output_width: int = OUTPUT_WIDTH, output_height: int = OUTPUT_HEIGHT):
        self.output_width = output_width
        self.output_height = output_height
        self._lock = threading.Lock()

        self._mode = "normal"
        self._blur_strength = 0.55
        self._rotation = 0
        self._flip_horizontal = False

        self._wallpapers = _generate_builtin_wallpapers(output_width, output_height)
        self._active_wallpaper_id = "soft_studio"
        self._custom_wallpaper_bgr: Optional[np.ndarray] = None
        self._custom_wallpaper_name: Optional[str] = None
        self._bg_cache_key: Optional[tuple] = None
        self._bg_cache_bgr: Optional[np.ndarray] = None

        # Async segmentation state (keeps main video path >60 FPS)
        self._seg_lock = threading.Lock()
        self._seg_event = threading.Event()
        self._seg_stop = threading.Event()
        self._pending_seg_rgb: Optional[np.ndarray] = None
        self._prev_mask: Optional[np.ndarray] = None
        self._latest_mask_small: Optional[np.ndarray] = None
        self._mask_upscale_cache: tuple[Optional[tuple[int, int, int]], Optional[np.ndarray]] = (None, None)
        self._mask_version = 0

        self._segmenter = None
        self._backend = "none"
        self.segmentation_warning: Optional[str] = None
        self._init_segmenter()

        if self._segmenter is not None:
            self._seg_thread = threading.Thread(target=self._segmentation_loop, name="deskcam-seg", daemon=True)
            self._seg_thread.start()
        else:
            self._seg_thread = None

    def _init_segmenter(self) -> None:
        try:
            import mediapipe as mp

            if hasattr(mp, "solutions") and hasattr(mp.solutions, "selfie_segmentation"):
                self._segmenter = mp.solutions.selfie_segmentation.SelfieSegmentation(model_selection=1)
                self._backend = "mediapipe_solutions"
                return

            data_root = Path.home() / ".deskcam" if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
            model_path = data_root / "models" / "selfie_segmenter.tflite"
            if not model_path.exists():
                model_path.parent.mkdir(parents=True, exist_ok=True)
                urllib.request.urlretrieve(MODEL_URL, str(model_path))

            from mediapipe.tasks import python as mp_python
            from mediapipe.tasks.python import vision as mp_vision

            options = mp_vision.ImageSegmenterOptions(
                base_options=mp_python.BaseOptions(model_asset_path=str(model_path)),
                running_mode=mp_vision.RunningMode.IMAGE,
                output_confidence_masks=True,
            )
            self._segmenter = mp_vision.ImageSegmenter.create_from_options(options)
            self._backend = "mediapipe_tasks"
        except Exception as exc:
            self.segmentation_warning = f"Background effects unavailable ({exc}). Using Normal video."
            logger.warning(self.segmentation_warning)

    @property
    def segmentation_available(self) -> bool:
        return self._segmenter is not None

    def get_builtin_wallpapers(self) -> list[BuiltinWallpaper]:
        return list(self._wallpapers.values())

    def set_mode(self, mode: str) -> None:
        with self._lock:
            if self._mode != mode:
                self._mode = mode
                with self._seg_lock:
                    self._prev_mask = None
                    self._latest_mask_small = None
                    self._mask_upscale_cache = (None, None)

    def set_blur_strength(self, strength: float) -> None:
        with self._lock:
            self._blur_strength = float(np.clip(strength, 0.0, 1.0))

    def rotate_90(self) -> int:
        with self._lock:
            self._rotation = (self._rotation + 90) % 360
            self._clear_masks()
            return self._rotation

    def toggle_flip(self) -> bool:
        with self._lock:
            self._flip_horizontal = not self._flip_horizontal
            self._clear_masks()
            return self._flip_horizontal

    def reset_view(self) -> None:
        with self._lock:
            self._rotation = 0
            self._flip_horizontal = False
            self._clear_masks()

    def _clear_masks(self) -> None:
        with self._seg_lock:
            self._prev_mask = None
            self._latest_mask_small = None
            self._mask_upscale_cache = (None, None)

    def set_builtin_wallpaper(self, wallpaper_id: str) -> None:
        with self._lock:
            self._active_wallpaper_id = wallpaper_id
            self._bg_cache_key = None

    def load_custom_wallpaper(self, file_path: str) -> Image.Image:
        pil_img = Image.open(file_path).convert("RGB")
        bgr = cv2.cvtColor(np.array(pil_img, dtype=np.uint8), cv2.COLOR_RGB2BGR)
        fitted = fit_cover_bgr(bgr, self.output_width, self.output_height)
        with self._lock:
            self._custom_wallpaper_bgr = fitted
            self._custom_wallpaper_name = Path(file_path).name
            self._active_wallpaper_id = "custom"
            self._bg_cache_key = None
        return pil_img.resize((160, 90), Image.Resampling.LANCZOS)

    def _submit_for_segmentation(self, frame_bgr: np.ndarray) -> None:
        """Pass a compact 256px-wide RGB frame to the async segmentation worker."""
        h, w = frame_bgr.shape[:2]
        sw = min(w, 256)
        sh = max(1, int(round(h * (sw / w))))
        small_rgb = cv2.cvtColor(cv2.resize(frame_bgr, (sw, sh), interpolation=cv2.INTER_LINEAR), cv2.COLOR_BGR2RGB)
        with self._seg_lock:
            self._pending_seg_rgb = small_rgb
        self._seg_event.set()

    def _run_segmentation_once(self, small_rgb: np.ndarray) -> Optional[np.ndarray]:
        if self._segmenter is None:
            return None
        raw_mask: Optional[np.ndarray] = None
        if self._backend == "mediapipe_solutions":
            res = self._segmenter.process(small_rgb)
            if res and res.segmentation_mask is not None:
                raw_mask = res.segmentation_mask.astype(np.float32)
        elif self._backend == "mediapipe_tasks":
            import mediapipe as mp

            res = self._segmenter.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=small_rgb))
            if res and res.confidence_masks:
                masks = res.confidence_masks
                m = masks[1] if len(masks) >= 2 else masks[0]
                raw_mask = np.squeeze(m.numpy_view()).astype(np.float32)
        if raw_mask is None:
            return None

        if self._prev_mask is not None and self._prev_mask.shape == raw_mask.shape:
            alpha_t = np.clip(0.58 + np.abs(raw_mask - self._prev_mask) * 0.42, 0.58, 1.0)
            smoothed = alpha_t * raw_mask + (1.0 - alpha_t) * self._prev_mask
        else:
            smoothed = raw_mask
        self._prev_mask = smoothed.copy()

        refined = np.clip((smoothed - 0.18) / 0.64, 0.0, 1.0)
        refined = refined * refined * (3.0 - 2.0 * refined)
        return cv2.GaussianBlur(refined, (7, 7), sigmaX=1.8)

    def _segmentation_loop(self) -> None:
        while not self._seg_stop.is_set():
            self._seg_event.wait(timeout=0.05)
            self._seg_event.clear()
            with self._seg_lock:
                small_rgb = self._pending_seg_rgb
                self._pending_seg_rgb = None
            if small_rgb is None:
                continue
            mask = self._run_segmentation_once(small_rgb)
            if mask is not None:
                with self._seg_lock:
                    self._latest_mask_small = mask
                    self._mask_version += 1

    def _get_mask_for_size(self, w: int, h: int) -> Optional[np.ndarray]:
        with self._seg_lock:
            small = self._latest_mask_small
            ver = self._mask_version
            cache_key, cached = self._mask_upscale_cache

        if small is None:
            return None
        if cache_key == (ver, w, h) and cached is not None:
            return cached

        upscaled = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
        with self._seg_lock:
            self._mask_upscale_cache = ((ver, w, h), upscaled)
        return upscaled

    def _get_bg(self, w: int, h: int, wp_id: str) -> np.ndarray:
        key = (wp_id, w, h, self._custom_wallpaper_name)
        if self._bg_cache_key == key and self._bg_cache_bgr is not None:
            return self._bg_cache_bgr
        source = (
            self._custom_wallpaper_bgr
            if wp_id == "custom" and self._custom_wallpaper_bgr is not None
            else (self._wallpapers.get(wp_id) or self._wallpapers["soft_studio"]).image_bgr
        )
        self._bg_cache_key = key
        self._bg_cache_bgr = fit_cover_bgr(source, w, h)
        return self._bg_cache_bgr

    def process_frame(self, raw_bgr: np.ndarray, fit_output: bool = True) -> np.ndarray:
        with self._lock:
            mode = self._mode
            blur_strength = self._blur_strength
            rot = self._rotation
            flip = self._flip_horizontal
            wp_id = self._active_wallpaper_id

        frame = raw_bgr
        if rot == 90:
            frame = cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE)
        elif rot == 180:
            frame = cv2.rotate(frame, cv2.ROTATE_180)
        elif rot == 270:
            frame = cv2.rotate(frame, cv2.ROTATE_90_COUNTERCLOCKWISE)
        if flip:
            frame = cv2.flip(frame, 1)

        if mode in ("blur", "wallpaper") and self._segmenter is not None:
            self._submit_for_segmentation(frame)
            h, w = frame.shape[:2]
            mask = self._get_mask_for_size(w, h)
            if mask is not None:
                if mode == "blur":
                    small = cv2.resize(frame, (max(32, w // 4), max(32, h // 4)), interpolation=cv2.INTER_LINEAR)
                    k = int(round(5 + blur_strength * 28)) | 1
                    bg = cv2.resize(cv2.GaussianBlur(small, (k, k), 0), (w, h), interpolation=cv2.INTER_LINEAR)
                else:
                    bg = self._get_bg(w, h, wp_id)
                # Fast OpenCV C++ SIMD linear blending
                frame = cv2.blendLinear(frame, bg, mask, 1.0 - mask)

        out_bgr = fit_contain_bgr(frame, self.output_width, self.output_height) if fit_output else frame
        return cv2.cvtColor(out_bgr, cv2.COLOR_BGR2RGB)

    def close(self) -> None:
        self._seg_stop.set()
        self._seg_event.set()
        if self._seg_thread is not None and self._seg_thread.is_alive():
            self._seg_thread.join(timeout=1.0)
        if self._segmenter is not None and hasattr(self._segmenter, "close"):
            try:
                self._segmenter.close()
            except Exception:
                pass
            self._segmenter = None
