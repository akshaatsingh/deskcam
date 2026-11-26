"""DeskCam — Wireless Phone Webcam desktop application (Simplified Apple Dark Mode)."""

from __future__ import annotations

import logging
import platform
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
from typing import Optional

import cv2
import customtkinter as ctk
import numpy as np
import qrcode
from PIL import Image, ImageDraw, ImageFont, ImageTk

from server import MobileServer
from ui_theme import (
    COLORS,
    InfoModal,
    StatusPill,
    StepGuideStrip,
    make_font,
    make_rounded_mask,
    round_pil_corners,
)
from video_processor import OUTPUT_HEIGHT, OUTPUT_WIDTH, VideoProcessor, fit_contain_bgr
from virtual_cam import VirtualCamManager

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("deskcam.app")
RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DATA_DIR = Path.home() / ".deskcam" if getattr(sys, "frozen", False) else Path(__file__).resolve().parent


def build_qr_image(url: str, size: int = 190) -> Image.Image:
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    return qr.make_image(fill_color="#000000", back_color="#FFFFFF").convert("RGB").resize((size, size), Image.Resampling.NEAREST)


def build_standby_frame() -> np.ndarray:
    img = Image.new("RGB", (OUTPUT_WIDTH, OUTPUT_HEIGHT), (12, 12, 14))
    draw = ImageDraw.Draw(img)
    cx, cy = OUTPUT_WIDTH // 2, OUTPUT_HEIGHT // 2
    draw.rounded_rectangle([cx - 250, cy - 80, cx + 250, cy + 80], radius=22, fill=(28, 28, 30), outline=(56, 56, 58), width=2)
    font = ImageFont.load_default()
    draw.text((cx, cy - 14), "DeskCam • Waiting for Phone Camera", fill=(245, 245, 247), anchor="mm", font=font)
    draw.text((cx, cy + 16), "Tap 'Start Camera' on your phone to go live", fill=(142, 142, 147), anchor="mm", font=font)
    return np.array(img, dtype=np.uint8)


def find_obs_executable() -> Optional[Path]:
    system = platform.system()
    if system == "Windows":
        for p in (
            Path(r"C:\Program Files\obs-studio\bin\64bit\obs64.exe"),
            Path(r"C:\Program Files (x86)\obs-studio\bin\64bit\obs64.exe"),
        ):
            if p.exists():
                return p
        w = shutil.which("obs64") or shutil.which("obs")
        return Path(w) if w else None
    if system == "Darwin":
        app = Path("/Applications/OBS.app")
        return app if app.exists() else None
    w = shutil.which("obs")
    return Path(w) if w else None


class DeskCamApp(ctk.CTk):
    """Minimalist 3-card desktop window for pairing, live preview, and background effects."""

    def __init__(self) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.title("DeskCam")
        self.geometry("1280x760")
        self.minsize(1100, 680)
        self.configure(fg_color=COLORS["bg_root"])

        self.processor = VideoProcessor(OUTPUT_WIDTH, OUTPUT_HEIGHT)
        self.virtual_cam = VirtualCamManager(OUTPUT_WIDTH, OUTPUT_HEIGHT, fps=60)
        self.server = MobileServer(RESOURCE_DIR / "mobile_client.html", DATA_DIR / ".certs", preferred_port=8443)
        self.server.start()

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._settings_ver = 0
        self._preview_rgb: Optional[np.ndarray] = None
        self._preview_id = 0
        self._rendered_id = -1
        self._standby_rgb = build_standby_frame()
        self._mask_cache: tuple[Optional[tuple[int, int]], Optional[Image.Image]] = (None, None)

        self._selected_wp = "soft_studio"
        self._wp_cards: dict[str, ctk.CTkFrame] = {}
        self._copy_timer: Optional[str] = None
        self._last_badge_state: Optional[tuple[str, str]] = None
        self._qr_img = self._preview_img = self._feed_img = None
        self._preview_canvas_id: Optional[int] = None
        self._feed_canvas_id: Optional[int] = None
        self._corner_mask_cache: tuple[Optional[tuple[int, int]], Optional[np.ndarray]] = (None, None)
        self._feed_win: Optional[ctk.CTkToplevel] = None
        self._feed_canvas: Optional[tk.Canvas] = None
        self._feed_placeholder_id: Optional[int] = None

        self._build_ui()
        self._refresh_qr()

        threading.Thread(target=self._processing_loop, name="deskcam-cv", daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(30, self._ui_tick)

    # ------------------------------------------------------------------
    # UI Layout
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)

        # Top Bar
        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=20, pady=(16, 10))
        top.grid_columnconfigure(1, weight=1)

        title_row = ctk.CTkFrame(top, fg_color="transparent")
        title_row.grid(row=0, column=0, sticky="w")
        ctk.CTkLabel(title_row, text="DeskCam", font=make_font(24, "bold"), text_color=COLORS["text_primary"]).pack(
            side="left", padx=(0, 10)
        )
        ctk.CTkLabel(title_row, text="Wireless Phone Webcam", font=make_font(13), text_color=COLORS["text_muted"]).pack(
            side="left", pady=(4, 0)
        )

        actions = ctk.CTkFrame(top, fg_color="transparent")
        actions.grid(row=0, column=2, sticky="e")
        self.status_pill = StatusPill(actions)
        self.status_pill.pack(side="left", padx=(0, 10))
        ctk.CTkButton(
            actions,
            text="? Help",
            width=86,
            height=34,
            corner_radius=999,
            fg_color=COLORS["bg_card"],
            hover_color=COLORS["bg_elevated"],
            border_color=COLORS["border"],
            border_width=1,
            font=make_font(12, "bold"),
            command=self._open_help,
        ).pack(side="left")

        # 3-Step Strip
        self.step_strip = StepGuideStrip(self)
        self.step_strip.grid(row=1, column=0, sticky="ew", padx=20, pady=(0, 14))

        # 3-Card Body
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 20))
        body.grid_columnconfigure(0, weight=0, minsize=330)
        body.grid_columnconfigure(1, weight=1, minsize=420)
        body.grid_columnconfigure(2, weight=0, minsize=356)
        body.grid_rowconfigure(0, weight=1)

        self._build_connect_card(body)
        self._build_preview_card(body)
        self._build_controls_card(body)

    def _build_connect_card(self, parent: ctk.CTkFrame) -> None:
        card = ctk.CTkFrame(parent, fg_color=COLORS["bg_card"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=20, width=330)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        card.grid_propagate(False)

        box = ctk.CTkFrame(card, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=18, pady=18)

        ctk.CTkLabel(box, text="Connect Phone", font=make_font(18, "bold"), text_color=COLORS["text_primary"], anchor="w").pack(fill="x")
        ctk.CTkLabel(box, text="Scan with your phone camera or open the link below.", font=make_font(12), text_color=COLORS["text_muted"], anchor="w", wraplength=290).pack(
            fill="x", pady=(2, 14)
        )

        # Crisp white QR pad
        qr_pad = ctk.CTkFrame(box, fg_color="#FFFFFF", corner_radius=18, width=212, height=212)
        qr_pad.pack(anchor="center", pady=(0, 14))
        qr_pad.pack_propagate(False)
        self.qr_label = ctk.CTkLabel(qr_pad, text="", fg_color="#FFFFFF")
        self.qr_label.place(relx=0.5, rely=0.5, anchor="center")

        # Action buttons
        btns = ctk.CTkFrame(box, fg_color="transparent")
        btns.pack(fill="x", pady=(0, 12))
        btns.grid_columnconfigure((0, 1), weight=1)

        self.copy_btn = ctk.CTkButton(
            btns, text="Copy Link", height=36, corner_radius=999, fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"], font=make_font(13, "bold"), command=self._copy_link
        )
        self.copy_btn.grid(row=0, column=0, sticky="ew", padx=(0, 5))

        ctk.CTkButton(
            btns,
            text="New QR",
            height=36,
            corner_radius=999,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["border"],
            font=make_font(13, "bold"),
            command=self._reset_qr,
        ).grid(row=0, column=1, sticky="ew", padx=(5, 0))

        # Direct Link card
        link_card = ctk.CTkFrame(box, fg_color=COLORS["bg_card_alt"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=14)
        link_card.pack(fill="x", pady=(0, 10))

        self.link_entry = ctk.CTkEntry(
            link_card,
            height=34,
            corner_radius=10,
            fg_color=COLORS["bg_surface"],
            border_color=COLORS["border"],
            text_color=COLORS["accent_text"],
            font=make_font(11),
        )
        self.link_entry.pack(fill="x", padx=10, pady=(10, 6))

        meta_row = ctk.CTkFrame(link_card, fg_color="transparent")
        meta_row.pack(fill="x", padx=10, pady=(0, 10))
        ctk.CTkLabel(meta_row, text=f"Wi-Fi IP: {self.server.lan_ip}:{self.server.port}", font=make_font(11), text_color=COLORS["text_muted"]).pack(side="left")
        ctk.CTkButton(
            meta_row,
            text="Open Link",
            width=76,
            height=24,
            corner_radius=999,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["border"],
            font=make_font(11, "bold"),
            command=lambda: webbrowser.open(self.server.pairing_url),
        ).pack(side="right")

        ctk.CTkLabel(
            box,
            text="Same Wi-Fi required (or connect PC to your phone's Hotspot).",
            font=make_font(11),
            text_color=COLORS["text_muted"],
            justify="left",
            anchor="w",
            wraplength=290,
        ).pack(fill="x", pady=(0, 8))

        ctk.CTkButton(
            box,
            text="Connection Help (iPhone & Android)",
            height=32,
            corner_radius=999,
            fg_color=COLORS["bg_card_alt"],
            hover_color=COLORS["bg_elevated"],
            border_color=COLORS["border"],
            border_width=1,
            text_color=COLORS["text_secondary"],
            font=make_font(11, "bold"),
            command=self._open_connection_help,
        ).pack(fill="x")

    def _build_preview_card(self, parent: ctk.CTkFrame) -> None:
        card = ctk.CTkFrame(parent, fg_color=COLORS["bg_card"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=20)
        card.grid(row=0, column=1, sticky="nsew", padx=(0, 14))
        card.grid_rowconfigure(1, weight=1)
        card.grid_columnconfigure(0, weight=1)

        head = ctk.CTkFrame(card, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 10))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="Live Preview", font=make_font(18, "bold"), text_color=COLORS["text_primary"]).grid(row=0, column=0, sticky="w")

        self.stream_badge = ctk.CTkLabel(
            head, text="Waiting for video", font=make_font(11, "bold"), text_color=COLORS["text_muted"], fg_color=COLORS["bg_card_alt"], corner_radius=999, padx=12, pady=4
        )
        self.stream_badge.grid(row=0, column=1, sticky="e")

        self.preview_box = ctk.CTkFrame(card, fg_color=COLORS["preview_bg"], corner_radius=16)
        self.preview_box.grid(row=1, column=0, sticky="nsew", padx=18, pady=(0, 12))
        self.preview_box.grid_propagate(False)

        self.preview_canvas = tk.Canvas(self.preview_box, bg=COLORS["preview_bg"], highlightthickness=0, bd=0)
        self.preview_canvas.pack(fill="both", expand=True, padx=8, pady=8)
        self._preview_canvas_id = self.preview_canvas.create_image(0, 0, anchor="center")

        self.placeholder = ctk.CTkFrame(self.preview_box, fg_color=COLORS["preview_bg"])
        self.placeholder.place(relx=0.5, rely=0.5, anchor="center")
        ctk.CTkLabel(self.placeholder, text="Waiting for your phone camera", font=make_font(17, "bold"), text_color=COLORS["text_primary"]).pack(pady=(0, 4))
        ctk.CTkLabel(
            self.placeholder,
            text="Scan the QR code on the left and tap Start Camera on your phone.",
            font=make_font(12),
            text_color=COLORS["text_muted"],
            justify="center",
            wraplength=340,
        ).pack()

        # Rotate / Mirror bar
        bar = ctk.CTkFrame(card, fg_color=COLORS["bg_card_alt"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=999)
        bar.grid(row=2, column=0, pady=(0, 16))
        ctk.CTkButton(bar, text="↻ Rotate 90°", width=116, height=32, corner_radius=999, fg_color=COLORS["bg_elevated"], hover_color=COLORS["border"], font=make_font(12, "bold"), command=self._on_rotate).pack(
            side="left", padx=(6, 4), pady=5
        )
        self.flip_btn = ctk.CTkButton(
            bar, text="⇄ Mirror", width=104, height=32, corner_radius=999, fg_color=COLORS["bg_elevated"], hover_color=COLORS["border"], font=make_font(12, "bold"), command=self._on_flip
        )
        self.flip_btn.pack(side="left", padx=4, pady=5)
        ctk.CTkButton(
            bar, text="Reset", width=80, height=32, corner_radius=999, fg_color="transparent", hover_color=COLORS["bg_elevated"], text_color=COLORS["text_muted"], font=make_font(12, "bold"), command=self._on_reset_view
        ).pack(side="left", padx=(4, 6), pady=5)

    def _build_controls_card(self, parent: ctk.CTkFrame) -> None:
        card = ctk.CTkFrame(parent, fg_color=COLORS["bg_card"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=20, width=356)
        card.grid(row=0, column=2, sticky="nsew")
        card.grid_propagate(False)
        card.grid_rowconfigure(1, weight=1)
        card.grid_columnconfigure(0, weight=1)

        top = ctk.CTkFrame(card, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", padx=18, pady=(16, 8))
        ctk.CTkLabel(top, text="Background & Go Live", font=make_font(18, "bold"), text_color=COLORS["text_primary"], anchor="w").pack(fill="x", pady=(0, 10))

        self.mode_btn = ctk.CTkSegmentedButton(
            top,
            values=["Normal", "Blur", "Wallpaper"],
            height=36,
            border_width=4,
            corner_radius=12,
            font=make_font(12, "bold"),
            fg_color=COLORS["bg_elevated"],
            selected_color=COLORS["accent"],
            selected_hover_color=COLORS["accent_hover"],
            unselected_color=COLORS["bg_elevated"],
            unselected_hover_color="#3A3A3C",
            text_color=COLORS["text_primary"],
            command=self._on_mode_change,
        )
        self.mode_btn.pack(fill="x")
        self.mode_btn.set("Normal")

        # Progressive-disclosure middle container
        self.mode_area = ctk.CTkFrame(card, fg_color="transparent")
        self.mode_area.grid(row=1, column=0, sticky="nsew", padx=16, pady=4)

        self.normal_panel = ctk.CTkFrame(self.mode_area, fg_color=COLORS["bg_card_alt"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=14)
        ctk.CTkLabel(self.normal_panel, text="Original Camera Feed", font=make_font(13, "bold"), text_color=COLORS["text_primary"], anchor="w").pack(fill="x", padx=14, pady=(12, 4))
        ctk.CTkLabel(
            self.normal_panel, text="Shows your real room with zero processing delay.", font=make_font(12), text_color=COLORS["text_muted"], justify="left", anchor="w", wraplength=285
        ).pack(fill="x", padx=14, pady=(0, 14))

        self.blur_panel = ctk.CTkFrame(self.mode_area, fg_color=COLORS["bg_card_alt"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=14)
        blur_head = ctk.CTkFrame(self.blur_panel, fg_color="transparent")
        blur_head.pack(fill="x", padx=14, pady=(12, 4))
        ctk.CTkLabel(blur_head, text="Blur Strength", font=make_font(13, "bold"), text_color=COLORS["text_primary"]).pack(side="left")
        self.blur_pct = ctk.CTkLabel(blur_head, text="55%", font=make_font(12, "bold"), text_color=COLORS["accent_text"])
        self.blur_pct.pack(side="right")
        slider = ctk.CTkSlider(self.blur_panel, from_=0.1, to=1.0, number_of_steps=18, command=self._on_blur_slider)
        slider.set(0.55)
        slider.pack(fill="x", padx=14, pady=(4, 14))

        self.wp_panel = ctk.CTkFrame(self.mode_area, fg_color=COLORS["bg_card_alt"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=14)
        grid = ctk.CTkFrame(self.wp_panel, fg_color="transparent")
        grid.pack(fill="x", padx=8, pady=(10, 6))
        grid.grid_columnconfigure((0, 1), weight=1)
        for idx, wp in enumerate(self.processor.get_builtin_wallpapers()):
            r, c = divmod(idx, 2)
            tile = self._make_wp_tile(grid, wp.id, wp.name, wp.thumbnail_pil)
            tile.grid(row=r, column=c, padx=4, pady=4, sticky="nsew")
            self._wp_cards[wp.id] = tile
        self.custom_wp_lbl = ctk.CTkLabel(self.wp_panel, text="", font=make_font(11, "bold"), text_color=COLORS["accent_text"])
        ctk.CTkButton(
            self.wp_panel,
            text="+ Upload Your Own Image",
            height=34,
            corner_radius=999,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["border"],
            font=make_font(12, "bold"),
            command=self._on_upload_wp,
        ).pack(fill="x", padx=12, pady=(4, 12))
        self._highlight_wp()
        self.normal_panel.pack(fill="x", pady=4)

        # Bottom Go Live area
        bottom = ctk.CTkFrame(card, fg_color=COLORS["bg_card_alt"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=16)
        bottom.grid(row=2, column=0, sticky="ew", padx=16, pady=(6, 16))

        self.err_box = ctk.CTkFrame(bottom, fg_color=COLORS["danger_soft"], border_color="#6E2424", border_width=1, corner_radius=12)
        self.err_lbl = ctk.CTkLabel(self.err_box, text="", font=make_font(11), text_color=COLORS["danger_text"], justify="left", anchor="w", wraplength=275)
        self.err_lbl.pack(fill="x", padx=10, pady=(8, 6))
        ctk.CTkButton(
            self.err_box, text="Open Clean Feed + OBS", height=32, corner_radius=999, fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"], font=make_font(12, "bold"), command=self._open_clean_feed_and_obs
        ).pack(fill="x", padx=10, pady=(0, 8))

        self.vcam_btn = ctk.CTkButton(
            bottom, text="Start Virtual Camera", height=44, corner_radius=999, fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"], font=make_font(14, "bold"), command=self._toggle_vcam
        )
        self.vcam_btn.pack(fill="x", padx=12, pady=(12, 8))

        row = ctk.CTkFrame(bottom, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=(0, 12))
        row.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkButton(row, text="OBS / Zoom Guide", height=30, corner_radius=999, fg_color=COLORS["bg_elevated"], hover_color=COLORS["border"], font=make_font(11, "bold"), command=self._open_obs_guide).grid(
            row=0, column=0, sticky="ew", padx=(0, 4)
        )
        ctk.CTkButton(
            row, text="Pop Out Clean Feed", height=30, corner_radius=999, fg_color=COLORS["bg_elevated"], hover_color=COLORS["border"], text_color=COLORS["accent_text"], font=make_font(11, "bold"), command=self._open_clean_feed
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def _make_wp_tile(self, parent: ctk.CTkFrame, wp_id: str, title: str, thumb: Image.Image) -> ctk.CTkFrame:
        tile = ctk.CTkFrame(parent, fg_color=COLORS["bg_card"], border_color=COLORS["border_subtle"], border_width=2, corner_radius=10, cursor="hand2")
        rounded = round_pil_corners(thumb.resize((120, 68), Image.Resampling.LANCZOS), 8)
        ctk_img = ctk.CTkImage(light_image=rounded, dark_image=rounded, size=(120, 68))
        img_lbl = ctk.CTkLabel(tile, text="", image=ctk_img)
        img_lbl._ref = ctk_img
        img_lbl.pack(padx=5, pady=(5, 2))
        txt_lbl = ctk.CTkLabel(tile, text=title, font=make_font(11, "bold"), text_color=COLORS["text_secondary"])
        txt_lbl.pack(pady=(0, 5))
        for w in (tile, img_lbl, txt_lbl):
            w.bind("<Button-1>", lambda _e, wid=wp_id: self._select_wp(wid))
        return tile

    def _highlight_wp(self) -> None:
        for wid, tile in self._wp_cards.items():
            active = wid == self._selected_wp
            tile.configure(border_color=COLORS["accent"] if active else COLORS["border_subtle"], fg_color=COLORS["accent_soft"] if active else COLORS["bg_card"])

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _bump(self) -> None:
        with self._lock:
            self._settings_ver += 1

    def _refresh_qr(self) -> None:
        url = self.server.pairing_url
        qr_pil = build_qr_image(url, 190)
        self._qr_img = ctk.CTkImage(light_image=qr_pil, dark_image=qr_pil, size=(190, 190))
        self.qr_label.configure(image=self._qr_img)
        self.link_entry.configure(state="normal")
        self.link_entry.delete(0, "end")
        self.link_entry.insert(0, url)
        self.link_entry.configure(state="readonly")

    def _copy_link(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.server.pairing_url)
        self.copy_btn.configure(text="✓ Copied", fg_color=COLORS["success"], text_color="#052E16")
        if self._copy_timer:
            self.after_cancel(self._copy_timer)
        self._copy_timer = self.after(2000, lambda: self.copy_btn.configure(text="Copy Link", fg_color=COLORS["accent"], text_color="#FFFFFF"))

    def _reset_qr(self) -> None:
        self.server.reset_session()
        self._refresh_qr()

    def _on_rotate(self) -> None:
        self.processor.rotate_90()
        self._bump()

    def _on_flip(self) -> None:
        flipped = self.processor.toggle_flip()
        self.flip_btn.configure(fg_color=COLORS["accent_soft"] if flipped else COLORS["bg_elevated"], text_color=COLORS["accent_text"] if flipped else COLORS["text_primary"])
        self._bump()

    def _on_reset_view(self) -> None:
        self.processor.reset_view()
        self.flip_btn.configure(fg_color=COLORS["bg_elevated"], text_color=COLORS["text_primary"])
        self._bump()

    def _on_mode_change(self, label: str) -> None:
        mode = {"Normal": "normal", "Blur": "blur", "Wallpaper": "wallpaper"}.get(label, "normal")
        self.processor.set_mode(mode)
        for p in (self.normal_panel, self.blur_panel, self.wp_panel):
            p.pack_forget()
        {"normal": self.normal_panel, "blur": self.blur_panel, "wallpaper": self.wp_panel}[mode].pack(fill="x", pady=4)
        self._bump()

    def _on_blur_slider(self, value: float) -> None:
        self.blur_pct.configure(text=f"{int(round(value * 100))}%")
        self.processor.set_blur_strength(value)
        self._bump()

    def _select_wp(self, wp_id: str) -> None:
        self._selected_wp = wp_id
        self.processor.set_builtin_wallpaper(wp_id)
        self._highlight_wp()
        self._bump()

    def _on_upload_wp(self) -> None:
        path = filedialog.askopenfilename(title="Select Background Image", filetypes=[("Images", "*.png *.jpg *.jpeg *.webp *.bmp")])
        if not path:
            return
        try:
            self.processor.load_custom_wallpaper(path)
            self._selected_wp = "custom"
            self._highlight_wp()
            self.custom_wp_lbl.configure(text=f"Custom: {Path(path).name}")
            self.custom_wp_lbl.pack(padx=12, pady=(0, 4))
            self._bump()
        except Exception as exc:
            self._show_error(f"Could not open image: {exc}")

    def _show_error(self, msg: Optional[str]) -> None:
        if msg:
            self.err_lbl.configure(text=msg)
            self.err_box.pack(fill="x", padx=12, pady=(12, 0), before=self.vcam_btn)
        else:
            self.err_box.pack_forget()

    def _toggle_vcam(self) -> None:
        if self.virtual_cam.is_running:
            self.virtual_cam.stop()
            self._show_error(None)
            self.vcam_btn.configure(text="Start Virtual Camera", fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"])
            return
        ok, msg = self.virtual_cam.start()
        if ok:
            self._show_error(None)
            self.vcam_btn.configure(text="Stop Virtual Camera", fg_color=COLORS["danger"], hover_color=COLORS["danger_hover"])
        else:
            self._show_error(msg)

    def _launch_obs(self) -> bool:
        obs = find_obs_executable()
        if obs is None:
            webbrowser.open("https://obsproject.com/download")
            return False
        try:
            if platform.system() == "Darwin":
                subprocess.Popen(["open", "-a", str(obs)])
            elif platform.system() == "Windows":
                subprocess.Popen([str(obs)], cwd=str(obs.parent))
            else:
                subprocess.Popen([str(obs)])
            return True
        except Exception:
            webbrowser.open("https://obsproject.com/download")
            return False

    def _open_clean_feed_and_obs(self) -> None:
        self._open_clean_feed()
        if not self._launch_obs():
            self._open_obs_guide()

    def _open_connection_help(self) -> None:
        InfoModal(
            self,
            "Connection Help — iPhone & Android",
            [
                (
                    "Why Same Wi-Fi Is Needed",
                    "Your phone sends video directly to this PC's local address over Wi-Fi (no cloud server). "
                    "No router? Turn on your phone's Mobile Hotspot and connect your PC to it.",
                ),
                (
                    "iPhone (iOS Safari)",
                    "1. Connect to the same Wi-Fi (turn off VPN or iCloud Private Relay if blocked).\n"
                    "2. On the security warning, tap 'Show Details' → 'visit this website'.\n"
                    "3. Tap Allow for Camera (or check Settings → Safari → Camera → Allow).",
                ),
                (
                    "Android (Chrome)",
                    "1. Connect to the same Wi-Fi (pause any active VPN app).\n"
                    "2. On the security warning, tap 'Advanced' → 'Proceed to ... (unsafe)'.\n"
                    "3. Tap Allow for Camera (or tap the icon left of the URL → Permissions → Camera).",
                ),
                (
                    "Page Still Won't Open?",
                    "• Public / campus / office Wi-Fi often blocks phone-to-PC traffic — switch to your phone's Hotspot.\n"
                    "• Allow Python through Windows Defender Firewall if a popup appears.",
                ),
            ],
        )

    def _open_help(self) -> None:
        InfoModal(
            self,
            "Quick Help — DeskCam",
            [
                ("1. Connect Your Phone", "Scan the QR code on the same Wi-Fi (or connect your PC to your phone's Mobile Hotspot)."),
                ("2. iPhone & Android Security Prompt", "iPhone Safari: 'Show Details → visit this website'. Android Chrome: 'Advanced → Proceed'."),
                ("3. Background & Virtual Camera", "Pick Normal, Blur, or Wallpaper, then click Start Virtual Camera (or Pop Out Clean Feed + OBS)."),
            ],
            secondary_label="iOS / Android Fixes",
            secondary_callback=self._open_connection_help,
        )

    def _open_obs_guide(self) -> None:
        obs_found = find_obs_executable() is not None
        InfoModal(
            self,
            "OBS / Zoom / Meet Guide",
            [
                ("Direct Virtual Camera", "Install OBS Studio (free) once so Windows/macOS has the OBS Virtual Camera driver, then click Start Virtual Camera."),
                ("If Blocked by Windows Policy", "Click 'Pop Out Clean Feed', open OBS Studio, add a Window Capture source for 'DeskCam Clean Feed', and click 'Start Virtual Camera' inside OBS."),
                ("In Zoom / Meet / Teams / Discord", f"Choose '{self.virtual_cam.device_name or 'OBS Virtual Camera'}' in your app's Video Settings."),
            ],
            action_label="Launch OBS Studio" if obs_found else "Download OBS Studio",
            action_callback=self._launch_obs,
            secondary_label="Open Clean Feed",
            secondary_callback=self._open_clean_feed,
        )

    def _open_clean_feed(self) -> None:
        if self._feed_win is not None and self._feed_win.winfo_exists():
            self._feed_win.deiconify()
            self._feed_win.lift()
            self._feed_win.focus_force()
            return
        win = ctk.CTkToplevel(self)
        win.title("DeskCam Clean Feed")
        win.geometry("960x540")
        win.minsize(640, 360)
        win.configure(fg_color="#000000")
        canvas = tk.Canvas(win, bg="#000000", highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        self._feed_canvas_id = canvas.create_image(480, 270, anchor="center")
        self._feed_placeholder_id = canvas.create_text(
            480, 270, text="Waiting for phone camera...", fill=COLORS["text_muted"], font=("Segoe UI", 15, "bold")
        )
        win.protocol(
            "WM_DELETE_WINDOW",
            lambda: (setattr(self, "_feed_win", None), setattr(self, "_feed_canvas", None), win.destroy()),
        )
        self._feed_win = win
        self._feed_canvas = canvas
        self._rendered_id = -1
        win.after(
            60,
            lambda: (
                win.deiconify(),
                win.attributes("-topmost", True),
                win.lift(),
                win.focus_force(),
                win.after(150, lambda: win.attributes("-topmost", False) if win.winfo_exists() else None),
            )
            if win.winfo_exists()
            else None,
        )

    # ------------------------------------------------------------------
    # Video Loop & UI Refresh
    # ------------------------------------------------------------------

    def _processing_loop(self) -> None:
        last_seq = 0
        last_ver = -1
        last_rgb: Optional[np.ndarray] = None
        prev_rgb: Optional[np.ndarray] = None
        pending_mid: Optional[np.ndarray] = None
        mid_due_at = 0.0
        last_standby = 0.0

        while not self._stop_event.is_set():
            wait_s = 0.008 if pending_mid is not None else 0.05
            seq, raw = self.server.frame_buffer.wait_for_frame(last_seq, timeout=wait_s)
            status = self.server.frame_buffer.get_status()
            with self._lock:
                ver = self._settings_ver
            now = time.monotonic()

            if status["streaming"] and raw is not None:
                if seq != last_seq or ver != last_ver or last_rgb is None:
                    new_rgb = self.processor.process_frame(raw, fit_output=False)
                    # Smooth 60 FPS motion midpoint frame if camera sensor is 30Hz
                    if (
                        not status["battery_saver"]
                        and 15 <= status["fps"] <= 45
                        and last_rgb is not None
                        and last_rgb.shape == new_rgb.shape
                    ):
                        pending_mid = cv2.addWeighted(last_rgb, 0.5, new_rgb, 0.5, 0)
                        mid_due_at = now + 0.015
                    else:
                        pending_mid = None

                    prev_rgb = last_rgb
                    last_rgb = new_rgb
                    with self._lock:
                        self._preview_rgb = new_rgb
                        self._preview_id += 1
                    if self.virtual_cam.is_running:
                        self.virtual_cam.send_frame(fit_contain_bgr(new_rgb, OUTPUT_WIDTH, OUTPUT_HEIGHT))
                elif pending_mid is not None and now >= mid_due_at:
                    mid = pending_mid
                    pending_mid = None
                    with self._lock:
                        self._preview_rgb = mid
                        self._preview_id += 1
                    if self.virtual_cam.is_running:
                        self.virtual_cam.send_frame(fit_contain_bgr(mid, OUTPUT_WIDTH, OUTPUT_HEIGHT))
            else:
                pending_mid = None
                prev_rgb = None
                if last_rgb is not None:
                    last_rgb = None
                    with self._lock:
                        self._preview_rgb = None
                        self._preview_id += 1
                if self.virtual_cam.is_running and now - last_standby >= 0.1:
                    self.virtual_cam.send_frame(self._standby_rgb)
                    last_standby = now

            last_seq = seq
            last_ver = ver

    def _fit_aspect(self, src_w: int, src_h: int, max_w: int, max_h: int) -> tuple[int, int]:
        scale = min(max_w / max(1, src_w), max_h / max(1, src_h))
        return max(120, int(round(src_w * scale))), max(90, int(round(src_h * scale)))

    def _ui_tick(self) -> None:
        if self._stop_event.is_set():
            return
        st = self.server.frame_buffer.get_status()
        vcam_on = self.virtual_cam.is_running

        self.status_pill.set_state("live" if vcam_on else "connected" if st["streaming"] else "paired" if st["paired"] else "waiting")
        self.step_strip.set_progress(st["streaming"] or st["paired"], vcam_on)

        if st["streaming"]:
            kind = "WebRTC" if st["transport"] == "webrtc" else "Wi-Fi"
            out_fps = 60 if (not st["battery_saver"] and 15 <= st["fps"] <= 45) else max(1, st["fps"])
            cam_note = f" (cam {st['fps']})" if out_fps != st["fps"] and st["fps"] > 0 else ""
            badge_key = (f"{kind} • {out_fps} FPS{cam_note}", "live")
            badge_colors = (COLORS["success_text"], COLORS["success_soft"])
        elif st["paired"]:
            badge_key = ("Paired • Tap Start Camera", "paired")
            badge_colors = (COLORS["accent_text"], COLORS["accent_soft"])
        else:
            badge_key = ("Waiting for video", "idle")
            badge_colors = (COLORS["text_muted"], COLORS["bg_card_alt"])

        if badge_key != self._last_badge_state:
            self._last_badge_state = badge_key
            self.stream_badge.configure(text=badge_key[0], text_color=badge_colors[0], fg_color=badge_colors[1])

        with self._lock:
            pid, rgb = self._preview_id, self._preview_rgb

        if pid != self._rendered_id:
            self._rendered_id = pid
            if rgb is None:
                self.preview_canvas.itemconfig(self._preview_canvas_id, image="")
                self._preview_img = None
                self.placeholder.place(relx=0.5, rely=0.5, anchor="center")
            else:
                self.placeholder.place_forget()
                cw = max(320, self.preview_canvas.winfo_width())
                ch = max(180, self.preview_canvas.winfo_height())
                rh, rw = rgb.shape[:2]
                tw, th = self._fit_aspect(rw, rh, cw, ch)
                resized = cv2.resize(rgb, (tw, th), interpolation=cv2.INTER_LINEAR)
                if self._corner_mask_cache[0] != (tw, th):
                    alpha = np.array(make_rounded_mask(tw, th, 14), dtype=np.uint8)
                    self._corner_mask_cache = ((tw, th), alpha < 128)
                resized[self._corner_mask_cache[1]] = (8, 8, 10)
                tk_img = ImageTk.PhotoImage(Image.fromarray(resized))
                self._preview_img = tk_img
                self.preview_canvas.coords(self._preview_canvas_id, cw // 2, ch // 2)
                self.preview_canvas.itemconfig(self._preview_canvas_id, image=tk_img)

            if self._feed_win is not None and self._feed_win.winfo_exists() and self._feed_canvas is not None:
                fw = max(320, self._feed_canvas.winfo_width())
                fh = max(180, self._feed_canvas.winfo_height())
                if rgb is None:
                    self._feed_canvas.itemconfig(self._feed_canvas_id, image="")
                    self._feed_canvas.coords(self._feed_placeholder_id, fw // 2, fh // 2)
                    self._feed_canvas.itemconfig(self._feed_placeholder_id, state="normal")
                    self._feed_img = None
                else:
                    rh, rw = rgb.shape[:2]
                    tw, th = self._fit_aspect(rw, rh, fw, fh)
                    feed_rgb = cv2.resize(rgb, (tw, th), interpolation=cv2.INTER_LINEAR)
                    feed_tk = ImageTk.PhotoImage(Image.fromarray(feed_rgb))
                    self._feed_img = feed_tk
                    self._feed_canvas.itemconfig(self._feed_placeholder_id, state="hidden")
                    self._feed_canvas.coords(self._feed_canvas_id, fw // 2, fh // 2)
                    self._feed_canvas.itemconfig(self._feed_canvas_id, image=feed_tk)

        self.after(8 if st["streaming"] else 40, self._ui_tick)

    def _on_close(self) -> None:
        self._stop_event.set()
        for fn in (self.virtual_cam.stop, self.server.stop, self.processor.close):
            try:
                fn()
            except Exception:
                pass
        self.destroy()


def main() -> None:
    winmm = None
    if platform.system() == "Windows":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
            winmm = ctypes.windll.winmm
            winmm.timeBeginPeriod(1)
        except Exception:
            winmm = None
    try:
        DeskCamApp().mainloop()
    finally:
        if winmm is not None:
            try:
                winmm.timeEndPeriod(1)
            except Exception:
                pass


if __name__ == "__main__":
    main()
