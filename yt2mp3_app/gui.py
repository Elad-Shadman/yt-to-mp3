"""Desktop GUI for YT to MP3."""

from __future__ import annotations

import json
import os
import queue
import threading
import time
import webbrowser
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

from . import APP_NAME, __version__
from . import updater
from .retag import RetagOutcome, UnidentifiedSong, data_dir, retag_song
from .core import (
    BITRATES,
    DEFAULT_BITRATE,
    ConversionOptions,
    ConversionResult,
    convert_url,
    default_output_dir,
    resource_path,
    validate_links,
)

# Palette
BG = "#f4f5f9"
CARD = "#ffffff"
INK = "#111827"
MUTED = "#6b7280"
BORDER = "#e5e7eb"
INPUT_BG = "#f9fafb"
ACCENT = "#e11d48"
ACCENT_HOVER = "#be123c"
ACCENT_DISABLED = "#f3b3c2"
SOFT_BG = "#f3f4f6"
SOFT_HOVER = "#e5e7eb"
LOG_BG = "#111827"
UPDATE_BG = "#eef2ff"
UPDATE_BORDER = "#c7d2fe"
UPDATE_INK = "#3730a3"
UPDATE_CHECK_INTERVAL = 20 * 3600  # automatic check at most about once a day
LOG_BORDER = "#1f2937"

LINK_PLACEHOLDER = (
    "https://www.youtube.com/watch?v=...\n"
    "https://youtu.be/...       (one link per line)"
)

QUALITY_CHOICES = (
    "MP3  ·  128 kbps  (smaller files)",
    "MP3  ·  192 kbps  (recommended)",
    "MP3  ·  256 kbps",
    "MP3  ·  320 kbps  (best)",
    "WAV  ·  lossless  (large files)",
)
WAV_CHOICE = QUALITY_CHOICES[-1]


def _font(size: int, weight: str = "normal") -> tuple[str, int, str]:
    return ("Segoe UI", size, weight)


def _quality_label(bitrate: int, audio_format: str = "mp3") -> str:
    if str(audio_format).lower() == "wav":
        return WAV_CHOICE
    for label in QUALITY_CHOICES:
        if f"·  {bitrate} kbps" in label:
            return label
    return QUALITY_CHOICES[1]


def _format_from_label(label: str) -> str:
    return "wav" if label.strip().upper().startswith("WAV") else "mp3"


def _bitrate_from_label(label: str) -> int:
    for part in label.split("·"):
        words = part.split()
        if len(words) >= 2 and words[1] == "kbps":
            try:
                value = int(words[0])
            except ValueError:
                break
            return value if value in BITRATES else DEFAULT_BITRATE
    return DEFAULT_BITRATE


def _describe(label: str) -> str:
    """Short text for logs, e.g. 'MP3 192 kbps' or 'WAV (lossless)'."""
    if _format_from_label(label) == "wav":
        return "WAV (lossless)"
    return f"MP3 {_bitrate_from_label(label)} kbps"


def _settings_file() -> Path:
    return data_dir() / "settings.json"


def _load_settings() -> dict[str, Any]:
    try:
        data = json.loads(_settings_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_settings(data: dict[str, Any]) -> None:
    try:
        path = _settings_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _format_speed(speed: float | None) -> str:
    if not speed or speed <= 0:
        return ""
    if speed >= 1024 * 1024:
        return f"{speed / (1024 * 1024):.1f} MB/s"
    return f"{speed / 1024:.0f} KB/s"


def _shorten(text: str, limit: int = 52) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


class MP3App:
    """Main application window."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.settings = _load_settings()
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._running = False
        self._planned_total = 0
        self._results: list[ConversionResult] = []
        self._failed_urls: list[str] = []
        self._unidentified: list[UnidentifiedSong] = []
        self._fix_dialog: FixNamesDialog | None = None
        self._files_this_url = 0
        self._saved_count = 0
        self._last_percent_bucket = -1
        self._output_dir = self._initial_output_dir()
        self._poll_job: str | None = None

        self._configure_window()
        self._configure_styles()
        self._build_ui()
        self._bind_shortcuts()
        self._refresh_placeholder()
        self._ui_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._update_info: updater.ReleaseInfo | None = None
        self._update_busy = False
        self._pending_update_file: Path | None = None
        self._poll_job = self.root.after(60, self._poll_queue)
        self._after_update_cleanup()
        if self.settings.get("check_updates", True):
            self.root.after(1500, lambda: self._check_updates(manual=False))

    # ------------------------------------------------------------------ setup
    def _initial_output_dir(self) -> Path:
        saved = self.settings.get("output_dir")
        if isinstance(saved, str) and saved.strip():
            return Path(os.path.expandvars(saved)).expanduser()
        return default_output_dir()

    def _configure_window(self) -> None:
        self.root.title(f"{APP_NAME} — YouTube to MP3 / WAV")
        self.root.configure(bg=BG)
        self.root.minsize(780, 680)
        width, height = 880, 740
        try:
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            x = max(0, (screen_w - width) // 2)
            y = max(0, (screen_h - height) // 3)
            self.root.geometry(f"{width}x{height}+{x}+{y}")
        except tk.TclError:
            self.root.geometry(f"{width}x{height}")

        try:
            icon = resource_path("assets", "app.ico")
            if icon.is_file():
                self.root.iconbitmap(str(icon))
        except tk.TclError:
            pass

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Accent.Horizontal.TProgressbar",
            troughcolor="#e5e7eb",
            background=ACCENT,
            bordercolor="#e5e7eb",
            lightcolor=ACCENT,
            darkcolor=ACCENT,
            thickness=8,
        )
        style.configure(
            "Quality.TCombobox",
            fieldbackground=INPUT_BG,
            background=INPUT_BG,
            foreground=INK,
            arrowcolor=MUTED,
            bordercolor=BORDER,
            lightcolor=INPUT_BG,
            darkcolor=INPUT_BG,
            padding=(8, 5),
            relief="flat",
        )
        style.map(
            "Quality.TCombobox",
            fieldbackground=[("readonly", INPUT_BG), ("disabled", "#f3f4f6")],
            foreground=[("readonly", INK), ("disabled", "#9ca3af")],
            selectbackground=[("readonly", INPUT_BG)],
            selectforeground=[("readonly", INK)],
            arrowcolor=[("disabled", "#d1d5db")],
            bordercolor=[("focus", ACCENT)],
        )
        self.root.option_add("*TCombobox*Listbox.background", "#ffffff")
        self.root.option_add("*TCombobox*Listbox.foreground", INK)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
        self.root.option_add("*TCombobox*Listbox.font", _font(10))

    def _build_ui(self) -> None:
        outer = tk.Frame(self.root, bg=BG)
        outer.pack(fill="both", expand=True, padx=26, pady=(18, 18))

        self._build_header(outer)
        self._build_update_bar(outer)
        self._build_links_card(outer)
        self._build_options_card(outer)
        self._build_actions(outer)
        self._build_progress(outer)
        self._build_log(outer)
        self._set_running(False)
        self._log("Ready. Paste a YouTube link above and press Convert.", "muted")

    def _build_header(self, parent: tk.Frame) -> None:
        header = tk.Frame(parent, bg=BG)
        header.pack(fill="x", pady=(0, 14))
        self._header = header

        left = tk.Frame(header, bg=BG)
        left.pack(side="left", fill="x", expand=True)
        tk.Label(
            left,
            text="YouTube  →  MP3 / WAV",
            font=_font(24, "bold"),
            fg=INK,
            bg=BG,
        ).pack(anchor="w")
        tk.Label(
            left,
            text="Paste links. Pick a format. Get audio files.",
            font=_font(10),
            fg=MUTED,
            bg=BG,
        ).pack(anchor="w", pady=(2, 0))

        badge = tk.Label(
            header,
            text="MP3 128 – 320 kbps  •  lossless WAV",
            font=_font(9, "bold"),
            fg="#9f1239",
            bg="#ffe4e9",
            padx=12,
            pady=6,
        )
        badge.pack(side="right", anchor="e", pady=(8, 0))

    def _build_update_bar(self, parent: tk.Frame) -> None:
        """Notice shown when a newer version is available (hidden by default)."""
        bar = tk.Frame(parent, bg=UPDATE_BG, highlightbackground=UPDATE_BORDER, highlightthickness=1)
        self.update_bar = bar
        self.update_text = tk.StringVar(value="")
        tk.Label(
            bar, textvariable=self.update_text, font=_font(10, "bold"), fg=UPDATE_INK,
            bg=UPDATE_BG, anchor="w", justify="left",
        ).pack(side="left", fill="x", expand=True, padx=(14, 8), pady=9)

        def bar_button(text: str, command: Any, primary: bool = False) -> tk.Button:
            normal, hover = ("#4f46e5", "#4338ca") if primary else (UPDATE_BG, "#e0e7ff")
            btn = tk.Button(
                bar, text=text, command=command, font=_font(9, "bold"),
                fg="#ffffff" if primary else UPDATE_INK, bg=normal,
                activeforeground="#ffffff" if primary else UPDATE_INK, activebackground=hover,
                disabledforeground="#a5b4fc", relief="flat", bd=0, highlightthickness=0,
                padx=12, pady=4, cursor="hand2",
            )
            self._bind_hover(btn, normal, hover)
            return btn

        self.update_later_btn = bar_button("Later", self._update_later)
        self.update_later_btn.pack(side="right", padx=(0, 10), pady=6)
        self.update_notes_btn = bar_button("What's new", self._open_release_page)
        self.update_notes_btn.pack(side="right", padx=(0, 4), pady=6)
        self.update_now_btn = bar_button("Update now", self._update_now, primary=True)
        self.update_now_btn.pack(side="right", padx=(0, 4), pady=6)

    def _build_links_card(self, parent: tk.Frame) -> None:
        card = tk.Frame(
            parent,
            bg=CARD,
            highlightbackground=BORDER,
            highlightcolor=BORDER,
            highlightthickness=1,
        )
        card.pack(fill="x")

        top = tk.Frame(card, bg=CARD)
        top.pack(fill="x", padx=16, pady=(12, 8))
        tk.Label(top, text="YouTube links", font=_font(11, "bold"), fg=INK, bg=CARD).pack(
            side="left"
        )
        tk.Label(
            top, text="videos, Shorts, or playlists", font=_font(9), fg=MUTED, bg=CARD
        ).pack(side="left", padx=(10, 0), pady=(2, 0))

        self.clear_btn = self._soft_button(top, "Clear", self._clear_links)
        self.clear_btn.pack(side="right")
        self.paste_btn = self._soft_button(top, "Paste", self._paste_links)
        self.paste_btn.pack(side="right", padx=(0, 8))

        text_wrap = tk.Frame(card, bg=CARD)
        text_wrap.pack(fill="x", padx=16, pady=(0, 16))
        self.links_text = tk.Text(
            text_wrap,
            height=4,
            wrap="word",
            font=_font(10),
            bg=INPUT_BG,
            fg=INK,
            insertbackground=INK,
            selectbackground="#fecdd3",
            selectforeground=INK,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            padx=10,
            pady=8,
            undo=True,
            maxundo=50,
        )
        self.links_text.pack(fill="x", side="left", expand=True)
        self.links_text.bind("<<Modified>>", self._on_links_modified)

        # The hint is an overlay, not text inside the box, so it can never be
        # selected, copied, or mixed up with real links.
        self.placeholder_label = tk.Label(
            text_wrap,
            text=LINK_PLACEHOLDER,
            font=_font(10),
            fg="#9ca3af",
            bg=INPUT_BG,
            justify="left",
            anchor="nw",
            cursor="xterm",
        )
        self.placeholder_label.bind("<Button-1>", lambda _e: self.links_text.focus_set())
        self.placeholder_label.bind("<Button-3>", lambda e: self._show_edit_menu(e, self.links_text))

    def _build_options_card(self, parent: tk.Frame) -> None:
        card = tk.Frame(
            parent,
            bg=CARD,
            highlightbackground=BORDER,
            highlightcolor=BORDER,
            highlightthickness=1,
        )
        card.pack(fill="x", pady=(12, 0))
        inner = tk.Frame(card, bg=CARD)
        inner.pack(fill="x", padx=16, pady=14)
        inner.grid_columnconfigure(0, weight=1)
        inner.grid_columnconfigure(1, weight=0)

        tk.Label(inner, text="Save to", font=_font(10, "bold"), fg=INK, bg=CARD).grid(
            row=0, column=0, sticky="w"
        )
        tk.Label(inner, text="Format & quality", font=_font(10, "bold"), fg=INK, bg=CARD).grid(
            row=0, column=1, sticky="w", padx=(16, 0)
        )

        folder_row = tk.Frame(inner, bg=CARD)
        folder_row.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.folder_var = tk.StringVar(value=str(self._output_dir))
        self.folder_entry = tk.Entry(
            folder_row,
            textvariable=self.folder_var,
            font=_font(10),
            bg=INPUT_BG,
            fg=INK,
            insertbackground=INK,
            selectbackground="#fecdd3",
            selectforeground=INK,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
        )
        self.folder_entry.pack(side="left", fill="x", expand=True, ipady=6)
        self._install_edit_support(self.folder_entry)
        self.browse_btn = self._soft_button(folder_row, "Browse…", self._browse_folder)
        self.browse_btn.pack(side="left", padx=(8, 0), ipady=1)

        self.quality_var = tk.StringVar(
            value=_quality_label(
                int(self.settings.get("bitrate", DEFAULT_BITRATE)),
                str(self.settings.get("format", "mp3")),
            )
        )
        self.quality_combo = ttk.Combobox(
            inner,
            textvariable=self.quality_var,
            values=QUALITY_CHOICES,
            state="readonly",
            style="Quality.TCombobox",
            font=_font(10),
            width=31,
        )
        self.quality_combo.grid(row=1, column=1, sticky="ew", padx=(16, 0), pady=(6, 0))

        self.playlist_var = tk.BooleanVar(value=bool(self.settings.get("include_playlist", False)))
        self.playlist_check = tk.Checkbutton(
            inner,
            text="Download full playlists when the link is a playlist or channel",
            variable=self.playlist_var,
            font=_font(9),
            fg=MUTED,
            bg=CARD,
            activebackground=CARD,
            activeforeground=INK,
            selectcolor=CARD,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.playlist_check.grid(row=2, column=0, columnspan=2, sticky="w", pady=(10, 0))

        self.skip_var = tk.BooleanVar(value=bool(self.settings.get("skip_existing", True)))
        self.skip_check = tk.Checkbutton(
            inner,
            text="Skip songs that are already in the folder (handy for re-syncing a playlist)",
            variable=self.skip_var,
            font=_font(9),
            fg=MUTED,
            bg=CARD,
            activebackground=CARD,
            activeforeground=INK,
            selectcolor=CARD,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.skip_check.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))

        self.identify_var = tk.BooleanVar(value=bool(self.settings.get("identify_songs", True)))
        self.identify_check = tk.Checkbutton(
            inner,
            text="Find the exact song name, artist, album and cover (looks the title up on MusicBrainz)",
            variable=self.identify_var,
            font=_font(9),
            fg=MUTED,
            bg=CARD,
            activebackground=CARD,
            activeforeground=INK,
            selectcolor=CARD,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.identify_check.grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _build_actions(self, parent: tk.Frame) -> None:
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=(14, 0))

        self.convert_btn = tk.Button(
            row,
            text="Convert",
            command=self._start_conversion,
            font=_font(11, "bold"),
            fg="#ffffff",
            bg=ACCENT,
            activeforeground="#ffffff",
            activebackground=ACCENT_HOVER,
            disabledforeground="#ffffff",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=26,
            pady=10,
            cursor="hand2",
        )
        self.convert_btn.pack(side="left")
        self._bind_hover(self.convert_btn, ACCENT, ACCENT_HOVER)

        self.cancel_btn = self._soft_button(row, "Cancel", self._cancel_conversion)
        self.cancel_btn.configure(text="Cancel", padx=16, pady=10)
        self.cancel_btn.pack(side="left", padx=(8, 0))

        self.retry_btn = self._soft_button(row, "Retry failed", self._retry_failed)
        self.retry_btn.configure(padx=16, pady=10)
        # Packed only after a run that had failures.

        self.fix_btn = self._soft_button(row, "Fix song names", self._open_fix_dialog)
        self.fix_btn.configure(padx=16, pady=10)
        # Packed only after a run that saved songs MusicBrainz didn't know.

        self.open_btn = self._soft_button(row, "Open folder", self._open_folder)
        self.open_btn.configure(padx=16, pady=10)
        self.open_btn.pack(side="right")

    def _build_progress(self, parent: tk.Frame) -> None:
        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="x", pady=(14, 0))
        self.progress = ttk.Progressbar(
            wrap,
            style="Accent.Horizontal.TProgressbar",
            mode="determinate",
            maximum=100,
            value=0,
        )
        self.progress.pack(fill="x")

        row = tk.Frame(wrap, bg=BG)
        row.pack(fill="x", pady=(7, 0))
        self.percent_var = tk.StringVar(value="")
        tk.Label(
            row,
            textvariable=self.percent_var,
            font=_font(10, "bold"),
            fg=ACCENT,
            bg=BG,
            width=9,
            anchor="e",
        ).pack(side="right")
        self.status_var = tk.StringVar(value="Ready when you are.")
        self.status_label = tk.Label(
            row,
            textvariable=self.status_var,
            font=_font(9),
            fg=MUTED,
            bg=BG,
            anchor="w",
            justify="left",
        )
        self.status_label.pack(side="left", fill="x", expand=True)

    def _build_log(self, parent: tk.Frame) -> None:
        card = tk.Frame(parent, bg=LOG_BORDER)
        card.pack(fill="both", expand=True, pady=(12, 0))
        inner = tk.Frame(card, bg=LOG_BG)
        inner.pack(fill="both", expand=True, padx=1, pady=1)

        header = tk.Frame(inner, bg=LOG_BG)
        header.pack(fill="x", padx=14, pady=(9, 0))
        tk.Label(header, text="ACTIVITY", font=_font(8, "bold"), fg="#9ca3af", bg=LOG_BG).pack(
            side="left"
        )
        self.check_updates_link = tk.Label(
            header,
            text="Check for updates",
            font=_font(8, "underline"),
            fg="#93c5fd",
            bg=LOG_BG,
            cursor="hand2",
        )
        self.check_updates_link.pack(side="right")
        self.check_updates_link.bind("<Button-1>", lambda _e: self._check_updates(manual=True))
        tk.Label(
            header,
            text=f"v{__version__}  •  yt-dlp + FFmpeg  •  ",
            font=_font(8),
            fg="#6b7280",
            bg=LOG_BG,
        ).pack(side="right")

        self.log_text = tk.Text(
            inner,
            height=6,
            wrap="word",
            font=_font(9),
            bg=LOG_BG,
            fg="#e5e7eb",
            selectbackground="#374151",
            selectforeground="#ffffff",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=14,
            pady=8,
            cursor="arrow",
        )
        self.log_text.pack(fill="both", expand=True)
        self.log_text.tag_configure("normal", foreground="#e5e7eb")
        self.log_text.tag_configure("muted", foreground="#9ca3af")
        self.log_text.tag_configure("info", foreground="#93c5fd")
        self.log_text.tag_configure("success", foreground="#86efac")
        self.log_text.tag_configure("warning", foreground="#fcd34d")
        self.log_text.tag_configure("error", foreground="#fca5a5")
        self.log_text.configure(state="disabled")
        self._log_lines = 0

    def _soft_button(self, parent: tk.Misc, text: str, command: Any) -> tk.Button:
        btn = tk.Button(
            parent,
            text=text,
            command=command,
            font=_font(9, "bold"),
            fg=INK,
            bg=SOFT_BG,
            activeforeground=INK,
            activebackground=SOFT_HOVER,
            disabledforeground="#9ca3af",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=12,
            pady=5,
            cursor="hand2",
        )
        self._bind_hover(btn, SOFT_BG, SOFT_HOVER)
        return btn

    @staticmethod
    def _bind_hover(button: tk.Button, normal_bg: str, hover_bg: str) -> None:
        def on_enter(_event: tk.Event[Any]) -> None:
            if str(button.cget("state")) != "disabled":
                button.configure(bg=hover_bg)

        def on_leave(_event: tk.Event[Any]) -> None:
            if str(button.cget("state")) != "disabled":
                button.configure(bg=normal_bg)

        button.bind("<Enter>", on_enter)
        button.bind("<Leave>", on_leave)
        button._normal_bg = normal_bg  # type: ignore[attr-defined]
        button._hover_bg = hover_bg  # type: ignore[attr-defined]

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-Return>", self._on_ctrl_enter)
        self.root.bind("<Control-KP_Enter>", self._on_ctrl_enter)
        self._install_edit_support(self.links_text)

    # Windows virtual-key codes. Tk matches Ctrl+V etc. by the typed letter,
    # which breaks with non-Latin keyboard layouts (Hebrew Ctrl+V gives "ה").
    # The key code is the physical key, so it works in every layout.
    _EDIT_KEYCODES = {
        65: "<<SelectAll>>",  # A
        67: "<<Copy>>",  # C
        86: "<<Paste>>",  # V
        88: "<<Cut>>",  # X
        90: "<<Undo>>",  # Z
        89: "<<Redo>>",  # Y
    }

    def _install_edit_support(self, widget: tk.Text | tk.Entry) -> None:
        widget.bind("<Control-KeyPress>", self._on_edit_shortcut)
        widget.bind("<Button-3>", lambda e: self._show_edit_menu(e, widget))
        widget.bind("<App>", lambda e: self._show_edit_menu(e, widget, at_cursor=True))
        widget.bind("<Shift-F10>", lambda e: self._show_edit_menu(e, widget, at_cursor=True))

    def _on_edit_shortcut(self, event: tk.Event[Any]) -> str | None:
        action = self._EDIT_KEYCODES.get(event.keycode)
        if action is None:
            return None
        shift = bool(event.state & 0x0001)
        if action == "<<Undo>>" and shift:
            action = "<<Redo>>"
        self._edit_action(event.widget, action)
        return "break"

    def _edit_action(self, widget: Any, action: str) -> None:
        if action == "<<SelectAll>>":
            if isinstance(widget, tk.Text):
                widget.tag_add("sel", "1.0", "end-1c")
                widget.mark_set("insert", "end-1c")
            else:
                widget.select_range(0, "end")
                widget.icursor("end")
            return
        if action in ("<<Undo>>", "<<Redo>>") and isinstance(widget, tk.Text):
            try:
                widget.edit_undo() if action == "<<Undo>>" else widget.edit_redo()
            except tk.TclError:
                pass  # nothing to undo/redo
            return
        widget.event_generate(action)
        if isinstance(widget, tk.Text):
            widget.see("insert")

    def _show_edit_menu(self, event: tk.Event[Any], widget: Any, at_cursor: bool = False) -> str:
        editable = str(widget.cget("state")) != "disabled"
        if isinstance(widget, tk.Text):
            has_sel = bool(widget.tag_ranges("sel"))
            has_text = bool(widget.get("1.0", "end-1c"))
        else:
            has_sel = widget.selection_present()
            has_text = bool(widget.get())
        try:
            has_clip = bool(self.root.clipboard_get())
        except tk.TclError:
            has_clip = False

        def state(enabled: bool) -> str:
            return "normal" if enabled else "disabled"

        menu = tk.Menu(self.root, tearoff=0, font=_font(9))
        menu.add_command(label="Cut", accelerator="Ctrl+X", state=state(editable and has_sel),
                         command=lambda: self._edit_action(widget, "<<Cut>>"))
        menu.add_command(label="Copy", accelerator="Ctrl+C", state=state(has_sel),
                         command=lambda: self._edit_action(widget, "<<Copy>>"))
        menu.add_command(label="Paste", accelerator="Ctrl+V", state=state(editable and has_clip),
                         command=lambda: self._edit_action(widget, "<<Paste>>"))
        menu.add_separator()
        menu.add_command(label="Select all", accelerator="Ctrl+A", state=state(has_text),
                         command=lambda: self._edit_action(widget, "<<SelectAll>>"))
        if widget is self.links_text:
            menu.add_command(label="Clear", state=state(editable and has_text), command=self._clear_links)
        widget.focus_set()
        if at_cursor:
            x, y = widget.winfo_rootx() + 20, widget.winfo_rooty() + 20
        else:
            x, y = event.x_root, event.y_root
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()
        return "break"

    def _on_ctrl_enter(self, _event: tk.Event[Any]) -> str:
        if not self._running:
            self._start_conversion()
        return "break"

    # ----------------------------------------------------------- placeholder
    def _refresh_placeholder(self) -> None:
        if self.links_text.get("1.0", "end-1c"):
            self.placeholder_label.place_forget()
        else:
            # Line up with the Text widget's border (1) + padding (10, 8).
            self.placeholder_label.place(x=11, y=9)

    def _on_links_modified(self, _event: tk.Event[Any]) -> None:
        self._refresh_placeholder()
        self.links_text.edit_modified(False)

    def _get_links_text(self) -> str:
        return self.links_text.get("1.0", "end-1c")

    def _set_links_text(self, value: str) -> None:
        state = str(self.links_text.cget("state"))
        if state == "disabled":
            self.links_text.configure(state="normal")
        self.links_text.delete("1.0", "end")
        if value:
            self.links_text.insert("1.0", value)
        if state == "disabled":
            self.links_text.configure(state="disabled")
        self._refresh_placeholder()

    # --------------------------------------------------------------- actions
    def _paste_links(self) -> None:
        if self._running:
            return
        try:
            clip = self.root.clipboard_get()
        except tk.TclError:
            clip = ""
        clip = (clip or "").strip()
        if not clip:
            self._flash_status("Clipboard is empty — copy a YouTube link first.")
            return

        existing = self._get_links_text().strip()
        combined = f"{existing}\n{clip}" if existing else clip
        self._set_links_text(combined + "\n")
        self.links_text.focus_set()
        self.links_text.mark_set("insert", "end-1c")
        self.links_text.see("end")
        self._flash_status("Link pasted. Press Convert when you're ready.")

    def _clear_links(self) -> None:
        if self._running:
            return
        self._set_links_text("")
        self.links_text.focus_set()
        self._flash_status("Ready when you are.")

    def _flash_status(self, message: str) -> None:
        if not self._running:
            self.status_var.set(message)

    def _browse_folder(self) -> None:
        if self._running:
            return
        current = Path(os.path.expandvars(self.folder_var.get().strip() or str(self._output_dir))).expanduser()
        initial = current if current.exists() else (current.parent if current.parent.exists() else Path.home())
        try:
            chosen = filedialog.askdirectory(
                parent=self.root,
                title="Choose where to save audio files",
                initialdir=str(initial),
                mustexist=False,
            )
        except tk.TclError:
            chosen = ""
        if chosen:
            self.folder_var.set(str(Path(chosen)))
            self._flash_status("Output folder updated.")

    def _open_folder(self) -> None:
        path = self._current_output_dir(create=True)
        if path is None:
            return
        try:
            os.startfile(str(path))  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            try:
                import subprocess

                subprocess.Popen(["explorer", str(path)])
            except OSError:
                messagebox.showerror(APP_NAME, f"Couldn't open the folder:\n{path}", parent=self.root)

    def _current_output_dir(self, *, create: bool = False) -> Path | None:
        raw = self.folder_var.get().strip().strip('"') or str(default_output_dir())
        path = Path(os.path.expandvars(raw)).expanduser()
        if create:
            try:
                path.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                messagebox.showerror(
                    APP_NAME,
                    f"Can't open the output folder:\n{path}\n\n{exc}",
                    parent=self.root,
                )
                return None
            if not path.is_dir():
                messagebox.showerror(
                    APP_NAME,
                    f"That location is not a folder:\n{path}",
                    parent=self.root,
                )
                return None
        return path

    # -------------------------------------------------------------- logging
    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self._log_lines = 0

    def _log(self, message: str, tag: str = "normal") -> None:
        self.log_text.configure(state="normal")
        if self._log_lines:
            self.log_text.insert("end", "\n")
        self.log_text.insert("end", message, (tag,))
        self.log_text.configure(state="disabled")
        self.log_text.see("end")
        self._log_lines += 1

    # ------------------------------------------------------------- run state
    def _set_running(self, running: bool) -> None:
        self._running = running
        normal_or_disabled = "disabled" if running else "normal"

        self.links_text.configure(state=normal_or_disabled)
        self.folder_entry.configure(state=normal_or_disabled)
        self.quality_combo.configure(state="disabled" if running else "readonly")
        self.playlist_check.configure(state=normal_or_disabled)
        self.skip_check.configure(state=normal_or_disabled)
        self.identify_check.configure(state=normal_or_disabled)

        for button in (self.paste_btn, self.clear_btn, self.browse_btn):
            button.configure(state=normal_or_disabled)
            if running:
                button.configure(bg=SOFT_BG, cursor="arrow")
            else:
                button.configure(bg=SOFT_BG, cursor="hand2")

        if running:
            self.convert_btn.configure(
                text="Converting…", state="disabled", bg=ACCENT_DISABLED, cursor="arrow"
            )
            self.cancel_btn.configure(state="normal", text="Cancel", bg=SOFT_BG, cursor="hand2")
            self.open_btn.configure(state="disabled", cursor="arrow")
            self.retry_btn.pack_forget()
            self.fix_btn.pack_forget()
        else:
            self.convert_btn.configure(
                text="Convert", state="normal", bg=ACCENT, cursor="hand2"
            )
            self.cancel_btn.configure(state="disabled", text="Cancel", bg=SOFT_BG, cursor="arrow")
            self.open_btn.configure(state="normal", bg=SOFT_BG, cursor="hand2")

    def _reset_progress(self) -> None:
        self.progress.configure(value=0)
        self.percent_var.set("")
        self._last_percent_bucket = -1

    # -------------------------------------------------------------- start run
    def _start_conversion(self) -> None:
        if self._running:
            return

        raw_links = self._get_links_text()
        allow_playlist = bool(self.playlist_var.get())
        urls, problems = validate_links(raw_links, allow_playlist=allow_playlist)
        if problems:
            self._clear_log()
            for problem in problems:
                self._log(f"Link problem  •  {problem}", "error")
            self.status_var.set("Check the links above, then try again.")
            self.percent_var.set("")
            first = problems[0]
            if len(problems) > 1:
                first += f"\n\n(+{len(problems) - 1} more — see the activity log)"
            messagebox.showwarning("Check your links", first, parent=self.root)
            return

        output_dir = self._current_output_dir(create=False)
        assert output_dir is not None
        try:
            output_dir.mkdir(parents=True, exist_ok=True)
            if not output_dir.is_dir():
                raise NotADirectoryError(str(output_dir))
        except OSError as exc:
            self._clear_log()
            self._log(f"Can't use the output folder: {exc}", "error")
            self.status_var.set("Choose a valid output folder.")
            messagebox.showerror(
                APP_NAME,
                f"Can't use this output folder:\n{output_dir}\n\n{exc}",
                parent=self.root,
            )
            return

        quality_label = self.quality_var.get()
        bitrate = _bitrate_from_label(quality_label)
        audio_format = _format_from_label(quality_label)
        self._run_format = audio_format.upper()
        options = ConversionOptions(
            output_dir=output_dir,
            bitrate=bitrate,
            audio_format=audio_format,
            include_playlist=allow_playlist,
            skip_existing=bool(self.skip_var.get()),
            identify_songs=bool(self.identify_var.get()),
        )
        self._output_dir = output_dir
        self.folder_var.set(str(output_dir))
        self._persist_settings(output_dir=str(output_dir))

        self._drain_queue()
        self._cancel_event = threading.Event()
        self._planned_total = len(urls)
        self._results = []
        self._unidentified = []
        if self._fix_dialog is not None:
            self._fix_dialog.close()
        self._saved_count = 0
        self._files_this_url = 0

        self._clear_log()
        self._reset_progress()
        self._log(
            f"Converting {len(urls)} link{'s' if len(urls) != 1 else ''}  •  "
            f"{_describe(quality_label)}  •  {output_dir}",
            "info",
        )
        self._set_running(True)
        self.progress.configure(value=0)
        self.status_var.set("Starting…")
        self.percent_var.set("")

        self._worker = threading.Thread(
            target=self._worker_main,
            args=(urls, options),
            daemon=True,
            name="yt2mp3-worker",
        )
        self._worker.start()

    def _drain_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break

    def _worker_main(self, urls: list[str], options: ConversionOptions) -> None:
        for index, url in enumerate(urls, start=1):
            if self._cancel_event.is_set():
                break
            self._queue.put(
                {"type": "worker_url_start", "index": index, "total": len(urls), "url": url}
            )
            try:
                result = convert_url(
                    url,
                    options,
                    on_event=self._queue.put,
                    cancel_event=self._cancel_event,
                )
            except Exception as exc:  # last-resort safety net for the GUI thread
                result = ConversionResult(url=url, status="error", error=str(exc) or exc.__class__.__name__)
            self._queue.put(
                {
                    "type": "worker_url_done",
                    "index": index,
                    "total": len(urls),
                    "result": result,
                }
            )
        self._queue.put({"type": "worker_finished"})

    # ------------------------------------------------------------ queue pump
    def _poll_queue(self) -> None:
        try:
            while True:
                try:
                    event = self._queue.get_nowait()
                except queue.Empty:
                    break
                self._handle_event(event)
            while True:
                try:
                    ui_event = self._ui_queue.get_nowait()
                except queue.Empty:
                    break
                self._handle_ui_event(ui_event)
        finally:
            try:
                self._poll_job = self.root.after(60, self._poll_queue)
            except tk.TclError:
                self._poll_job = None

    def _handle_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "worker_url_start":
            self._files_this_url = 0
            self._last_percent_bucket = -1
            self._reset_progress()
            if event.get("total", 1) > 1:
                self._log(f"[{event.get('index')}/{event.get('total')}] {event.get('url')}", "muted")
        elif kind == "item_start":
            self._last_percent_bucket = -1
            title = event.get("title") or "YouTube video"
            self._progress_title = _shorten(title)
            index, count = event.get("index"), event.get("count")
            suffix = f"  ({index}/{count})" if index and count else ""
            self.status_var.set(f"Downloading  •  {self._progress_title}{suffix}")
            self.progress.configure(value=0)
            self.percent_var.set("0%")
            self._log(f"Downloading  •  {title}{suffix}", "normal")
        elif kind == "progress":
            percent = event.get("percent")
            if percent is None:
                return
            self.progress.configure(value=max(0.0, min(100.0, float(percent))))
            self.percent_var.set(f"{percent:.0f}%")
            speed = _format_speed(event.get("speed"))
            title = getattr(self, "_progress_title", "")
            detail = f"{percent:.0f}%" + (f"  •  {speed}" if speed else "")
            if title:
                self.status_var.set(f"Downloading  •  {title}  •  {detail}")
        elif kind == "stage":
            stage = event.get("stage")
            if stage == "converting":
                label = self.quality_var.get()
                fmt = _format_from_label(label).upper()
                self.status_var.set(f"Converting  •  {_describe(label)}")
                self.percent_var.set(fmt)
            elif stage == "metadata":
                self.status_var.set("Adding title and artist info…")
            elif stage == "thumbnail":
                self.status_var.set("Embedding cover art…")
        elif kind == "identified":
            extra = ", ".join(str(v) for v in (event.get("album"), event.get("year")) if v)
            label = "Your name" if event.get("manual") else "Identified"
            self._log(
                f"{label}  •  {event.get('artist')} – {event.get('title')}"
                + (f"  ({extra})" if extra else ""),
                "info",
            )
            self.status_var.set(f"Found  •  {_shorten(str(event.get('artist')) + ' – ' + str(event.get('title')))}")
        elif kind == "not_identified":
            reason = "Not found on MusicBrainz" if event.get("reachable", True) else "Lookup skipped"
            self._log(f"{reason}  •  saving as {event.get('name')}", "muted")
        elif kind == "skipped":
            path = Path(str(event.get("path") or ""))
            self._log(f"Already saved  •  {path.name}", "muted")
        elif kind == "file_done":
            self._files_this_url += 1
            self._saved_count += 1
            self.progress.configure(value=100)
            self.percent_var.set("Done")
            path = Path(str(event.get("path") or ""))
            self._log(f"Saved  •  {path.name}", "success")
        elif kind == "log":
            level = event.get("level")
            message = str(event.get("message") or "").strip()
            if level == "warning":
                self._log(f"Warning  •  {message}", "warning")
            elif level == "error":
                self._log(f"Error  •  {message}", "error")
        elif kind == "worker_url_done":
            result: ConversionResult = event["result"]
            self._results.append(result)
            self._unidentified.extend(result.unidentified)
            if result.status == "success":
                if self._files_this_url == 0:
                    # Safety net in case a postprocessor hook didn't report files.
                    for path in result.files:
                        self._saved_count += 1
                        self._log(f"Saved  •  {Path(path).name}", "success")
                if result.issues:
                    self._log(
                        f"Finished with {len(result.issues)} warning"
                        f"{'s' if len(result.issues) != 1 else ''}  •  {_shorten(result.url, 46)}",
                        "warning",
                    )
            elif result.status == "skipped":
                count = len(result.skipped)
                self._log(
                    f"Nothing new  •  {count} song{'s' if count != 1 else ''} already in the folder",
                    "muted",
                )
            elif result.status == "error":
                self._log(f"Failed  •  {result.error}", "error")
            elif result.status == "cancelled":
                self._log("Cancelled.", "muted")
        elif kind == "worker_finished":
            self._finish_run()

    def _finish_run(self) -> None:
        was_cancelled = self._cancel_event.is_set()
        self._set_running(False)

        self._notify_finished()
        self._offer_name_fixes(open_now=not was_cancelled)
        ok = sum(1 for r in self._results if r.status in ("success", "skipped"))
        failed = sum(1 for r in self._results if r.status == "error")
        self._failed_urls = [r.url for r in self._results if r.status == "error"]
        total_skipped = sum(len(r.skipped) for r in self._results)
        skipped_note = f"  •  {total_skipped} already saved" if total_skipped else ""
        cancelled = any(r.status == "cancelled" for r in self._results) or was_cancelled
        completed = len(self._results)
        unprocessed = max(0, self._planned_total - completed)
        total_files = sum(len(r.files) for r in self._results if r.status == "success")
        fmt = getattr(self, "_run_format", "MP3")
        mp3_word = fmt if total_files == 1 else f"{fmt}s"

        if cancelled:
            if total_files:
                self.status_var.set(
                    f"Cancelled  •  {total_files} {mp3_word} already saved to {self._output_dir}"
                )
                self._log(
                    f"Cancelled  •  {total_files} file{'s' if total_files != 1 else ''} kept.",
                    "warning",
                )
            else:
                self.status_var.set("Cancelled — nothing was saved.")
                self._log("Cancelled — nothing was saved.", "muted")
            if self.percent_var.get() in ("", "0%"):
                self.percent_var.set("Cancelled")
            return

        if failed == 0 and ok > 0 and unprocessed == 0:
            self.progress.configure(value=100)
            self.percent_var.set("Done")
            self.status_var.set(
                f"Done  •  {total_files} {mp3_word} saved{skipped_note}  •  {self._output_dir}"
            )
            self._log(
                f"All done  •  {total_files} {mp3_word} saved{skipped_note}  •  {self._output_dir}",
                "success",
            )
        elif ok > 0:
            self.percent_var.set("Done")
            self.status_var.set(
                f"Finished with errors  •  {ok} of {self._planned_total} links converted  •  {total_files} {mp3_word} saved"
            )
            self._log(
                f"Finished with errors  •  {ok} converted, {failed} failed  •  {self._output_dir}",
                "warning",
            )
            self._show_retry()
        else:
            self.percent_var.set("Failed")
            self.progress.configure(value=0)
            self.status_var.set("Conversion failed — see the activity log for details.")
            self._log("Nothing was converted. Check the error above and try again.", "error")
            self._show_retry()

    # ------------------------------------------------------ fix song names
    def _offer_name_fixes(self, *, open_now: bool) -> None:
        songs = [s for s in self._unidentified if s.path.is_file()]
        self._unidentified = songs
        if not songs:
            return
        count = len(songs)
        self.fix_btn.configure(text=f"Fix song names ({count})", state="normal", cursor="hand2")
        self.fix_btn.pack(side="left", padx=(8, 0))
        self._log(
            f"{count} song{'s were' if count != 1 else ' was'} not found on MusicBrainz  •  "
            "press \"Fix song names\" to correct the artist, title and album.",
            "info",
        )
        if open_now:
            self._open_fix_dialog()

    def _open_fix_dialog(self) -> None:
        if self._running or not self._unidentified:
            return
        if self._fix_dialog is not None and self._fix_dialog.alive:
            self._fix_dialog.focus()
            return
        self._fix_dialog = FixNamesDialog(self, self._unidentified)

    def _on_names_fixed(self, outcomes: list[RetagOutcome]) -> None:
        for outcome in outcomes:
            if outcome.error:
                self._log(f"Not saved  •  {outcome.song.display_name}  •  {outcome.error}", "error")
            elif outcome.path is not None:
                self._log(f"Fixed  •  {outcome.path.name}", "success")

    def _show_retry(self) -> None:
        if not self._failed_urls:
            return
        count = len(self._failed_urls)
        self.retry_btn.configure(text=f"Retry failed ({count})", state="normal", cursor="hand2")
        self.retry_btn.pack(side="left", padx=(8, 0))

    def _retry_failed(self) -> None:
        if self._running or not self._failed_urls:
            return
        self._set_links_text("\n".join(self._failed_urls) + "\n")
        self._start_conversion()

    def _notify_finished(self) -> None:
        """Flash the taskbar button (and chime) when the window isn't focused."""
        try:
            if self.root.focus_displayof() is not None:
                return
        except (tk.TclError, KeyError):
            pass
        try:
            self.root.bell()
        except tk.TclError:
            pass
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            class FLASHWINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.UINT),
                    ("hwnd", wintypes.HWND),
                    ("dwFlags", wintypes.DWORD),
                    ("uCount", wintypes.UINT),
                    ("dwTimeout", wintypes.DWORD),
                ]

            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            # FLASHW_ALL | FLASHW_TIMERNOFG: flash until the window is brought forward.
            info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 0x3 | 0xC, 0, 0)
            ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
        except Exception:
            pass

    def _cancel_conversion(self) -> None:
        if not self._running:
            return
        self._cancel_event.set()
        self.cancel_btn.configure(state="disabled", text="Cancelling…", cursor="arrow")
        self.status_var.set("Cancelling — finishing the current step…")
        self._log("Cancellation requested. Waiting for the current step to stop…", "warning")

    # ------------------------------------------------------------------ close
    def _persist_settings(self, **extra: Any) -> None:
        """Save the current choices, keeping other keys (e.g. update state)."""
        raw = self.folder_var.get().strip().strip('"')
        label = self.quality_var.get()
        values: dict[str, Any] = {
            "bitrate": _bitrate_from_label(label),
            "format": _format_from_label(label),
            "include_playlist": bool(self.playlist_var.get()),
            "skip_existing": bool(self.skip_var.get()),
            "identify_songs": bool(self.identify_var.get()),
        }
        if raw:
            values["output_dir"] = raw
        values.update(extra)
        self.settings.update(values)
        _save_settings(self.settings)

    # --------------------------------------------------------------- updates
    def _after_update_cleanup(self) -> None:
        updated_from = self.settings.pop("updating_from", None)
        if updater.cleanup_after_update() or updated_from:
            self._log(f"Updated to version {__version__}.", "success")
            _save_settings(self.settings)
        # The previous version may still be closing; try once more shortly.
        self.root.after(8000, updater.cleanup_after_update)

    def _check_updates(self, manual: bool) -> None:
        if self._update_busy:
            return
        if not manual:
            last = float(self.settings.get("last_update_check", 0) or 0)
            if time.time() - last < UPDATE_CHECK_INTERVAL:
                return
        self._update_busy = True
        if manual:
            self.check_updates_link.configure(text="Checking…")

        def work() -> None:
            try:
                info = updater.check_for_update()
                self._ui_queue.put({"type": "update_checked", "info": info, "manual": manual})
            except updater.UpdateError as exc:
                self._ui_queue.put({"type": "update_check_failed", "error": str(exc), "manual": manual})
            except Exception as exc:
                self._ui_queue.put({"type": "update_check_failed", "error": str(exc), "manual": manual})

        threading.Thread(target=work, daemon=True, name="yt2mp3-update-check").start()

    def _show_update_bar(self, text: str, *, now: bool = True, notes: bool = True, later: bool = True,
                         now_text: str = "Update now", later_text: str = "Later") -> None:
        self.update_text.set(text)
        for btn, show in ((self.update_now_btn, now), (self.update_notes_btn, notes), (self.update_later_btn, later)):
            if show:
                btn.configure(state="normal")
                if not btn.winfo_ismapped():
                    btn.pack(side="right", padx=(0, 10 if btn is self.update_later_btn else 4), pady=6,
                             before=self._first_visible_bar_button(btn))
            else:
                btn.pack_forget()
        self.update_now_btn.configure(text=now_text)
        self.update_later_btn.configure(text=later_text)
        if not self.update_bar.winfo_ismapped():
            self.update_bar.pack(fill="x", pady=(0, 12), after=self._header)

    def _first_visible_bar_button(self, btn: tk.Button) -> Any:
        # Keep the order Update now | What's new | Later (packed right to left).
        order = [self.update_later_btn, self.update_notes_btn, self.update_now_btn]
        for later in order[order.index(btn) + 1:]:
            if later.winfo_manager():
                return later
        return None

    def _hide_update_bar(self) -> None:
        self.update_bar.pack_forget()

    def _handle_ui_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        manual = bool(event.get("manual"))
        if kind == "update_checked":
            self._update_busy = False
            self.check_updates_link.configure(text="Check for updates")
            self._persist_settings(last_update_check=time.time())
            info: updater.ReleaseInfo | None = event.get("info")
            if info is None:
                if manual:
                    self._show_update_bar(f"You're up to date (version {__version__}).",
                                          now=False, notes=False, later_text="OK")
                return
            if not manual and self.settings.get("skip_version") == info.version:
                return
            self._update_info = info
            self._show_update_bar(
                f"Version {info.version} is available (you have {__version__}).",
                now_text="Update now" if updater.can_self_update() else "Download",
            )
        elif kind == "update_check_failed":
            self._update_busy = False
            self.check_updates_link.configure(text="Check for updates")
            if manual:
                self._show_update_bar(str(event.get("error")), now=False, later_text="OK")
        elif kind == "update_progress":
            percent = event.get("percent")
            label = f"{percent:.0f}%" if percent is not None else "…"
            version = self._update_info.version if self._update_info else ""
            self.update_text.set(f"Downloading version {version}  •  {label}")
        elif kind == "update_downloaded":
            self._install_update(event["path"])
        elif kind == "names_fixed":
            outcomes: list[RetagOutcome] = event["outcomes"]
            self._on_names_fixed(outcomes)
            dialog = event.get("dialog")
            if isinstance(dialog, FixNamesDialog):
                dialog.show_outcomes(outcomes)
        elif kind == "update_failed":
            self._update_busy = False
            self._show_update_bar(f"Update failed: {event.get('error')}", now_text="Try again")
            self._log(f"Update failed  •  {event.get('error')}", "error")

    def _open_release_page(self) -> None:
        url = self._update_info.page_url if self._update_info else updater.RELEASES_PAGE
        webbrowser.open(url)

    def _update_later(self) -> None:
        if self._update_info is not None and self.update_later_btn.cget("text") == "Later":
            # Don't bring this version up again; a newer one will still show.
            self._persist_settings(skip_version=self._update_info.version)
        self._hide_update_bar()

    def _update_now(self) -> None:
        info = self._update_info
        if info is None or self._update_busy:
            return
        if not updater.can_self_update():
            self._open_release_page()
            return
        if self._running:
            messagebox.showinfo(
                "Update after converting",
                "A conversion is running. Press Update now again when it has finished.",
                parent=self.root,
            )
            return
        if self._pending_update_file is not None and self._pending_update_file.exists():
            self._install_update(self._pending_update_file)
            return
        self._update_busy = True
        self._show_update_bar(f"Downloading version {info.version}  •  0%", now=False, notes=False, later=False)
        target_dir = updater.current_exe().parent

        def work() -> None:
            try:
                path = updater.download_update(
                    info,
                    target_dir,
                    on_progress=lambda pct: self._ui_queue.put({"type": "update_progress", "percent": pct}),
                )
                self._ui_queue.put({"type": "update_downloaded", "path": path})
            except Exception as exc:  # UpdateError, or anything unexpected
                self._ui_queue.put({"type": "update_failed", "error": str(exc) or exc.__class__.__name__})

        threading.Thread(target=work, daemon=True, name="yt2mp3-update-download").start()

    def _install_update(self, path: Path) -> None:
        self._update_busy = False
        if self._running:
            # A conversion started while downloading; install when it's done.
            self._pending_update_file = Path(path)
            self._show_update_bar("The update is ready. Press Install when the conversion finishes.",
                                  notes=False, now_text="Install")
            return
        self._update_busy = True
        self._show_update_bar("Installing the update — the app will restart…", now=False, notes=False, later=False)
        self.root.update_idletasks()
        try:
            self._persist_settings(updating_from=__version__)
            updater.install_and_restart(Path(path))
        except (updater.UpdateError, OSError) as exc:
            self.settings.pop("updating_from", None)
            _save_settings(self.settings)
            self._pending_update_file = None
            self._ui_queue.put({"type": "update_failed", "error": str(exc)})
            return
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        self.root.destroy()

    def _on_close(self) -> None:
        if self._running:
            if not messagebox.askyesno(
                "Quit while converting?",
                "A conversion is still running. Quit anyway?\n\nAny unfinished download will be cancelled.",
                parent=self.root,
            ):
                return
            self._cancel_event.set()
        try:
            self._persist_settings()
        except Exception:
            pass
        if self._poll_job is not None:
            try:
                self.root.after_cancel(self._poll_job)
            except tk.TclError:
                pass
        self.root.destroy()


class FixNamesDialog:
    """Window listing songs MusicBrainz didn't know, to fix their names."""

    FIELDS = (("artist", "Artist"), ("title", "Title"), ("album", "Album"))

    def __init__(self, app: MP3App, songs: list[UnidentifiedSong]) -> None:
        self.app = app
        self.songs = songs
        self.alive = True
        self._busy = False
        win = tk.Toplevel(app.root)
        self.win = win
        win.title("Fix song names")
        win.configure(bg=BG)
        win.transient(app.root)
        win.minsize(640, 320)
        height = min(140 + 118 * len(songs), 620)
        win.geometry(f"760x{height}")
        try:
            icon = resource_path("assets", "app.ico")
            if icon.is_file():
                win.iconbitmap(str(icon))
        except tk.TclError:
            pass
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _e: self.close())

        count = len(songs)
        head = tk.Frame(win, bg=BG)
        head.pack(fill="x", padx=20, pady=(16, 8))
        tk.Label(
            head,
            text=f"{count} song{'s' if count != 1 else ''} not found on MusicBrainz",
            font=_font(13, "bold"), fg=INK, bg=BG,
        ).pack(anchor="w")
        tk.Label(
            head,
            text="These were saved with a name taken from the YouTube title. Correct the artist, "
                 "title and album, then press Save. Rows you leave alone stay as they are.",
            font=_font(9), fg=MUTED, bg=BG, justify="left", wraplength=700,
        ).pack(anchor="w", pady=(2, 0))

        # Bottom bar first, so it stays visible when the window is small.
        bottom = tk.Frame(win, bg=BG)
        bottom.pack(side="bottom", fill="x", padx=20, pady=(8, 16))
        self.rename_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            bottom, text="Rename the files to \"Artist - Title\"", variable=self.rename_var,
            font=_font(9), fg=INK, bg=BG, activebackground=BG, selectcolor=CARD,
            highlightthickness=0, bd=0,
        ).pack(side="left")
        self.close_btn = app._soft_button(bottom, "Close", self.close)
        self.close_btn.configure(padx=16, pady=8)
        self.close_btn.pack(side="right")
        self.save_btn = tk.Button(
            bottom, text="Save", command=self.save, font=_font(10, "bold"), fg="#ffffff", bg=ACCENT,
            activeforeground="#ffffff", activebackground=ACCENT_HOVER, disabledforeground="#ffffff",
            relief="flat", bd=0, highlightthickness=0, padx=22, pady=8, cursor="hand2",
        )
        self.save_btn.pack(side="right", padx=(0, 8))
        app._bind_hover(self.save_btn, ACCENT, ACCENT_HOVER)

        # Scrollable list of songs.
        body = tk.Frame(win, bg=BG)
        body.pack(fill="both", expand=True, padx=(20, 8))
        canvas = tk.Canvas(body, bg=BG, highlightthickness=0, bd=0)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        rows = tk.Frame(canvas, bg=BG)
        window_id = canvas.create_window((0, 0), window=rows, anchor="nw")
        rows.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(window_id, width=e.width - 4))

        def on_wheel(event: tk.Event[Any]) -> None:
            if canvas.yview() != (0.0, 1.0):
                canvas.yview_scroll(int(-event.delta / 120) or (-1 if event.delta > 0 else 1), "units")

        win.bind("<MouseWheel>", on_wheel)
        win.bind("<Button-4>", lambda _e: canvas.yview_scroll(-1, "units"))
        win.bind("<Button-5>", lambda _e: canvas.yview_scroll(1, "units"))

        self.vars: list[dict[str, tk.StringVar]] = []
        self.status: list[tk.Label] = []
        self.file_labels: list[tk.Label] = []
        first_entry: tk.Entry | None = None
        for song in songs:
            card = tk.Frame(rows, bg=CARD, highlightbackground=BORDER, highlightcolor=BORDER, highlightthickness=1)
            card.pack(fill="x", pady=(0, 8))
            inner = tk.Frame(card, bg=CARD)
            inner.pack(fill="x", padx=12, pady=10)
            for col in (1, 3, 5):
                inner.grid_columnconfigure(col, weight=1)
            file_label = tk.Label(inner, text=song.path.name, font=_font(9, "bold"), fg=INK, bg=CARD, anchor="w")
            file_label.grid(row=0, column=0, columnspan=5, sticky="w")
            status = tk.Label(inner, text="", font=_font(9, "bold"), fg=MUTED, bg=CARD, anchor="e")
            status.grid(row=0, column=5, sticky="e")
            tk.Label(
                inner, text=f"YouTube: {song.youtube_title}", font=_font(8), fg=MUTED, bg=CARD, anchor="w",
            ).grid(row=1, column=0, columnspan=6, sticky="w", pady=(0, 6))
            values = {
                "artist": tk.StringVar(value=song.artist or ""),
                "title": tk.StringVar(value=song.title),
                "album": tk.StringVar(value=song.album or ""),
            }
            for i, (key, label) in enumerate(self.FIELDS):
                tk.Label(inner, text=label, font=_font(9), fg=MUTED, bg=CARD).grid(
                    row=2, column=i * 2, sticky="w", padx=(0 if i == 0 else 10, 6)
                )
                entry = tk.Entry(
                    inner, textvariable=values[key], font=_font(10), bg=INPUT_BG, fg=INK,
                    insertbackground=INK, selectbackground="#fecdd3", selectforeground=INK,
                    relief="flat", bd=0, highlightthickness=1, highlightbackground=BORDER,
                    highlightcolor=ACCENT, width=14,
                )
                entry.grid(row=2, column=i * 2 + 1, sticky="ew", ipady=4)
                entry.bind("<Return>", lambda _e: self.save())
                app._install_edit_support(entry)
                if first_entry is None:
                    first_entry = entry
            self.vars.append(values)
            self.status.append(status)
            self.file_labels.append(file_label)
        if first_entry is not None:
            first_entry.focus_set()
            first_entry.select_range(0, "end")

    def focus(self) -> None:
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()

    def close(self) -> None:
        if self._busy:
            return
        self.alive = False
        try:
            self.win.destroy()
        except tk.TclError:
            pass

    def _changes(self) -> list[tuple[int, str, str, str]]:
        changes = []
        for index, (song, values) in enumerate(zip(self.songs, self.vars)):
            artist, title, album = (" ".join(values[k].get().split()) for k in ("artist", "title", "album"))
            if (artist, title, album) != (song.artist or "", song.title, song.album or ""):
                changes.append((index, artist, title, album))
        return changes

    def save(self) -> None:
        if self._busy:
            return
        changes = self._changes()
        if not changes:
            self.close()
            return
        for index, _artist, title, _album in changes:
            if not title:
                self.status[index].configure(text="Title can't be empty", fg=ACCENT)
                return
        self._busy = True
        self.save_btn.configure(text="Saving…", state="disabled", bg=ACCENT_DISABLED, cursor="arrow")
        self.close_btn.configure(state="disabled")
        for index, *_ in changes:
            self.status[index].configure(text="Saving…", fg=MUTED)
        rename = bool(self.rename_var.get())
        jobs = [(self.songs[i], artist, title, album) for i, artist, title, album in changes]
        ui_queue = self.app._ui_queue

        def work() -> None:
            outcomes = [
                retag_song(song, title=title, artist=artist, album=album, rename=rename)
                for song, artist, title, album in jobs
            ]
            ui_queue.put({"type": "names_fixed", "outcomes": outcomes, "dialog": self})

        threading.Thread(target=work, daemon=True, name="yt2mp3-retag").start()

    def show_outcomes(self, outcomes: list[RetagOutcome]) -> None:
        self._busy = False
        if not self.alive:
            return
        try:
            self.save_btn.configure(text="Save", state="normal", bg=ACCENT, cursor="hand2")
            self.close_btn.configure(state="normal")
            for outcome in outcomes:
                index = self.songs.index(outcome.song)
                self.file_labels[index].configure(text=outcome.song.path.name)
                if outcome.error:
                    self.status[index].configure(text=_shorten(outcome.error, 60), fg=ACCENT)
                else:
                    self.status[index].configure(text="Saved ✓", fg="#047857")
        except tk.TclError:
            pass


def _enable_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def main() -> None:
    _enable_dpi_awareness()
    root = tk.Tk()
    MP3App(root)
    root.mainloop()
