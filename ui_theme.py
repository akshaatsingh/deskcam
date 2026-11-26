"""Apple Pro Dark Mode theme constants and minimal reusable widgets for DeskCam."""

from __future__ import annotations

import platform
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw

FONT_FAMILY = (
    "Segoe UI"
    if platform.system() == "Windows"
    else "SF Pro Display"
    if platform.system() == "Darwin"
    else "DejaVu Sans"
)

COLORS = {
    "bg_root": "#000000",
    "bg_surface": "#111113",
    "bg_card": "#1C1C1E",
    "bg_card_alt": "#242426",
    "bg_elevated": "#2C2C2E",
    "border": "#38383A",
    "border_subtle": "#2C2C2E",
    "text_primary": "#F5F5F7",
    "text_secondary": "#D1D1D6",
    "text_muted": "#8E8E93",
    "accent": "#0A84FF",
    "accent_hover": "#3399FF",
    "accent_soft": "#0E2A47",
    "accent_text": "#64B5FF",
    "success": "#30D158",
    "success_hover": "#28B84C",
    "success_soft": "#0E331B",
    "success_text": "#75F096",
    "warning": "#FF9F0A",
    "warning_soft": "#3B2607",
    "warning_text": "#FFD075",
    "danger": "#FF453A",
    "danger_hover": "#E63B30",
    "danger_soft": "#3D1616",
    "danger_text": "#FF9A94",
    "preview_bg": "#08080A",
}


def make_font(size: int, weight: str = "normal") -> ctk.CTkFont:
    return ctk.CTkFont(family=FONT_FAMILY, size=size, weight=weight)


def make_rounded_mask(width: int, height: int, radius: int) -> Image.Image:
    """Create a smooth anti-aliased alpha mask for rounded previews/thumbnails."""
    scale = 2
    mask = Image.new("L", (width * scale, height * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, width * scale - 1, height * scale - 1),
        radius=radius * scale,
        fill=255,
    )
    return mask.resize((width, height), Image.Resampling.LANCZOS)


def round_pil_corners(image: Image.Image, radius: int) -> Image.Image:
    rgba = image.convert("RGBA")
    if radius > 0:
        rgba.putalpha(make_rounded_mask(rgba.width, rgba.height, radius))
    return rgba


class StatusPill(ctk.CTkFrame):
    """Compact status pill showing current pairing/webcam state."""

    STYLES = {
        "waiting": (COLORS["warning_soft"], "#66420D", COLORS["warning"], COLORS["warning_text"], "Waiting for Phone"),
        "paired": (COLORS["accent_soft"], "#1B4B7A", COLORS["accent"], COLORS["accent_text"], "Phone Ready"),
        "connected": (COLORS["accent_soft"], "#1F5A94", COLORS["accent"], COLORS["accent_text"], "Phone Connected"),
        "live": (COLORS["success_soft"], "#1D6134", COLORS["success"], COLORS["success_text"], "Live on Webcam"),
    }

    def __init__(self, master, **kwargs):
        super().__init__(master, corner_radius=999, border_width=1, height=34, **kwargs)
        self.grid_propagate(False)
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(padx=14, pady=5)
        self._dot = ctk.CTkFrame(row, width=8, height=8, corner_radius=999)
        self._dot.pack(side="left", padx=(0, 8))
        self._label = ctk.CTkLabel(row, text="", font=make_font(12, "bold"))
        self._label.pack(side="left")
        self._state: Optional[str] = None
        self.set_state("waiting")

    def set_state(self, state: str) -> None:
        if state == self._state:
            return
        self._state = state
        bg, border, dot, text_color, label = self.STYLES.get(state, self.STYLES["waiting"])
        self.configure(fg_color=bg, border_color=border)
        self._dot.configure(fg_color=dot)
        self._label.configure(text=label, text_color=text_color)


class StepGuideStrip(ctk.CTkFrame):
    """3-step progress bar across the top of the app."""

    STEPS = ("1. Scan QR with Phone", "2. Choose Background", "3. Turn On Virtual Cam")

    def __init__(self, master, **kwargs):
        super().__init__(
            master,
            fg_color=COLORS["bg_card"],
            border_color=COLORS["border_subtle"],
            border_width=1,
            corner_radius=14,
            **kwargs,
        )
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", padx=10, pady=7)
        self._items: list[tuple[ctk.CTkFrame, ctk.CTkLabel]] = []
        for idx, text in enumerate(self.STEPS):
            pill = ctk.CTkFrame(row, fg_color="transparent", corner_radius=10)
            pill.pack(side="left", expand=True, fill="x", padx=4)
            lbl = ctk.CTkLabel(pill, text=text, font=make_font(12, "bold"), pady=5)
            lbl.pack()
            self._items.append((pill, lbl))
            if idx < len(self.STEPS) - 1:
                ctk.CTkLabel(row, text="›", font=make_font(16, "bold"), text_color=COLORS["text_muted"], width=16).pack(side="left")
        self._last_progress: Optional[tuple[bool, bool]] = None
        self.set_progress(False, False)

    def set_progress(self, phone_connected: bool, live_on_cam: bool) -> None:
        key = (phone_connected, live_on_cam)
        if key == self._last_progress:
            return
        self._last_progress = key
        states = (
            ("done", "done", "done")
            if live_on_cam
            else ("done", "active", "active")
            if phone_connected
            else ("active", "idle", "idle")
        )
        palette = {
            "done": (COLORS["success_soft"], COLORS["success_text"]),
            "active": (COLORS["accent_soft"], COLORS["accent_text"]),
            "idle": ("transparent", COLORS["text_muted"]),
        }
        for (pill, lbl), st in zip(self._items, states):
            bg, fg = palette[st]
            pill.configure(fg_color=bg)
            lbl.configure(text_color=fg)


class InfoModal(ctk.CTkToplevel):
    """Clean dark modal sheet for Help and OBS/Zoom instructions."""

    def __init__(
        self,
        master,
        title: str,
        sections: list[tuple[str, str]],
        action_label: Optional[str] = None,
        action_callback: Optional[Callable[[], None]] = None,
        secondary_label: Optional[str] = None,
        secondary_callback: Optional[Callable[[], None]] = None,
    ):
        super().__init__(master)
        self.title(title)
        self.geometry("540x500")
        self.minsize(480, 420)
        self.configure(fg_color=COLORS["bg_surface"])
        self.transient(master)
        self.grab_set()
        self.after(30, lambda: (self.lift(), self.focus_force()))

        ctk.CTkLabel(self, text=title, font=make_font(20, "bold"), text_color=COLORS["text_primary"], anchor="w").pack(
            fill="x", padx=22, pady=(20, 10)
        )

        scroll = ctk.CTkScrollableFrame(
            self, fg_color=COLORS["bg_root"], border_color=COLORS["border_subtle"], border_width=1, corner_radius=14
        )
        scroll.pack(fill="both", expand=True, padx=22, pady=(0, 14))

        for heading, body in sections:
            card = ctk.CTkFrame(scroll, fg_color=COLORS["bg_card"], corner_radius=12)
            card.pack(fill="x", padx=8, pady=6)
            ctk.CTkLabel(card, text=heading, font=make_font(13, "bold"), text_color=COLORS["text_primary"], anchor="w").pack(
                fill="x", padx=14, pady=(10, 4)
            )
            ctk.CTkLabel(
                card,
                text=body,
                font=make_font(12),
                text_color=COLORS["text_secondary"],
                justify="left",
                anchor="w",
                wraplength=430,
            ).pack(fill="x", padx=14, pady=(0, 12))

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.pack(fill="x", padx=22, pady=(0, 18))

        if action_label and action_callback:
            ctk.CTkButton(
                footer,
                text=action_label,
                height=36,
                corner_radius=999,
                fg_color=COLORS["accent"],
                hover_color=COLORS["accent_hover"],
                font=make_font(12, "bold"),
                command=action_callback,
            ).pack(side="left", padx=(0, 8))

        if secondary_label and secondary_callback:
            ctk.CTkButton(
                footer,
                text=secondary_label,
                height=36,
                corner_radius=999,
                fg_color=COLORS["bg_card"],
                hover_color=COLORS["bg_elevated"],
                border_color=COLORS["border"],
                border_width=1,
                font=make_font(12, "bold"),
                command=secondary_callback,
            ).pack(side="left")

        ctk.CTkButton(
            footer,
            text="Done",
            height=36,
            width=90,
            corner_radius=999,
            fg_color=COLORS["bg_elevated"],
            hover_color=COLORS["border"],
            font=make_font(12, "bold"),
            command=self.destroy,
        ).pack(side="right")
