"""Snapline - a compact Windows screenshot utility."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

try:
    from PIL import Image, ImageGrab, ImageTk
except ImportError:
    Image = ImageGrab = ImageTk = None

APP = "Snapline"
SOURCE_VERSION = "1.0.3"
RELEASE_API = "https://api.github.com/repos/outstanding-spring/Snapline/releases/latest"
ROOT = Path(os.getenv("APPDATA", Path.home())) / "Snapline"
CONFIG = ROOT / "settings.json"
HISTORY = ROOT / "history.json"
DEFAULTS = {"folder": str(Path.home() / "Pictures" / "Snapline"), "auto_save": True,
            "auto_copy": False, "startup": False, "hotkey": "<Control-Shift-s>"}


def app_version():
    if getattr(sys, "frozen", False):
        try:
            return (Path(sys._MEIPASS) / "app_version.txt").read_text(encoding="utf-8").strip()
        except (OSError, AttributeError):
            pass
    return SOURCE_VERSION


def version_parts(version):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("버전 형식을 확인할 수 없습니다.")
    return tuple(map(int, version.split(".")))


def latest_release():
    request = urllib.request.Request(RELEASE_API, headers={
        "User-Agent": "Snapline/" + app_version(), "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        release = json.load(response)
    tag = str(release.get("tag_name", ""))
    if not tag.startswith("v"):
        raise ValueError("GitHub 릴리스 버전을 확인할 수 없습니다.")
    version = tag[1:]
    version_parts(version)
    name = f"Snapline-Setup-{version}.exe"
    asset = next((item for item in release.get("assets", []) if item.get("name") == name), None)
    return version, asset


def download_release(version, asset, cancel, progress):
    name = f"Snapline-Setup-{version}.exe"
    url = f"https://github.com/outstanding-spring/Snapline/releases/download/v{version}/{name}"
    digest = str(asset.get("digest", ""))
    if asset.get("browser_download_url") != url or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise ValueError("설치 파일의 주소 또는 SHA-256 정보를 확인할 수 없습니다.")
    size = int(asset.get("size", 0))
    if size <= 0:
        raise ValueError("설치 파일 크기를 확인할 수 없습니다.")
    folder = Path(tempfile.gettempdir()) / "Snapline-updates"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    partial = folder / (name + "." + uuid.uuid4().hex + ".part")
    checksum, received, reported = hashlib.sha256(), 0, -1
    request = urllib.request.Request(url, headers={"User-Agent": "Snapline/" + app_version()})
    try:
        with urllib.request.urlopen(request, timeout=30) as response, partial.open("wb") as output:
            while not cancel.is_set():
                chunk = response.read(128 * 1024)
                if not chunk:
                    break
                received += len(chunk)
                if received > size:
                    raise ValueError("설치 파일 크기가 릴리스 정보와 다릅니다.")
                output.write(chunk); checksum.update(chunk)
                percent = received * 100 // size
                if percent != reported:
                    progress(percent); reported = percent
        if cancel.is_set():
            return None
        if received != size or checksum.hexdigest().lower() != digest[7:].lower():
            raise ValueError("설치 파일의 SHA-256 또는 크기가 릴리스 정보와 다릅니다.")
        partial.replace(target)
        return target
    finally:
        partial.unlink(missing_ok=True)


def tk_hotkey(value):
    """Normalize user and older saved hotkey spellings to Tk's event syntax."""
    raw = str(value or "Ctrl + Shift + S").strip()
    # Recover both normal labels and malformed values written by early builds,
    # such as <ctrl><shift>s or <ctrl-shifts>.
    compact = re.sub(r"[^a-z0-9]", "", raw.lower())
    mods = []
    for pattern, name in ((r"control|ctrl", "Control"), (r"shift", "Shift"),
                          (r"alt|option", "Alt"), (r"super|windows|win|meta", "Super")):
        if re.search(pattern, compact):
            mods.append(name)
            compact = re.sub(pattern, "", compact)
    key = compact if compact else "s"
    if re.fullmatch(r"f(?:[1-9]|1[0-2])", key):
        key = key.upper()
    elif len(key) == 1:
        key = key.lower()
    return "<" + "-".join(mods + ["KeyPress", key]) + ">"


def win32_capture_box(box):
    if ImageGrab is None:
        raise RuntimeError("Pillow가 필요합니다. requirements.txt의 패키지를 설치해 주세요.")
    # Capture the virtual desktop once, then crop using Windows' virtual-screen
    # origin. This avoids Pillow bbox offset differences on monitors left of (0,0).
    vx, vy, vw, vh = virtual_screen()
    desktop = ImageGrab.grab(all_screens=True).convert("RGB")
    sx, sy = desktop.width / vw, desktop.height / vh
    left, top, right, bottom = box
    crop = (round((left-vx)*sx), round((top-vy)*sy),
            round((right-vx)*sx), round((bottom-vy)*sy))
    crop = (max(0,crop[0]), max(0,crop[1]), min(desktop.width,crop[2]), min(desktop.height,crop[3]))
    if crop[2] <= crop[0] or crop[3] <= crop[1]:
        raise ValueError("선택 영역이 모니터 화면 밖에 있습니다.")
    return desktop.crop(crop)


class DesktopSnapshot:
    """A single image of the virtual desktop and its screen coordinates."""
    def __init__(self):
        self.bounds = virtual_screen()
        self.image = ImageGrab.grab(all_screens=True).convert("RGB")

    def crop(self, box):
        x, y, width, height = self.bounds
        sx, sy = self.image.width / width, self.image.height / height
        left, top, right, bottom = box
        crop = (max(0, round((left-x)*sx)), max(0, round((top-y)*sy)),
                min(self.image.width, round((right-x)*sx)), min(self.image.height, round((bottom-y)*sy)))
        if crop[2] <= crop[0] or crop[3] <= crop[1]:
            raise ValueError("선택 영역이 모니터 화면 밖에 있습니다.")
        return self.image.crop(crop)

    def display_image(self):
        _, _, width, height = self.bounds
        image = self.image.resize((width, height))
        return Image.blend(image, Image.new("RGB", image.size, "#10131b"), .23)


def enum_windows():
    user32 = ctypes.windll.user32
    result = []
    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def callback(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            length = user32.GetWindowTextLengthW(hwnd) + 1
            buf = ctypes.create_unicode_buffer(length)
            user32.GetWindowTextW(hwnd, buf, length)
            rect = wt.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)) and rect.right > rect.left and rect.bottom > rect.top:
                pid = wt.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                result.append((hwnd, pid.value, buf.value, (rect.left, rect.top, rect.right, rect.bottom)))
        return True
    user32.EnumWindows(callback, 0)
    # EnumWindows reports the actual front-to-back z order. Keep it intact.
    return result


def browser_header_height(hwnd):
    """Return an approximate browser toolbar height for known browser windows."""
    user32 = ctypes.windll.user32
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(wt.HWND(hwnd), ctypes.byref(pid))
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid.value)
    if not handle:
        return 0
    try:
        name = ctypes.create_unicode_buffer(32768)
        length = wt.DWORD(len(name))
        if not kernel32.QueryFullProcessImageNameW(handle, 0, name, ctypes.byref(length)):
            return 0
        if Path(name.value).name.lower() not in {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe",
                                                  "opera.exe", "vivaldi.exe", "whale.exe", "arc.exe"}:
            return 0
        try: dpi = user32.GetDpiForWindow(wt.HWND(hwnd)) or 96
        except AttributeError: dpi = 96
        return round(90 * dpi / 96)
    finally:
        kernel32.CloseHandle(handle)


def virtual_screen():
    user32 = ctypes.windll.user32
    x, y = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    return x, y, user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)


class Snapline:
    BG = "#10131b"
    PANEL = "#191e2a"
    CARD = "#202736"
    TEXT = "#f3f5fb"
    MUTED = "#99a4b8"
    RED = "#ff4d5e"
    ACCENT = "#7c6cff"

    def __init__(self, root):
        self.root = root
        ROOT.mkdir(parents=True, exist_ok=True)
        self.settings = DEFAULTS.copy()
        try:
            self.settings.update(json.loads(CONFIG.read_text(encoding="utf-8")))
        except Exception:
            pass
        self.settings["hotkey"] = tk_hotkey(self.settings.get("hotkey") or DEFAULTS["hotkey"])
        if self.settings.get("startup", False):
            self._startup(True)
        self.history = []
        try:
            self.history = json.loads(HISTORY.read_text(encoding="utf-8"))
        except Exception:
            pass
        self.root.title("Snapline")
        self.root.geometry("760x590")
        self.root.minsize(660, 520)
        self.root.configure(bg=self.BG)
        # Use the standard Windows Korean sans-serif font across the interface.
        self.root.option_add("*Font", "{맑은 고딕} 10")
        self.exiting = False
        self._popups = {}
        self.root.bind_class("SnaplinePopup", "<Escape>", self._close_popup)
        self.root.protocol("WM_DELETE_WINDOW", self._hide_to_tray)
        self.root.bind("<Escape>", lambda _e: self._hide_to_tray())
        self.root.bind("<Unmap>", self._on_main_unmap)
        self._style()
        self._build()
        self.hotkey_events = queue.Queue()
        self._start_hotkey_listener()
        self._start_tray_icon()
        self.root.after(100, self._poll_hotkey)

    def _hotkey_parts(self):
        label = self.settings.get("hotkey_label", "Ctrl + Shift + S")
        compact = re.sub(r"[^a-z0-9]", "", str(label).lower())
        mods = 0
        if "ctrl" in compact or "control" in compact: mods |= 0x0002
        if "shift" in compact: mods |= 0x0004
        if "alt" in compact: mods |= 0x0001
        if "win" in compact: mods |= 0x0008
        key = compact
        for word in ("control", "ctrl", "shift", "alt", "win"):
            key = key.replace(word, "")
        key = key or "s"
        if re.fullmatch(r"f(?:[1-9]|1[0-2])", key):
            vk = 0x70 + int(key[1:]) - 1
        else:
            vk = ctypes.windll.user32.VkKeyScanW(ord(key[0])) & 0xff
        return mods, vk

    def _start_hotkey_listener(self):
        def listen():
            user32 = ctypes.windll.user32
            mods, vk = self._hotkey_parts()
            if not user32.RegisterHotKey(None, 0xCAFE, mods, vk):
                self.hotkey_events.put("failed")
                return
            msg = wt.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == 0x0312 and msg.wParam == 0xCAFE:
                    self.hotkey_events.put("capture")
        self.hotkey_thread = threading.Thread(target=listen, daemon=True)
        self.hotkey_thread.start()

    def _poll_hotkey(self):
        try:
            while True:
                event = self.hotkey_events.get_nowait()
                if event == "capture": self.capture_region()
                elif event == "show": self._show_main()
                elif event == "exit": self._exit_app()
                elif event == "failed": self.status.set("단축키 등록 실패 · 다른 프로그램과 중복인지 확인하세요")
        except queue.Empty:
            pass
        if not self.exiting:
            self.root.after(100, self._poll_hotkey)

    def _tray_bitmap(self):
        from PIL import ImageDraw
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((3, 3, 61, 61), radius=16, fill=self.RED)
        draw.rectangle((17, 17, 47, 47), outline="white", width=3)
        draw.line((25, 32, 39, 32), fill="white", width=3)
        draw.line((32, 25, 32, 39), fill="white", width=3)
        return image

    def _start_tray_icon(self):
        try:
            import pystray
            menu = pystray.Menu(
                pystray.MenuItem("Snapline 열기", lambda icon, item: self.hotkey_events.put("show"), default=True),
                pystray.MenuItem("영역 캡처", lambda icon, item: self.hotkey_events.put("capture")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("완전히 종료", lambda icon, item: self.hotkey_events.put("exit")),
            )
            self.tray_icon = pystray.Icon(APP, self._tray_bitmap(), APP, menu)
            self.tray_icon.run_detached()
            self.root.withdraw()
        except Exception as exc:
            self.tray_icon = None
            self.root.deiconify()
            self.status.set("트레이 모듈이 필요합니다 · run_snapline.bat으로 실행해 주세요")
            messagebox.showwarning(APP, f"트레이 아이콘을 시작하지 못해 창을 표시합니다.\n{exc}")

    def _hide_to_tray(self):
        if not self.exiting:
            self.root.withdraw()

    def _manage_popup(self, window, on_close=None, focus=None):
        """Use the same Escape and title bar close behavior for app popups."""
        def close(_event=None):
            if window.winfo_exists():
                window.destroy()
                if on_close:
                    on_close()
            return "break"

        def forget(event):
            if event.widget is window:
                self._popups.pop(window, None)

        def tag_widget(widget):
            tags = widget.bindtags()
            if "SnaplinePopup" not in tags:
                widget.bindtags(("SnaplinePopup", *tags))

        def on_map(event):
            tag_widget(event.widget)

        self._popups[window] = close
        tag_widget(window)
        window.bind("<Map>", on_map, add="+")
        window.protocol("WM_DELETE_WINDOW", close)
        window.bind("<Destroy>", forget, add="+")
        if focus is not None:
            window.after_idle(lambda: focus.focus_force() if focus.winfo_exists() else None)
        return close

    def _close_popup(self, event):
        close = self._popups.get(event.widget.winfo_toplevel())
        if close:
            return close()

    def _restore_after_capture_cancel(self):
        self._show_main()

    def _on_main_unmap(self, event):
        if event.widget is self.root and self.root.state() == "iconic":
            self.root.after_idle(self._hide_to_tray)

    def _show_main(self):
        if not self.exiting:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()

    def _exit_app(self):
        if self.exiting:
            return
        self.exiting = True
        try:
            if self.tray_icon:
                self.tray_icon.stop()
        except Exception:
            pass
        self.root.destroy()

    def _style(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TCheckbutton", background=self.PANEL, foreground=self.TEXT)
        style.map("TCheckbutton", background=[("active", self.PANEL)])

    def _build(self):
        top = tk.Frame(self.root, bg=self.BG)
        top.pack(fill="x", padx=30, pady=(24, 14))
        mark = tk.Label(top, text="⌗", bg=self.RED, fg="white", font=("맑은 고딕", 22, "bold"), width=2)
        mark.pack(side="left", padx=(0, 12))
        titlebox = tk.Frame(top, bg=self.BG); titlebox.pack(side="left")
        tk.Label(titlebox, text="Snapline", bg=self.BG, fg=self.TEXT, font=("맑은 고딕", 20, "bold")).pack(anchor="w")
        tk.Label(titlebox, text="캡처를 빠르고 깔끔하게", bg=self.BG, fg=self.MUTED).pack(anchor="w")
        for label, command in (("캡처 목록", self.show_history), ("설정", self.show_settings),
                               ("업데이트", self.show_updates)):
            self._button(top, label, command, secondary=True).pack(side="right", padx=(8, 0))

        hero = tk.Frame(self.root, bg=self.PANEL, highlightthickness=1, highlightbackground="#292f3e")
        hero.pack(fill="x", padx=30, pady=8)
        tk.Label(hero, text="무엇을 캡처할까요?", bg=self.PANEL, fg=self.TEXT,
                 font=("맑은 고딕", 14, "bold")).pack(anchor="w", padx=20, pady=(18, 3))
        tk.Label(hero, text="모드를 선택하면 바로 캡처 화면으로 이동합니다.", bg=self.PANEL, fg=self.MUTED).pack(anchor="w", padx=20, pady=(0, 15))
        grid = tk.Frame(hero, bg=self.PANEL); grid.pack(fill="x", padx=14, pady=(0, 16))
        modes = [("▧", "영역 지정", "드래그해서 원하는 부분만", self.capture_region),
                 ("▣", "창 캡처", "열린 창에서 선택", self.capture_window),
                 ("▤", "전체 화면", "모든 화면 캡처", self.capture_full),
                 ("↔", "크기 지정", "위치와 크기를 입력", self.capture_size),
                 ("⇵", "스크롤 캡처", "내려가며 여러 장 연결", self.capture_scroll)]
        for i, item in enumerate(modes):
            self._mode_card(grid, *item).grid(row=i // 3, column=i % 3, sticky="nsew", padx=6, pady=6)
        for i in range(3): grid.columnconfigure(i, weight=1)
        quick = tk.Frame(self.root, bg=self.PANEL)
        quick.pack(fill="x", padx=30, pady=(10, 0))
        tk.Label(quick, text="빠른 설정", bg=self.PANEL, fg=self.TEXT, font=("맑은 고딕", 12, "bold")).pack(anchor="w", padx=18, pady=(14, 7))
        row = tk.Frame(quick, bg=self.PANEL); row.pack(fill="x", padx=16, pady=(0, 14))
        self.auto_save_var = tk.BooleanVar(value=self.settings.get("auto_save", True))
        self.auto_copy_var = tk.BooleanVar(value=self.settings.get("auto_copy", False))
        ttk.Checkbutton(row, text="자동 저장", variable=self.auto_save_var, command=self._quick_save).pack(side="left", padx=4)
        ttk.Checkbutton(row, text="클립보드에 자동 복사", variable=self.auto_copy_var, command=self._quick_save).pack(side="left", padx=14)
        self.status = tk.StringVar(value=f"단축키  {self.settings.get('hotkey_label', 'Ctrl + Shift + S')}     ·     캡처 후 자동 저장")
        tk.Label(self.root, textvariable=self.status, bg=self.BG, fg=self.MUTED, anchor="w").pack(fill="x", padx=32, pady=14)

    def _button(self, parent, text, command, secondary=False):
        return tk.Button(parent, text=text, command=command, bg=self.CARD if secondary else self.ACCENT,
                         fg=self.TEXT, activebackground=self.ACCENT, activeforeground="white", relief="flat",
                         padx=14, pady=8, cursor="hand2", font=("맑은 고딕", 9, "bold"))

    def _mode_card(self, parent, icon, title, desc, command):
        card = tk.Frame(parent, bg=self.CARD, padx=12, pady=12, cursor="hand2")
        tk.Label(card, text=icon, bg=self.CARD, fg=self.RED, font=("맑은 고딕", 20, "bold")).pack(anchor="w")
        tk.Label(card, text=title, bg=self.CARD, fg=self.TEXT, font=("맑은 고딕", 10, "bold")).pack(anchor="w", pady=(3, 0))
        tk.Label(card, text=desc, bg=self.CARD, fg=self.MUTED, font=("맑은 고딕", 8)).pack(anchor="w", pady=(2, 0))
        for widget in (card, *card.winfo_children()): widget.bind("<Button-1>", lambda e, fn=command: fn())
        return card

    def _quick_save(self):
        self.settings["auto_save"] = self.auto_save_var.get()
        self.settings["auto_copy"] = self.auto_copy_var.get()
        self._save_settings()

    def _save_settings(self):
        ROOT.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps(self.settings, ensure_ascii=False, indent=2), encoding="utf-8")

    def _place_virtual_overlay(self, window):
        """Move a Tk top-level to the true virtual desktop origin (which may be negative)."""
        vx, vy, vw, vh = virtual_screen()
        window.geometry(f"{vw}x{vh}+0+0")
        window.update_idletasks()
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, wt.UINT]
        user32.SetWindowPos.restype = wt.BOOL
        hwnd = user32.GetAncestor(wt.HWND(window.winfo_id()), 2)  # GA_ROOT: Tk's native top-level
        ok = user32.SetWindowPos(wt.HWND(hwnd), ctypes.c_void_p(-1),
                                 vx, vy, vw, vh, 0x0040)  # SWP_SHOWWINDOW
        if not ok:
            raise ctypes.WinError()

    def _freeze_screen(self, ready):
        self.root.withdraw()
        self.root.update_idletasks()
        def capture():
            try:
                # Wait for the desktop compositor to remove the main window.
                try: ctypes.windll.dwmapi.DwmFlush()
                except (AttributeError, OSError): pass
                snapshot = DesktopSnapshot()
                ready(snapshot)
            except Exception as exc:
                self._restore_after_capture_cancel()
                messagebox.showerror(APP, f"화면을 저장하지 못했습니다.\n{exc}")
        self.root.after(0, capture)

    def _show_snapshot(self, canvas, snapshot):
        canvas.image = ImageTk.PhotoImage(snapshot.display_image())
        canvas.create_image(0, 0, anchor="nw", image=canvas.image)

    def capture_region(self):
        self._freeze_screen(self._region_overlay)

    def _region_overlay(self, snapshot, on_done=None):
        vx, vy, vw, vh = snapshot.bounds
        overlay = tk.Toplevel(self.root)
        overlay.attributes("-topmost", True)
        overlay.configure(bg="#11131b"); overlay.overrideredirect(True)
        canvas = tk.Canvas(overlay, bg="#11131b", highlightthickness=0, cursor="crosshair"); canvas.pack(fill="both", expand=True)
        self._manage_popup(overlay, self._restore_after_capture_cancel, canvas)
        self._place_virtual_overlay(overlay)
        self._show_snapshot(canvas, snapshot)
        canvas.create_text(24, 24, anchor="nw", text="드래그하여 캡처 영역을 지정하세요  ·  Esc 취소", fill="white", font=("맑은 고딕", 14, "bold"))
        state = {"start": None, "rect": None, "guides": []}
        def down(e): state["start"] = (e.x+vx, e.y+vy)
        def move(e):
            if state["start"]:
                if state["rect"]: canvas.delete(state["rect"])
                for guide in state["guides"]: canvas.delete(guide)
                state["guides"] = []
                x, y = state["start"]
                ax, ay, bx, by = x-vx, y-vy, e.x, e.y
                state["rect"] = canvas.create_rectangle(ax, ay, bx, by, outline=self.RED, width=3)
                left,right=sorted((ax,bx)); top,bottom=sorted((ay,by))
                for frac in (1/3,2/3):
                    state["guides"].append(canvas.create_line(left+(right-left)*frac,top,left+(right-left)*frac,bottom,fill=self.RED,width=1,dash=(4,4)))
                    state["guides"].append(canvas.create_line(left,top+(bottom-top)*frac,right,top+(bottom-top)*frac,fill=self.RED,width=1,dash=(4,4)))
        def up(e):
            if not state["start"]: return
            x1, y1 = state["start"]; ex,ey=e.x+vx,e.y+vy
            box = (min(x1,ex), min(y1,ey), max(x1,ex), max(y1,ey))
            overlay.destroy()
            if box[2]-box[0] > 4 and box[3]-box[1] > 4:
                self._capture_box(box, on_done, snapshot)
            else:
                self.root.deiconify()
        canvas.bind("<ButtonPress-1>", down); canvas.bind("<B1-Motion>", move); canvas.bind("<ButtonRelease-1>", up)
        # Red rule-of-thirds guides while dragging.
        canvas.bind("<Motion>", lambda e: None)

    def capture_full(self):
        self._freeze_screen(lambda snapshot: self._finish_capture(snapshot.image))

    def capture_size(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("크기 지정 캡처"); dlg.configure(bg=self.PANEL); dlg.transient(self.root)
        tk.Label(dlg, text="캡처 크기 (px)", bg=self.PANEL, fg=self.TEXT,
                 font=("맑은 고딕", 15, "bold")).pack(anchor="w", padx=20, pady=(16, 8))
        width, height = tk.StringVar(value="800"), tk.StringVar(value="600")
        entries = []
        for label, value in (("가로", width), ("세로", height)):
            row = tk.Frame(dlg, bg=self.PANEL); row.pack(fill="x", padx=20, pady=5)
            tk.Label(row, text=label, bg=self.PANEL, fg=self.MUTED, width=6).pack(side="left")
            entry = tk.Entry(row, textvariable=value, bg=self.CARD, fg=self.TEXT,
                             insertbackground=self.TEXT, relief="flat", width=12)
            entry.pack(side="left", ipady=5); entries.append(entry)
        hint = tk.StringVar()
        tk.Label(dlg, textvariable=hint, bg=self.PANEL, fg=self.RED).pack(padx=20)
        def start(_event=None):
            try:
                w, h = int(width.get()), int(height.get())
                if w < 1 or h < 1: raise ValueError
            except ValueError:
                hint.set("가로와 세로에 1 이상의 정수를 입력하세요.")
                return "break"
            dlg.destroy()
            self._freeze_screen(lambda snapshot: self._size_overlay(w, h, snapshot))
            return "break"
        self._button(dlg, "위치 선택", start).pack(anchor="e", padx=20, pady=(4, 16))
        self._manage_popup(dlg, focus=entries[0])
        dlg.bind("<Return>", start)

    def _size_overlay(self, w, h, snapshot):
        vx, vy, vw, vh = snapshot.bounds
        ov = tk.Toplevel(self.root); ov.attributes("-topmost", True); ov.configure(bg="#10131b"); ov.overrideredirect(True)
        c = tk.Canvas(ov, bg="#10131b", highlightthickness=0, cursor="crosshair"); c.pack(fill="both", expand=True)
        self._manage_popup(ov, self._restore_after_capture_cancel, c)
        self._place_virtual_overlay(ov)
        self._show_snapshot(c, snapshot)
        c.create_text(24,24,anchor="nw",text=f"{w} × {h} 영역을 둘 위치를 클릭하세요  ·  Esc 취소",fill="white",font=("맑은 고딕",14,"bold"))
        rect = c.create_rectangle(0,0,w,h,outline=self.RED,width=3)
        c.bind("<Motion>",lambda e:c.coords(rect,e.x,e.y,e.x+w,e.y+h))
        def click(e):
            box=(e.x+vx,e.y+vy,e.x+vx+w,e.y+vy+h); ov.destroy()
            self._capture_box(box, snapshot=snapshot)
        c.bind("<Button-1>",click)

    def capture_window(self):
        self._freeze_screen(self._window_picker)

    def _window_picker(self, snapshot, on_select=None):
        user32 = ctypes.windll.user32
        vx, vy, vw, vh = snapshot.bounds
        own_pid = os.getpid()
        windows = [item for item in enum_windows() if item[1] != own_pid]
        ov = tk.Toplevel(self.root)
        ov.attributes("-topmost", True)
        ov.configure(bg="#10131b"); ov.overrideredirect(True)
        canvas = tk.Canvas(ov, bg="#10131b", highlightthickness=0, cursor="crosshair")
        canvas.pack(fill="both", expand=True)
        self._manage_popup(ov, self._restore_after_capture_cancel, canvas)
        self._place_virtual_overlay(ov)
        self._show_snapshot(canvas, snapshot)
        prompt = ("스크롤할 페이지 위에서 클릭하세요  ·  Esc 취소" if on_select else
                  "캡처할 창 위에 마우스를 올리고 클릭하세요  ·  Esc 취소")
        canvas.create_text(24, 24, anchor="nw", text=prompt,
                           fill="white", font=("맑은 고딕", 14, "bold"))
        border = canvas.create_rectangle(0, 0, 1, 1, outline=self.RED, width=3, state="hidden")
        current = {"box": None, "hwnd": None}

        def find_target(x, y):
            # EnumWindows is front-to-back: the first matching window is the
            # one actually visible at the pointer, not a covered window behind it.
            for hwnd, pid, _title, box in windows:
                if box[0] <= x < box[2] and box[1] <= y < box[3]:
                    return hwnd, box
            return None, None

        def update():
            if not ov.winfo_exists(): return
            p = wt.POINT(); user32.GetCursorPos(ctypes.byref(p))
            hwnd, box = find_target(p.x, p.y)
            current["hwnd"] = hwnd
            current["box"] = box
            if box:
                x1,y1,x2,y2=box
                canvas.coords(border,x1-vx,y1-vy,x2-vx,y2-vy); canvas.itemconfigure(border,state="normal")
            else: canvas.itemconfigure(border,state="hidden")
            ov.after(70, update)

        def select(_event=None):
            box=current["box"]
            if not box:return
            hwnd=current["hwnd"]
            p=wt.POINT(); user32.GetCursorPos(ctypes.byref(p))
            ov.destroy()
            if on_select:
                self.root.after(180, lambda: on_select(hwnd, box, (p.x,p.y)))
            else:
                self._capture_window_box(box, snapshot)
        canvas.bind("<Button-1>", select)
        update()

    def _capture_window_box(self, box, snapshot):
        try:
            self._finish_capture(snapshot.crop(box))
        except Exception as exc:
            self.root.deiconify(); self.root.lift()
            messagebox.showerror(APP, f"창 캡처에 실패했습니다.\n{exc}")

    def _capture_box(self, box, on_done=None, snapshot=None):
        try:
            image = snapshot.crop(box) if snapshot else win32_capture_box(box)
            if on_done:
                self.root.deiconify()
                on_done(image)
            else:
                self._finish_capture(image)
        except Exception as exc:
            self.root.deiconify(); self.root.lift()
            messagebox.showerror(APP, f"캡처에 실패했습니다.\n{exc}")

    def capture_scroll(self):
        self._freeze_screen(lambda snapshot: self._window_picker(snapshot, self._start_auto_scroll))

    def _start_auto_scroll(self, hwnd, window_box, point):
        user32 = ctypes.windll.user32
        client = wt.RECT()
        origin = wt.POINT(0, 0)
        try:
            user32.GetClientRect(hwnd, ctypes.byref(client))
            user32.ClientToScreen(hwnd, ctypes.byref(origin))
            box = (origin.x, origin.y, origin.x+client.right, origin.y+client.bottom)
        except Exception:
            box = window_box
        if box[2] <= box[0] or box[3] <= box[1]:
            box = window_box
        user32.SetForegroundWindow(hwnd)
        user32.SetCursorPos(point[0], point[1])
        self._auto_scroll = {"hwnd": hwnd, "box": box, "point": point,
                             "images": [], "steps": 0, "unchanged": 0,
                             "browser_height": browser_header_height(hwnd)}
        self.status.set("스크롤 캡처 중… 페이지 끝까지 자동으로 내립니다.")
        self.root.after(80, self._poll_auto_scroll_cancel)
        self.root.after(300, self._auto_scroll_first_frame)

    def _poll_auto_scroll_cancel(self):
        if getattr(self, "_auto_scroll", None) is None:
            return
        if ctypes.windll.user32.GetAsyncKeyState(0x1B)&0x8000:
            self._auto_scroll = None
            self.status.set("스크롤 캡처를 취소했습니다.")
            self._restore_after_capture_cancel()
            return
        self.root.after(80, self._poll_auto_scroll_cancel)

    def _auto_scroll_first_frame(self):
        if getattr(self,"_auto_scroll",None) is None: return
        try:
            state = self._auto_scroll
            state["images"].append(win32_capture_box(state["box"]))
            self.root.after(450, self._auto_scroll_nudge)
        except Exception as exc:
            self._auto_scroll_finish(error=exc)

    def _auto_scroll_nudge(self):
        if getattr(self,"_auto_scroll",None) is None: return
        state = self._auto_scroll
        if state["steps"] >= 60:
            self._auto_scroll_finish()
            return
        user32 = ctypes.windll.user32
        user32.SetCursorPos(state["point"][0], state["point"][1])
        # Four wheel notches per pass keep a generous image overlap for stitching.
        user32.mouse_event(0x0800, 0, 0, -120*4, 0)
        state["steps"] += 1
        self.root.after(800, self._auto_scroll_next_frame)

    def _auto_scroll_next_frame(self):
        if getattr(self,"_auto_scroll",None) is None: return
        state = self._auto_scroll
        try:
            frame = win32_capture_box(state["box"])
            previous = state["images"][-1]
            if self._frames_unchanged(previous, frame):
                state["unchanged"] += 1
            else:
                state["unchanged"] = 0
                state["images"].append(frame)
            # Two unchanged passes confirm the page has reached its scroll limit.
            if state["unchanged"] >= 2:
                self._auto_scroll_finish()
            else:
                self.root.after(350, self._auto_scroll_nudge)
        except Exception as exc:
            self._auto_scroll_finish(error=exc)

    @staticmethod
    def _frames_unchanged(first, second):
        from PIL import ImageChops, ImageStat
        a = first.convert("L").resize((48, 32))
        b = second.convert("L").resize((48, 32))
        return ImageStat.Stat(ImageChops.difference(a, b)).mean[0] < 1.2

    def _auto_scroll_finish(self, error=None):
        state = getattr(self, "_auto_scroll", None)
        if error:
            self._auto_scroll = None
            self.root.deiconify(); self.root.lift()
            messagebox.showerror(APP, f"스크롤 캡처에 실패했습니다.\n{error}")
            return
        if not state or not state["images"]:
            self._auto_scroll = None
            self.root.deiconify(); self.root.lift()
            return
        merged = self._stitch(state["images"], state["browser_height"])
        self._auto_scroll = None
        self.status.set(f"스크롤 캡처 완료 · {len(state['images'])}개 화면 연결")
        self._finish_capture(merged)

    @staticmethod
    def _browser_crop_top(images, estimate):
        if not estimate or not images: return 0
        height = images[0].height
        estimate = min(estimate, height // 3)
        if len(images) < 2: return estimate
        # Find where the stationary browser toolbar gives way to scrolling content.
        width = 64
        frames = [im.convert("L").resize((width, height)).tobytes() for im in images[:3]]
        differences = []
        for y in range(height):
            start = y * width
            differences.append(max(sum(abs(a-b) for a,b in zip(first[start:start+width], second[start:start+width])) / width
                                   for first,second in zip(frames, frames[1:])))
        low, high = max(24, int(estimate * .65)), min(height // 3, int(estimate * 1.55))
        for y in range(low, max(low, high - 8)):
            if sum(differences[y:y+8]) / 8 > 8:
                return max(0, y - 2)
        return estimate

    def _stitch(self, images, browser_height=0):
        from PIL import ImageChops, ImageStat
        top = self._browser_crop_top(images, browser_height)
        if top:
            images = [im.crop((0, top, im.width, im.height)) for im in images]
        if len(images)==1:return images[0]
        width=max(im.width for im in images); pieces=[images[0]]
        for prev,cur in zip(images,images[1:]):
            max_search=min(prev.height,cur.height)
            probe_h=min(320,max_search); probe_w=min(80,min(prev.width,cur.width))
            a=prev.convert("L").resize((probe_w,probe_h))
            b=cur.convert("L").resize((probe_w,probe_h))
            best=0; score=float("inf"); raw_score=float("inf")
            for overlap in range(max(8,int(probe_h*.12)), max(9,probe_h-1)):
                ah=a.crop((0,probe_h-overlap,probe_w,probe_h))
                bh=b.crop((0,0,probe_w,overlap))
                diff=ImageStat.Stat(ImageChops.difference(ah,bh)).mean[0]
                rank=diff + 2 * probe_h / overlap
                if rank<score: score=rank; raw_score=diff; best=overlap
            best=round(best*max_search/probe_h) if raw_score <= 38 else 0
            pieces.append(cur.crop((0,best,cur.width,cur.height)))
        canvas=Image.new("RGB",(width,sum(p.height for p in pieces)),"white"); y=0
        for piece in pieces:canvas.paste(piece,(0,y));y+=piece.height
        return canvas

    def _finish_capture(self, image, on_done=None):
        if on_done:
            on_done(image); return
        if image is None:return
        saved=None
        if self.settings.get("auto_save",True):
            folder=Path(self.settings.get("folder",DEFAULTS["folder"])); folder.mkdir(parents=True,exist_ok=True)
            saved=folder / ("Snapline_"+datetime.now().strftime("%Y%m%d_%H%M%S")+".png")
            image.save(saved)
            self.history.insert(0,{"path":str(saved),"time":datetime.now().strftime("%Y-%m-%d %H:%M:%S"),"size":f"{image.width} × {image.height}"})
            self.history=self.history[:100]; HISTORY.write_text(json.dumps(self.history,ensure_ascii=False,indent=2),encoding="utf-8")
        if self.settings.get("auto_copy"): self._copy_image(image)
        self.root.deiconify(); self.root.lift()
        if saved: self.status.set(f"저장 완료  ·  {saved.name}  ·  {image.width} × {image.height}")
        else: self.status.set(f"캡처 완료  ·  {image.width} × {image.height}")
        self._preview(image, saved)

    def _copy_image(self,image):
        try:
            import win32clipboard
            import io
            output=io.BytesIO(); image.convert("RGB").save(output,"BMP"); data=output.getvalue()[14:]
            win32clipboard.OpenClipboard(); win32clipboard.EmptyClipboard(); win32clipboard.SetClipboardData(win32clipboard.CF_DIB,data); win32clipboard.CloseClipboard()
        except Exception as e:
            self.status.set("클립보드 복사 실패 · pywin32 설치 여부를 확인하세요")

    def _preview(self,image,saved):
        if ImageTk is None:return
        win=tk.Toplevel(self.root); win.title("캡처 미리보기"); win.configure(bg=self.BG); win.geometry("640x460")
        self._manage_popup(win, focus=win)
        thumb=image.copy(); thumb.thumbnail((600,350)); photo=ImageTk.PhotoImage(thumb)
        tk.Label(win,image=photo,bg=self.BG).pack(padx=18,pady=18); win.image=photo
        tk.Label(win,text=f"{image.width} × {image.height}"+(f"   ·   {saved}" if saved else ""),bg=self.BG,fg=self.MUTED,wraplength=600).pack(padx=12,pady=4)
        row=tk.Frame(win,bg=self.BG);row.pack(pady=10)
        self._button(row,"다른 이름으로 저장",lambda:self._save_as(image)).pack(side="left",padx=5)
        self._button(row,"클립보드 복사",lambda:self._copy_image(image)).pack(side="left",padx=5)

    def _save_as(self,image):
        path=filedialog.asksaveasfilename(defaultextension=".png",filetypes=[("PNG 이미지","*.png"),("JPEG 이미지","*.jpg")])
        if path:image.save(path)

    def show_updates(self):
        existing = getattr(self, "_update_dialog", None)
        if existing and existing.winfo_exists():
            existing.lift(); existing.focus_force()
            return
        dlg = tk.Toplevel(self.root)
        self._update_dialog = dlg
        dlg.title("Snapline 업데이트"); dlg.geometry("450x245"); dlg.configure(bg=self.PANEL)
        dlg.transient(self.root)
        events, cancel = queue.Queue(), threading.Event()
        def closed():
            cancel.set()
            self._update_dialog = None
        self._manage_popup(dlg, on_close=closed, focus=dlg)
        tk.Label(dlg, text="업데이트", bg=self.PANEL, fg=self.TEXT,
                 font=("맑은 고딕", 16, "bold")).pack(anchor="w", padx=22, pady=(18, 4))
        tk.Label(dlg, text=f"현재 버전 {app_version()}", bg=self.PANEL, fg=self.MUTED).pack(anchor="w", padx=22)
        status = tk.StringVar(value="GitHub에서 최신 버전을 확인하고 있습니다.")
        tk.Label(dlg, textvariable=status, bg=self.PANEL, fg=self.TEXT, wraplength=400,
                 justify="left").pack(anchor="w", padx=22, pady=(14, 6))
        progress = ttk.Progressbar(dlg, maximum=100, mode="determinate")
        progress.pack(fill="x", padx=22, pady=4)
        button = self._button(dlg, "확인 중…", lambda: None)
        button.pack(anchor="e", padx=22, pady=12)

        def work(kind, function):
            def run():
                try:
                    result = function()
                    if not cancel.is_set(): events.put((kind, result))
                except Exception as exc:
                    if not cancel.is_set(): events.put(("error", str(exc)))
            threading.Thread(target=run, daemon=True).start()

        def check():
            status.set("GitHub에서 최신 버전을 확인하고 있습니다.")
            button.configure(text="확인 중…", state="disabled")
            progress["value"] = 0
            work("release", latest_release)

        def download(version, asset):
            status.set("설치 파일을 내려받고 있습니다.")
            button.configure(text="다운로드 중…", state="disabled")
            work("downloaded", lambda: download_release(version, asset, cancel,
                 lambda percent: events.put(("progress", percent))))

        def install(path):
            try:
                subprocess.Popen([str(path)], cwd=str(path.parent))
            except OSError as exc:
                status.set(f"설치 파일을 열지 못했습니다. {exc}")
                return
            closed(); dlg.destroy()
            self._exit_app()

        def poll():
            if not dlg.winfo_exists(): return
            try:
                while True:
                    kind, value = events.get_nowait()
                    if kind == "release":
                        version, asset = value
                        if version_parts(version) <= version_parts(app_version()):
                            status.set("현재 버전이 최신입니다.")
                            button.configure(text="다시 확인", state="normal", command=check)
                        elif not asset:
                            status.set(f"새 버전 {version}의 설치 파일이 아직 없습니다.")
                            button.configure(text="다시 확인", state="normal", command=check)
                        else:
                            status.set(f"새 버전 {version}이 있습니다.")
                            button.configure(text="설치 파일 받기", state="normal",
                                             command=lambda v=version, a=asset: download(v, a))
                    elif kind == "progress":
                        progress["value"] = value
                    elif kind == "downloaded" and value:
                        progress["value"] = 100
                        status.set("설치 파일을 받았습니다. 설치를 시작하면 Snapline이 종료됩니다.")
                        button.configure(text="설치 시작", state="normal", command=lambda p=value: install(p))
                    elif kind == "error":
                        status.set(f"업데이트를 진행하지 못했습니다. {value}")
                        button.configure(text="다시 확인", state="normal", command=check)
            except queue.Empty:
                pass
            self.root.after(100, poll)

        check(); poll()

    def show_history(self):
        dlg=tk.Toplevel(self.root);dlg.title("캡처 목록");dlg.geometry("620x420");dlg.configure(bg=self.PANEL)
        self._manage_popup(dlg, focus=dlg)
        tk.Label(dlg,text="최근 캡처",bg=self.PANEL,fg=self.TEXT,font=("맑은 고딕",15,"bold")).pack(anchor="w",padx=18,pady=16)
        lb=tk.Listbox(dlg,bg=self.CARD,fg=self.TEXT,selectbackground=self.ACCENT,relief="flat");lb.pack(fill="both",expand=True,padx=18,pady=(0,14))
        for item in self.history:lb.insert("end",f"{item.get('time','')}   {item.get('size','')}   {Path(item.get('path','')).name}")
        def open_item(_=None):
            if lb.curselection():
                item=self.history[lb.curselection()[0]];path=item.get("path","")
                if os.path.exists(path):os.startfile(path)
        lb.bind("<Double-Button-1>",open_item)

    def show_settings(self):
        dlg=tk.Toplevel(self.root);dlg.title("설정");dlg.geometry("500x420");dlg.configure(bg=self.PANEL);dlg.transient(self.root)
        self._manage_popup(dlg, focus=dlg)
        tk.Label(dlg,text="설정",bg=self.PANEL,fg=self.TEXT,font=("맑은 고딕",16,"bold")).pack(anchor="w",padx=22,pady=(20,12))
        tk.Label(dlg,text="저장 폴더",bg=self.PANEL,fg=self.MUTED).pack(anchor="w",padx=22)
        folder=tk.StringVar(value=self.settings.get("folder",DEFAULTS["folder"]))
        row=tk.Frame(dlg,bg=self.PANEL);row.pack(fill="x",padx=22,pady=6)
        tk.Entry(row,textvariable=folder,bg=self.CARD,fg=self.TEXT,insertbackground=self.TEXT,relief="flat").pack(side="left",fill="x",expand=True,ipady=8)
        self._button(row,"찾기",lambda:folder.set(filedialog.askdirectory() or folder.get()),secondary=True).pack(side="left",padx=(8,0))
        hk=tk.StringVar(value=self.settings.get("hotkey_label","Ctrl + Shift + S"))
        tk.Label(dlg,text="캡처 단축키",bg=self.PANEL,fg=self.MUTED).pack(anchor="w",padx=22,pady=(12,0))
        hkrow=tk.Frame(dlg,bg=self.PANEL);hkrow.pack(fill="x",padx=22,pady=6)
        tk.Entry(hkrow,textvariable=hk,bg=self.CARD,fg=self.TEXT,readonlybackground=self.CARD,
                 relief="flat",state="readonly").pack(side="left",fill="x",expand=True,ipady=8)
        capture_state={"active":False}
        key_hint=tk.StringVar(value="버튼을 누른 뒤 원하는 키 조합을 입력하세요")
        capture_btn=self._button(hkrow,"키 입력",lambda:begin_key_capture(),secondary=True)
        capture_btn.pack(side="left",padx=(8,0))
        tk.Label(dlg,textvariable=key_hint,bg=self.PANEL,fg=self.MUTED).pack(anchor="w",padx=22)
        def begin_key_capture():
            capture_state["active"]=True
            key_hint.set("대기 중 · Ctrl, Shift, Alt와 원하는 키를 함께 누르세요")
            capture_btn.configure(text="입력 대기…")
            dlg.focus_force()
        def capture_key(event):
            if not capture_state["active"]: return
            if event.keysym in ("Control_L","Control_R","Shift_L","Shift_R","Alt_L","Alt_R"):
                return "break"
            user32=ctypes.windll.user32
            mods=[]
            for vk,name in ((0x11,"Ctrl"),(0x10,"Shift"),(0x12,"Alt")):
                if user32.GetAsyncKeyState(vk)&0x8000: mods.append(name)
            key=event.keysym
            if re.fullmatch(r"[A-Za-z0-9]",key): key=key.upper()
            elif re.fullmatch(r"F(?:[1-9]|1[0-2])",key,re.I): key=key.upper()
            else:
                key_hint.set("문자, 숫자 또는 F1–F12 키를 선택해 주세요")
                return "break"
            if not mods:
                key_hint.set("Ctrl, Shift 또는 Alt를 함께 눌러 주세요")
                return "break"
            hk.set(" + ".join(mods+[key]))
            capture_state["active"]=False; capture_btn.configure(text="키 입력")
            key_hint.set("단축키를 설정했습니다")
            return "break"
        dlg.bind("<KeyPress>",capture_key,add="+")
        startup=tk.BooleanVar(value=self.settings.get("startup",False))
        ttk.Checkbutton(dlg,text="Windows 시작 시 자동 실행",variable=startup).pack(anchor="w",padx=22,pady=12)
        def save():
            self.settings.update(folder=folder.get(),startup=startup.get(),hotkey_label=hk.get())
            # Tk key sequence is configurable in Settings; common modifier aliases normalized.
            self.settings["hotkey"] = tk_hotkey(hk.get())
            self._startup(startup.get());self._save_settings()
            try:
                user32=ctypes.windll.user32
                user32.UnregisterHotKey(None,0xCAFE)
                if self.hotkey_thread.ident:
                    user32.PostThreadMessageW(self.hotkey_thread.ident,0x0012,0,0)
                self.root.after(150,self._start_hotkey_listener)
            except Exception:pass
            dlg.destroy()
        self._button(dlg,"저장",save).pack(anchor="e",padx=22,pady=16)

    def _startup(self,enabled):
        try:
            import winreg
            key=winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Run",0,winreg.KEY_SET_VALUE)
            if enabled:
                if getattr(sys, "frozen", False):
                    command = f'"{sys.executable}"'
                else:
                    pythonw = Path(sys.executable).with_name("pythonw.exe")
                    if not pythonw.is_file():
                        raise FileNotFoundError("pythonw.exe를 찾을 수 없습니다.")
                    command = f'"{pythonw}" "{Path(__file__).resolve()}"'
                winreg.SetValueEx(key,APP,0,winreg.REG_SZ,command)
            else:
                try:winreg.DeleteValue(key,APP)
                except FileNotFoundError:pass
            winreg.CloseKey(key)
        except Exception as e:messagebox.showerror(APP,f"시작 프로그램 설정에 실패했습니다.\n{e}")


if __name__ == "__main__":
    try:
        if not ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        try: ctypes.windll.user32.SetProcessDPIAware()
        except Exception: pass
    app_root=tk.Tk()
    if Image is None:
        messagebox.showerror("Snapline", "Pillow가 설치되어 있지 않습니다.\nrequirements.txt를 설치한 뒤 다시 실행하세요.")
        app_root.destroy();sys.exit(1)
    Snapline(app_root)
    app_root.mainloop()

