# -*- coding: utf-8 -*-
"""
TUI-CLOCK  --  Retro Terminal-style Windows 11 desktop widget overlay
=====================================================================

A borderless, always-on-top desktop widget styled to match taymio.app's retro
Terminal-UI look (analysed frame-by-frame from the reference video), implemented
as a native, hardware-accelerated PyQt6 overlay.

Seven tabs, chosen from the dark vertical sidebar dock on the right:

    1. TIME       -- blocky HH:MM clock (blinking red dot-colon, navy seconds)
                     + live CPU/RAM stats + date/day/week footer
    2. RADIO      -- internet radio + local-folder player, live equalizer,
                     transport controls, volume, and a FIND TRACK source modal
    3. STOPWATCH  -- HH:MM:SS.cc precision stopwatch
    4. CALCULATOR -- a fully working four-function calculator
    5. CALENDAR   -- month grid, today boxed in gold, weekends in red, < > nav
    6. TIMER      -- HH:MM:SS countdown with a toggleable per-second tick sound
    7. SHUTDOWN   -- HH:MM:SS countdown that shuts Windows down (cancelable)

Overlay behaviour:
    * Frameless + always-on-top + off-taskbar + translucent soft shadow
    * Drag anywhere on the body to move it
    * Ctrl+Shift+O (global hotkey) or the right-click menu toggles
      INTERACTIVE <-> CLICK-THROUGH mode (flawless game overlay)
    * Right-click for the menu (click-through / reset position / quit); Esc quits

Dependencies:  pip install PyQt6 psutil   (QtMultimedia ships in the PyQt6 wheel)

Everything degrades gracefully: missing tick.mp3 / psutil / audio backend / no
internet just prints a warning and keeps running.
"""

import sys
import os
import math
import random
import calendar
import datetime
import subprocess
import webbrowser
import json

# --------------------------------------------------------------------------- #
#  Qt imports                                                                  #
# --------------------------------------------------------------------------- #
from PyQt6.QtCore import (
    Qt, QTimer, QUrl, QRect, QRectF, QPoint, QPointF, QElapsedTimer,
    QPropertyAnimation, QParallelAnimationGroup, QEasingCurve,
    pyqtProperty, pyqtSignal,
)
from PyQt6.QtGui import (
    QPainter, QColor, QFont, QFontInfo, QFontMetrics, QPen, QBrush,
    QPainterPath, QPolygonF, QGuiApplication, QImage, QPixmap, QAction, QCursor,
    QIcon,
)
from PyQt6.QtWidgets import (
    QApplication, QWidget, QStackedWidget, QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect, QMenu, QFileDialog, QScrollArea, QGridLayout,
    QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QSlider, QCheckBox,
    QPushButton, QButtonGroup, QFrame, QSizePolicy,
)

# --------------------------------------------------------------------------- #
#  Optional dependencies -- imported defensively so the app never hard-crashes #
# --------------------------------------------------------------------------- #
try:
    import psutil
    _HAS_PSUTIL = True
except Exception:                                           # pragma: no cover
    psutil = None
    _HAS_PSUTIL = False
    print("[TUI-CLOCK] warning: psutil not installed -- CPU/RAM stats disabled. "
          "Install with:  pip install psutil")

_IS_WINDOWS = sys.platform.startswith("win")
_IS_MAC = sys.platform == "darwin"
if _IS_WINDOWS:
    import ctypes
    from ctypes import wintypes
    _user32 = ctypes.windll.user32
else:                                                       # pragma: no cover
    _user32 = None


# --------------------------------------------------------------------------- #
#  macOS native window tweaks                                                  #
#  Qt's frameless-translucent-Tool window misbehaves on macOS in three ways    #
#  this app cares about: (a) the translucent margin shows the NSWindow's       #
#  default light background -> a white border; (b) a Tool window (NSPanel)     #
#  hides itself when the app is deactivated -> the widget vanishes/steals      #
#  focus back when you click another app; (c) the window is clamped to the     #
#  screen, so the auto-hide slide can't move it off-screen. We reach through    #
#  to the underlying NSWindow via the Objective-C runtime (no extra deps) and  #
#  set: clear background + no native shadow, a status-level all-Spaces window   #
#  that does NOT hide on deactivate. Everything is best-effort/no-op on         #
#  failure, so the app still runs if any of this is unavailable.               #
# --------------------------------------------------------------------------- #
if _IS_MAC:
    import ctypes
    import ctypes.util

    class _ObjC:
        """Tiny arm64-safe Objective-C message bridge."""
        def __init__(self):
            self.ok = False
            try:
                objc = ctypes.CDLL(ctypes.util.find_library("objc"))
                self._send = objc.objc_msgSend
                self._get_class = objc.objc_getClass
                self._get_class.restype = ctypes.c_void_p
                self._get_class.argtypes = [ctypes.c_char_p]
                self._sel = objc.sel_registerName
                self._sel.restype = ctypes.c_void_p
                self._sel.argtypes = [ctypes.c_char_p]
                self.ok = True
            except Exception:
                self.ok = False

        def cls(self, name):
            return self._get_class(name.encode())

        def msg(self, receiver, selector, restype=ctypes.c_void_p,
                argtypes=(), args=()):
            # objc_msgSend is variadic; on arm64 the arg types MUST be declared
            # per call or arguments land in the wrong registers.
            self._send.restype = restype
            self._send.argtypes = [ctypes.c_void_p, ctypes.c_void_p, *argtypes]
            return self._send(receiver, self._sel(selector.encode()), *args)

    _objc = _ObjC()

    # NSWindowCollectionBehavior bits: on all Spaces, stationary, not cycled,
    # and allowed above full-screen apps.
    _CB = (1 << 0) | (1 << 4) | (1 << 6) | (1 << 8)
    _NS_STATUS_WINDOW_LEVEL = 25        # above normal windows; exempt from clamp

    def mac_configure_overlay(widget, level=_NS_STATUS_WINDOW_LEVEL):
        o = _objc
        if not o.ok:
            return
        # Only meaningful under the native Cocoa platform -- winId() is a real
        # NSView there. Skip on offscreen/minimal so we never message a bogus ptr.
        app = QApplication.instance()
        if app is None or app.platformName() != "cocoa":
            return
        try:
            view = ctypes.c_void_p(int(widget.winId()))
            win = o.msg(view, "window", restype=ctypes.c_void_p)
            if not win:
                return
            win = ctypes.c_void_p(win)
            B, VP, L, U = ctypes.c_bool, ctypes.c_void_p, ctypes.c_long, ctypes.c_ulong
            # transparent backing -> removes the white margin/border
            o.msg(win, "setOpaque:", restype=None, argtypes=(B,), args=(False,))
            clear = o.msg(o.cls("NSColor"), "clearColor")
            o.msg(win, "setBackgroundColor:", restype=None, argtypes=(VP,), args=(clear,))
            # we paint our own drop shadow; drop the native one
            o.msg(win, "setHasShadow:", restype=None, argtypes=(B,), args=(False,))
            # stay put when the app is deactivated (the click-away fix)
            o.msg(win, "setHidesOnDeactivate:", restype=None, argtypes=(B,), args=(False,))
            # always-on-top, on every Space, and off-screen-slide capable
            o.msg(win, "setLevel:", restype=None, argtypes=(L,), args=(int(level),))
            o.msg(win, "setCollectionBehavior:", restype=None, argtypes=(U,), args=(_CB,))
        except Exception:
            pass

    def mac_activate_app():
        """Bring the (Dock-less) app forward so a modal dialog is usable."""
        o = _objc
        if not o.ok:
            return
        try:
            app = o.msg(o.cls("NSApplication"), "sharedApplication")
            o.msg(ctypes.c_void_p(app), "activateIgnoringOtherApps:",
                  restype=None, argtypes=(ctypes.c_bool,), args=(True,))
        except Exception:
            pass
else:
    def mac_configure_overlay(widget, level=None):   # pragma: no cover
        pass

    def mac_activate_app():                          # pragma: no cover
        pass

# Where bundled assets (fonts, tick.mp3, siren.mp3) live. When frozen by
# PyInstaller they are extracted to sys._MEIPASS; otherwise next to this file.
if getattr(sys, "frozen", False):
    APP_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(sys.executable)))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

if _IS_WINDOWS:
    try:
        import winreg
    except Exception:                                       # pragma: no cover
        winreg = None
else:                                                       # pragma: no cover
    winreg = None


# =========================================================================== #
#  Settings / config  --  the control-panel state, persisted as JSON          #
# =========================================================================== #
APP_NAME = "TUI-CLOCK"
APP_VERSION = "1.0.0"

# time-zone choices offered in the settings panel: (label, offset-minutes|None)
TIMEZONES = [
    ("System (local)",             None),
    ("(UTC-08:00) Pacific",        -480),
    ("(UTC-05:00) Eastern",        -300),
    ("(UTC+00:00) UTC",               0),
    ("(UTC+01:00) Central Europe",   60),
    ("(UTC+03:00) Moscow",          180),
    ("(UTC+05:00) Pakistan",        300),
    ("(UTC+05:30) India",           330),
    ("(UTC+08:00) China",           480),
    ("(UTC+09:00) Japan",           540),
]

POSITIONS = ["Top-Right", "Top-Left", "Bottom-Right", "Bottom-Left"]

# tab order (matches the sidebar / panel stack) -- for the "Start on tab" setting
TAB_NAMES = ["Clock", "Radio", "Stopwatch", "Calculator", "Calendar",
             "Timer", "Shutdown", "Themes"]

DEFAULT_CONFIG = {
    "language":          "English",
    "timezone":          "System (local)",
    "theme":             0,         # index into THEMES
    "clock_style":       "digital24",  # digital24 | digital12 | analog
    "opacity":           100,       # widget opacity, percent
    "scale":             100,       # widget size, percent
    "show_seconds":      True,
    "show_cpu":          True,
    "show_ram":          True,
    "show_gpu":          False,
    "show_bat":          False,
    "timer_preset_min":  5,
    "tick_default":      False,
    "radio_volume":      55,        # percent
    "music_folder":      "",        # default local songs folder (auto-loaded)
    "position":          "Top-Right",
    "lock_position":     False,
    "auto_hide":         False,
    "click_through":     False,
    "auto_switch":       True,      # jump to a running timer/stopwatch/shutdown
    "auto_switch_delay": 5,         # seconds of idle before jumping
    "start_tab":         0,         # which tab the widget opens to
    "run_at_startup":    False,
    # rebindable global hotkeys (Ctrl/Shift/Alt/Win + a key)
    "hk_settings":       "Ctrl+Shift+P",
    "hk_clickthrough":   "Ctrl+Shift+O",
    "hk_autohide":       "Ctrl+Shift+I",
    "hk_quit":           "Ctrl+Shift+U",
}


# --- parse / format hotkey strings for RegisterHotKey ------------------------ #
_HK_MODS = {"CTRL": 0x0002, "CONTROL": 0x0002, "ALT": 0x0001,
            "SHIFT": 0x0004, "WIN": 0x0008, "META": 0x0008}
# names for the non-letter/digit virtual-keys we allow in a hotkey
_HK_VK_NAMES = {
    "SPACE": 0x20, "TAB": 0x09, "ENTER": 0x0D, "RETURN": 0x0D, "ESC": 0x1B,
    "HOME": 0x24, "END": 0x23, "INSERT": 0x2D, "DELETE": 0x2E, "DEL": 0x2E,
    "PGUP": 0x21, "PGDN": 0x22, "UP": 0x26, "DOWN": 0x28, "LEFT": 0x25,
    "RIGHT": 0x27, "`": 0xC0, "-": 0xBD, "=": 0xBB, "[": 0xDB, "]": 0xDD,
    ";": 0xBA, "'": 0xDE, ",": 0xBC, ".": 0xBE, "/": 0xBF, "\\": 0xDC,
}
_HK_VK_NAMES.update({f"F{i}": 0x70 + (i - 1) for i in range(1, 13)})


def parse_hotkey(text):
    """'Ctrl+Shift+P' -> (mods_bitmask, vk) or None if it has no main key."""
    if not text:
        return None
    parts = [p.strip().upper() for p in text.split("+") if p.strip()]
    mods, vk = 0, None
    for p in parts:
        if p in _HK_MODS:
            mods |= _HK_MODS[p]
        elif len(p) == 1 and (p.isalnum()):
            vk = ord(p)
        elif p in _HK_VK_NAMES:
            vk = _HK_VK_NAMES[p]
    return (mods, vk) if vk else None


def config_dir():
    base = (os.environ.get("APPDATA") if _IS_WINDOWS else None) or \
        os.path.join(os.path.expanduser("~"), ".config")
    d = os.path.join(base, APP_NAME)
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:                                       # pragma: no cover
        pass
    return d


def config_path():
    return os.path.join(config_dir(), "config.json")


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    try:
        with open(config_path(), "r", encoding="utf-8") as fh:
            saved = json.load(fh)
        if isinstance(saved, dict):
            cfg.update({k: saved[k] for k in DEFAULT_CONFIG if k in saved})
    except FileNotFoundError:
        cfg["_first_run"] = True
    except Exception as exc:                                # pragma: no cover
        print(f"[TUI-CLOCK] warning: could not read config ({exc})")
    return cfg


def save_config(cfg):
    data = {k: cfg[k] for k in DEFAULT_CONFIG if k in cfg}
    try:
        with open(config_path(), "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
    except Exception as exc:                                # pragma: no cover
        print(f"[TUI-CLOCK] warning: could not save config ({exc})")


# --- an app-wide clock that can be shifted to another time zone -------------- #
_TZ_OFFSET_MIN = None            # None -> use the machine's local time


def set_tz_offset(minutes):
    global _TZ_OFFSET_MIN
    _TZ_OFFSET_MIN = minutes


def app_now():
    """Current time, honouring the settings-panel time-zone choice."""
    if _TZ_OFFSET_MIN is None:
        return datetime.datetime.now()
    utc = datetime.datetime.now(datetime.timezone.utc)
    return (utc + datetime.timedelta(minutes=_TZ_OFFSET_MIN)).replace(tzinfo=None)


def app_today():
    return app_now().date()


def tz_offset_for(label):
    for name, off in TIMEZONES:
        if name == label:
            return off
    return None


# --- "run when Windows starts" via the HKCU Run key -------------------------- #
def _startup_command():
    """The command Windows should run at logon. Uses pythonw.exe (no console)
    when running from source; the frozen .exe path otherwise."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    exe = pyw if os.path.exists(pyw) else sys.executable
    script = os.path.abspath(__file__)
    return f'"{exe}" "{script}"'


def set_run_at_startup(enable):
    if not (_IS_WINDOWS and winreg):
        return
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0,
                            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
            if enable:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _startup_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
    except Exception as exc:                                # pragma: no cover
        print(f"[TUI-CLOCK] warning: could not update startup entry ({exc})")


def is_run_at_startup():
    if not (_IS_WINDOWS and winreg):
        return False
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0,
                            winreg.KEY_QUERY_VALUE) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except Exception:
        return False


# =========================================================================== #
#  THEMES  --  all 11 taymio themes (colours + fonts) extracted from the app   #
# =========================================================================== #
#   Each theme carries its six core colours + Time/Meta font family; the rest
#   of the app's palette (below) is derived from these in apply_theme().
THEMES = [
    dict(id="bauhaus", name="Bauhaus", bg="#F4EBD0", frame="#1A1A1A",
         primary="#1A1A1A", secondary="#1D3557", accent="#FFB400", alert="#E63946",
         time_font="Archivo Black", meta_font="Archivo"),
    dict(id="stratum", name="Stratum", bg="#14110D", frame="#2A241D",
         primary="#F2EDE2", secondary="#8A7F70", accent="#E89B4A", alert="#E0705A",
         time_font="JetBrains Mono", meta_font="JetBrains Mono"),
    dict(id="pixel", name="Pixel", bg="#0A1410", frame="#1E3A2A",
         primary="#6EFF8C", secondary="#57E0A0", accent="#FFCC55", alert="#FFCC55",
         time_font="VT323", meta_font="VT323"),
    dict(id="paper", name="Paper", bg="#F4EEE5", frame="#D9CCBA",
         primary="#1E1A2E", secondary="#6B6477", accent="#C75B49", alert="#C75B49",
         time_font="Instrument Serif", meta_font="IBM Plex Sans"),
    dict(id="terminal", name="Terminal Mint", bg="#061410", frame="#00E676",
         primary="#A8FFCE", secondary="#5FB888", accent="#00E676", alert="#FF6B81",
         time_font="Consolas", meta_font="Consolas"),
    dict(id="mono", name="Mono Slate", bg="#1A1A1C", frame="#3A3A40",
         primary="#FAFAFC", secondary="#9A9A9E", accent="#F2F2F4", alert="#DE8893",
         time_font="Bahnschrift", meta_font="Bahnschrift"),
    dict(id="frost", name="Frost Glass", bg="#E4F0F8", frame="#B9C9D6",
         primary="#0B1E2C", secondary="#3E5B72", accent="#0EA5E9", alert="#E07A6E",
         time_font="Segoe UI Variable Display", meta_font="Segoe UI"),
    dict(id="neon", name="Neon Glow", bg="#0C0620", frame="#A855F7",
         primary="#E0F8FF", secondary="#B984F9", accent="#00F0FF", alert="#FF2DA8",
         time_font="Bahnschrift", meta_font="Segoe UI Semibold"),
    dict(id="amber", name="Amber Board", bg="#0E0B06", frame="#FFB000",
         primary="#FFD78A", secondary="#B89060", accent="#FFB000", alert="#E0705A",
         time_font="JetBrains Mono", meta_font="JetBrains Mono"),
    dict(id="sunrise", name="Sunrise Paper", bg="#FFEEDF", frame="#E08A50",
         primary="#3D1A0E", secondary="#8E4E2C", accent="#E04A12", alert="#D9685A",
         time_font="Archivo Black", meta_font="JetBrains Mono"),
    dict(id="ivory", name="Ivory Dial", bg="#FBF1DC", frame="#C99A66",
         primary="#2E1A0D", secondary="#7A5238", accent="#8B4513", alert="#C0603F",
         time_font="Georgia", meta_font="Segoe UI"),
    # --- extra developer-favourite palettes ------------------------------------
    dict(id="nord", name="Nord", bg="#2E3440", frame="#3B4252",
         primary="#ECEFF4", secondary="#81A1C1", accent="#88C0D0", alert="#BF616A",
         time_font="JetBrains Mono", meta_font="JetBrains Mono"),
    dict(id="dracula", name="Dracula", bg="#282A36", frame="#44475A",
         primary="#F8F8F2", secondary="#BD93F9", accent="#FFB86C", alert="#FF5555",
         time_font="JetBrains Mono", meta_font="JetBrains Mono"),
    dict(id="gruvbox", name="Gruvbox", bg="#282828", frame="#3C3836",
         primary="#EBDBB2", secondary="#83A598", accent="#FABD2F", alert="#FB4934",
         time_font="JetBrains Mono", meta_font="JetBrains Mono"),
    dict(id="catppuccin", name="Catppuccin", bg="#1E1E2E", frame="#313244",
         primary="#CDD6F4", secondary="#89B4FA", accent="#F9E2AF", alert="#F38BA8",
         time_font="JetBrains Mono", meta_font="JetBrains Mono"),
    dict(id="rosepine", name="Rosé Pine", bg="#191724", frame="#26233A",
         primary="#E0DEF4", secondary="#9CCFD8", accent="#F6C177", alert="#EB6F92",
         time_font="Instrument Serif", meta_font="IBM Plex Sans"),
    dict(id="tokyonight", name="Tokyo Night", bg="#1A1B26", frame="#24283B",
         primary="#C0CAF5", secondary="#7AA2F7", accent="#E0AF68", alert="#F7768E",
         time_font="JetBrains Mono", meta_font="JetBrains Mono"),
]

# --- the live palette (reassigned by apply_theme; read as globals everywhere) #
BG = DARK = INK = INK_SOFT = GREY = NAVY = NAVY_HI = NAVY_DK = None
RED = GOLD = CREAM_TXT = ICON_DIM = TRACK = None
_theme_idx = 0


def lerp_color(a: QColor, b: QColor, t: float) -> QColor:
    """Linearly interpolate between two colours (t clamped to 0..1)."""
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red()   + (b.red()   - a.red())   * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue()  + (b.blue()  - a.blue())  * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    return lerp_color(a, b, t)


class Palette:
    """A fully-derived colour+font set for one theme (used by both the live
    globals and the theme previews)."""
    __slots__ = ("bg", "ink", "navy", "gold", "red", "dark", "ink_soft", "grey",
                 "navy_hi", "navy_dk", "icon_dim", "track", "cream_txt",
                 "time_family", "time_weight", "meta_family", "meta_weight")


def derive_palette(t: dict) -> Palette:
    bg = QColor(t["bg"]); primary = QColor(t["primary"])
    secondary = QColor(t["secondary"]); accent = QColor(t["accent"])
    alert = QColor(t["alert"])
    black = QColor("#000000"); white = QColor("#FFFFFF")
    h, s, _v, _a = bg.getHsv(); h = max(0, h)
    P = Palette()
    P.bg, P.ink, P.navy, P.gold, P.red = bg, primary, secondary, accent, alert
    P.dark = QColor.fromHsv(h, min(s, 150), 24)        # dark hue-tinted chrome
    P.ink_soft = _mix(primary, bg, 0.32)
    P.grey = _mix(primary, bg, 0.55)
    P.navy_hi = _mix(secondary, white, 0.18)
    P.navy_dk = _mix(secondary, black, 0.35)
    P.icon_dim = QColor.fromHsv(h, min(s, 55), 176)
    P.track = _mix(bg, primary, 0.10)
    P.cream_txt = bg if bg.lightness() > 150 else QColor.fromHsv(h, min(s, 45), 240)
    P.time_family, P.time_weight = _font_for(t["time_font"], display=True)
    P.meta_family, P.meta_weight = _font_for(t["meta_font"], display=False)
    return P


def apply_theme(idx: int):
    """Reassign the global palette (and fonts) from THEMES[idx]. All paint code
    reads these globals at draw time, so a full repaint reflects the change."""
    global BG, DARK, INK, INK_SOFT, GREY, NAVY, NAVY_HI, NAVY_DK
    global RED, GOLD, CREAM_TXT, ICON_DIM, TRACK, _theme_idx
    global _TIME_FAMILY, _TIME_WEIGHT, _META_FAMILY, _META_WEIGHT
    idx = max(0, min(len(THEMES) - 1, idx))
    _theme_idx = idx
    P = derive_palette(THEMES[idx])
    BG, INK, NAVY, GOLD, RED, DARK = P.bg, P.ink, P.navy, P.gold, P.red, P.dark
    INK_SOFT, GREY, NAVY_HI, NAVY_DK = P.ink_soft, P.grey, P.navy_hi, P.navy_dk
    ICON_DIM, TRACK, CREAM_TXT = P.icon_dim, P.track, P.cream_txt
    _TIME_FAMILY, _TIME_WEIGHT = P.time_family, P.time_weight
    _META_FAMILY, _META_WEIGHT = P.meta_family, P.meta_weight


def theme_name(idx=None):
    return THEMES[_theme_idx if idx is None else idx]["name"]


# =========================================================================== #
#  FONTS  --  per-theme display + label faces (bundled + system)              #
# =========================================================================== #
_W = QFont.Weight
# map a theme's font-family string -> (registered family, weight)
_FONT_MAP = {
    "Archivo Black":              ("Archivo", _W.Black),
    "Archivo":                    ("Archivo", _W.Bold),
    "JetBrains Mono":             ("JetBrains Mono", _W.Bold),
    "VT323":                      ("VT323", _W.Normal),
    "Instrument Serif":           ("Instrument Serif", _W.Normal),
    "IBM Plex Sans":              ("IBM Plex Sans", _W.DemiBold),
    "Consolas":                   ("Consolas", _W.Bold),
    "Bahnschrift":                ("Bahnschrift", _W.DemiBold),
    "Georgia":                    ("Georgia", _W.Bold),
    "Segoe UI":                   ("Segoe UI", _W.DemiBold),
    "Segoe UI Semibold":          ("Segoe UI Semibold", _W.DemiBold),
    "Segoe UI Variable Display":  ("Segoe UI Variable Display", _W.Bold),
}
# current theme's resolved faces (set by apply_theme)
_TIME_FAMILY, _TIME_WEIGHT = "Archivo", _W.Black
_META_FAMILY, _META_WEIGHT = "JetBrains Mono", _W.Bold


def _font_for(name, display=False):
    return _FONT_MAP.get(name, (name, _W.Bold if display else _W.DemiBold))


def ensure_fonts():
    """Load every bundled theme font (assets/fonts) plus a few system faces so
    the previews render even under the headless offscreen backend."""
    from PyQt6.QtGui import QFontDatabase
    fonts_dir = os.path.join(APP_DIR, "assets", "fonts")
    if os.path.isdir(fonts_dir):
        for fn in sorted(os.listdir(fonts_dir)):
            if fn.lower().endswith((".ttf", ".otf")):
                QFontDatabase.addApplicationFont(os.path.join(fonts_dir, fn))
    # make sure the common system faces the themes use are available
    win_fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    fams = set(QFontDatabase.families())
    for need, files in (
        ("Consolas", ("consola.ttf", "consolab.ttf", "consolaz.ttf")),
        ("Courier New", ("cour.ttf", "courbd.ttf")),
        ("Segoe UI", ("segoeui.ttf", "segoeuib.ttf", "segoeuisb.ttf")),
        ("Bahnschrift", ("bahnschrift.ttf",)),
        ("Georgia", ("georgia.ttf", "georgiab.ttf")),
    ):
        if need not in fams:
            for fn in files:
                path = os.path.join(win_fonts, fn)
                if os.path.exists(path):
                    QFontDatabase.addApplicationFont(path)
    apply_theme(_theme_idx)


def mono(size: int, bold: bool = False, italic: bool = False,
         display: bool = False) -> QFont:
    """Configured font for the CURRENT theme: display=True -> the theme's Time
    face (big numbers); otherwise the theme's Meta face (labels)."""
    fam, wt = (_TIME_FAMILY, _TIME_WEIGHT) if display else (_META_FAMILY, _META_WEIGHT)
    f = QFont(fam)
    f.setPixelSize(size)
    f.setItalic(italic)
    f.setWeight(wt)
    return f


apply_theme(0)          # initialise the palette globals at import time


def heavy_text(p: QPainter, x: float, baseline: float, text: str,
               font: QFont, color: QColor, weight: float = 0.45) -> float:
    """
    Draw `text` as a filled glyph outline PLUS a stroke of the same colour --
    a faux-bold that thickens Consolas toward the heavier taymio face.
    Returns the text's advance width (for layout).
    """
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addText(QPointF(x, baseline), font, text)
    pen = QPen(color, weight)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(QBrush(color))
    p.drawPath(path)
    p.restore()
    return QFontMetrics(font).horizontalAdvance(text)


def draw_label(p: QPainter, rect, text: str, font: QFont, color: QColor,
               align=Qt.AlignmentFlag.AlignLeft, weight: float = 0.4):
    """
    Draw single-line `text` aligned inside `rect` via glyph paths -- positioned
    by baseline so it is NEVER clipped by a too-short box (unlike drawText()).
    """
    r = QRectF(rect)
    fm = QFontMetrics(font)
    tw = fm.horizontalAdvance(text)
    if align & Qt.AlignmentFlag.AlignHCenter:
        x = r.center().x() - tw / 2
    elif align & Qt.AlignmentFlag.AlignRight:
        x = r.right() - tw
    else:
        x = r.left()
    baseline = r.center().y() + fm.ascent() / 2 - fm.descent() / 2
    heavy_text(p, x, baseline, text, font, color, weight)


# =========================================================================== #
#  Shared painter helpers                                                     #
# =========================================================================== #
def paint_colon_dots(p: QPainter, cx: float, cy: float, dot: float,
                     spread: float, color: QColor):
    """Draw a colon as two slightly-rounded square dots centred on (cx, cy)."""
    rad = dot * 0.26
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(color))
    p.drawRoundedRect(QRectF(cx - dot / 2, cy - spread - dot, dot, dot), rad, rad)
    p.drawRoundedRect(QRectF(cx - dot / 2, cy + spread, dot, dot), rad, rad)
    p.restore()


_SLOT_CACHE = {}


def digit_slot(font: QFont) -> float:
    """Fixed (tabular) slot width = the widest digit for this font. Using it for
    every character makes the layout stable so the time never 'dances' when a
    digit changes (proportional display fonts otherwise shift the whole clock)."""
    key = (font.family(), font.pixelSize(), int(font.weight()))
    if key not in _SLOT_CACHE:
        fm = QFontMetrics(font)
        _SLOT_CACHE[key] = max(fm.horizontalAdvance(str(d)) for d in range(10))
    return _SLOT_CACHE[key]


def draw_digits(p: QPainter, x: float, baseline: float, text: str, font: QFont,
                color: QColor, slot: float, weight: float = 0.4) -> float:
    """Draw `text` with each character centred in a fixed-width `slot`."""
    fm = QFontMetrics(font)
    for ch in text:
        cw = fm.horizontalAdvance(ch)
        heavy_text(p, x + (slot - cw) / 2, baseline, ch, font, color, weight)
        x += slot
    return x


def draw_hms(p: QPainter, area_w: float, cy: float, groups, font: QFont,
             colon_color: QColor):
    """Centre-render a big time from coloured digit `groups` separated by
    square-dot colons -- using fixed digit slots so nothing shifts per second."""
    fm = QFontMetrics(font)
    asc = fm.ascent()
    slot = digit_slot(font)
    dot = max(3.0, asc * 0.15)
    spread = asc * 0.11
    colon_w = dot * 2.6
    n_digits = sum(len(t) for t, _ in groups)
    total = n_digits * slot + colon_w * (len(groups) - 1)
    x = (area_w - total) / 2
    baseline = cy + asc / 2 - fm.descent() / 2
    for i, (text, color) in enumerate(groups):
        x = draw_digits(p, x, baseline, text, font, color, slot)
        if i < len(groups) - 1:
            paint_colon_dots(p, x + colon_w / 2, cy, dot, spread, colon_color)
            x += colon_w


# =========================================================================== #
#  TickSound  --  asynchronous per-second tick playback (for the Timer)       #
# =========================================================================== #
class TickSound:
    def __init__(self, path: str, label: str = "tick sound", volume: float = 0.7):
        self.ok = False
        self._player = None
        self._audio = None
        if not os.path.exists(path):
            print(f"[TUI-CLOCK] warning: {label} '{path}' not found -- "
                  f"running silently.")
            return
        try:
            from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput
            self._audio = QAudioOutput()
            self._audio.setVolume(volume)
            self._player = QMediaPlayer()
            self._player.setAudioOutput(self._audio)
            self._player.setSource(QUrl.fromLocalFile(os.path.abspath(path)))
            self.ok = True
        except Exception as exc:                            # pragma: no cover
            print(f"[TUI-CLOCK] warning: audio backend unavailable ({exc}).")
            self.ok = False

    def tick(self):
        """(Re)start playback from the beginning -- one shot per call."""
        if not self.ok:
            return
        try:
            self._player.stop()
            self._player.play()
        except Exception:                                   # pragma: no cover
            pass

    play_once = tick          # semantic alias (siren plays once to completion)

    def stop(self):
        if not self.ok:
            return
        try:
            self._player.stop()
        except Exception:                                   # pragma: no cover
            pass


# =========================================================================== #
#  MusicPlayer  --  streaming + local playback for the Radio tab              #
# =========================================================================== #
class MusicPlayer:
    def __init__(self):
        self.ok = False
        self.player = None
        self.audio = None
        self.playing = False
        self.has_source = False        # is a track/stream loaded (for resume)?
        try:
            from PyQt6.QtMultimedia import (QMediaPlayer, QAudioOutput,
                                            QMediaDevices)
            self.audio = QAudioOutput()
            # Bind the current default output device explicitly. Normally Qt
            # picks it up itself, but being explicit avoids a silent "no device"
            # QAudioOutput on some macOS setups.
            dev = QMediaDevices.defaultAudioOutput()
            if dev is not None and not dev.isNull():
                self.audio.setDevice(dev)
            else:
                print("[TUI-CLOCK] warning: no default audio output device found "
                      "-- music/streams will be silent.")
            self.audio.setVolume(0.55)
            self.player = QMediaPlayer()
            self.player.setAudioOutput(self.audio)
            # Surface backend errors instead of failing silently.
            self.player.errorOccurred.connect(
                lambda e, s: print(f"[TUI-CLOCK] media error: {e} -- {s}"))
            self.ok = True
            print(f"[TUI-CLOCK] audio out: "
                  f"{dev.description() if dev and not dev.isNull() else 'NONE'}")
        except Exception as exc:                            # pragma: no cover
            print(f"[TUI-CLOCK] warning: music backend unavailable ({exc}).")

    def play_url(self, url: str):
        if not self.ok:
            return
        try:
            self.player.setSource(QUrl(url))
            self.player.play()
            self.playing = True
            self.has_source = True
        except Exception as exc:                            # pragma: no cover
            print(f"[TUI-CLOCK] warning: could not start stream ({exc}).")

    def play_file(self, path: str):
        if not self.ok:
            return
        if not os.path.exists(path):
            print(f"[TUI-CLOCK] warning: track not found: {path}")
            return
        print(f"[TUI-CLOCK] play local: {path}")
        self.player.setSource(QUrl.fromLocalFile(os.path.abspath(path)))
        self.player.play()
        self.playing = True
        self.has_source = True

    def resume(self):
        """Resume from the current position (does NOT restart the track)."""
        if self.ok and self.has_source:
            self.player.play()
            self.playing = True

    def toggle(self):
        if not self.ok:
            return
        if self.playing:
            self.player.pause()
            self.playing = False
        else:
            self.player.play()
            self.playing = True

    def stop(self):
        if self.ok:
            self.player.stop()
            self.playing = False

    def set_volume(self, v: float):
        if self.ok:
            self.audio.setVolume(max(0.0, min(1.0, v)))


# =========================================================================== #
#  StatBar / StatRow / FooterCell  (Clock tab building blocks)                #
# =========================================================================== #
class StatBar(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._target = 0.0
        self._shown = 0.0
        self.setFixedHeight(9)
        self._anim = QPropertyAnimation(self, b"shown", self)
        self._anim.setDuration(450)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def get_shown(self):
        return self._shown

    def set_shown(self, v):
        self._shown = v
        self.update()

    shown = pyqtProperty(float, fget=get_shown, fset=set_shown)

    def set_value(self, frac):
        frac = max(0.0, min(1.0, frac))
        self._target = frac
        self._anim.stop()
        self._anim.setStartValue(self._shown)
        self._anim.setEndValue(frac)
        self._anim.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        rad = r.height() / 2
        p.setPen(QPen(INK, 1.3))
        p.setBrush(QBrush(TRACK))
        p.drawRoundedRect(r, rad, rad)
        if self._shown > 0.001:
            fr = QRectF(r).adjusted(1, 1, -1, -1)
            fr.setWidth(max(fr.height(), (r.width() - 2) * self._shown))
            p.setClipRect(r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(RED))
            frad = fr.height() / 2
            p.drawRoundedRect(fr, frad, frad)
        p.end()


class StatRow(QWidget):
    def __init__(self, label, parent=None):
        super().__init__(parent)
        self._label = label
        self._value_text = "--"
        self.bar = StatBar(self)
        self.setFixedHeight(15)

    def set(self, frac, value_text):
        self._value_text = value_text
        self.bar.set_value(frac)
        self.update()

    def resizeEvent(self, _):
        bar_x = int(self.width() * 0.46)
        self.bar.setGeometry(bar_x, (self.height() - 9) // 2,
                             self.width() - bar_x, 9)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        draw_label(p, QRect(0, 0, 38, self.height()), self._label,
                   mono(12, bold=True), INK)
        draw_label(p, QRect(38, 0, int(self.width() * 0.46) - 40, self.height()),
                   self._value_text, mono(12, bold=True, italic=True), INK)
        p.end()


class FooterCell(QWidget):
    def __init__(self, role, parent=None):
        super().__init__(parent)
        self._role = role                # 'navy' | 'red' | 'gold'
        self._value = ""
        self._label = ""

    def set(self, value, label):
        self._value, self._label = value, label
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fill = {"navy": NAVY, "red": RED, "gold": GOLD}[self._role]   # live colour
        text = INK if fill.lightness() > 150 else CREAM_TXT
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(INK, 2))
        p.setBrush(QBrush(fill))
        p.drawRoundedRect(r, 4, 4)
        vf, lf = mono(13, bold=True), mono(11, bold=True)
        vm, lm = QFontMetrics(vf), QFontMetrics(lf)
        vx = r.center().x() - vm.horizontalAdvance(self._value) / 2
        lx = r.center().x() - lm.horizontalAdvance(self._label) / 2
        heavy_text(p, vx, r.top() + r.height() * 0.46, self._value, vf, text, 0.4)
        heavy_text(p, lx, r.top() + r.height() * 0.87, self._label, lf, text, 0.35)
        p.end()


# =========================================================================== #
#  TuiButton  --  navy primary / cream secondary, soft shadow + press         #
# =========================================================================== #
class TuiButton(QWidget):
    clicked = pyqtSignal()

    def __init__(self, text, primary=False, small=False, danger=False, parent=None):
        super().__init__(parent)
        self._text = text
        self._primary = primary
        self._small = small
        self._danger = danger            # red fill (resolved live, e.g. cancel)
        self._hover = 0.0
        self._pressed = False
        self.setMinimumHeight(20 if small else 30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._anim = QPropertyAnimation(self, b"hover", self)
        self._anim.setDuration(130)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def get_hover(self):
        return self._hover

    def set_hover(self, v):
        self._hover = v
        self.update()

    hover = pyqtProperty(float, fget=get_hover, fset=set_hover)

    def set_text(self, text):
        self._text = text
        self.update()

    def enterEvent(self, _):
        self._to(1.0)

    def leaveEvent(self, _):
        self._to(0.0)

    def _to(self, t):
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(t)
        self._anim.start()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
            e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False
            self.update()
            if self.rect().contains(e.position().toPoint()):
                self.clicked.emit()
            e.accept()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        full = QRectF(self.rect())
        rad = 5.0
        gap = 3.0
        face = full.adjusted(1.5, 1.5, -1.5, -(1.5 + gap))
        if self._pressed:
            face.translate(0, gap)

        primary = self._primary or self._danger
        base = RED if self._danger else NAVY
        if primary:
            if not self._pressed:
                sh = QRectF(face); sh.translate(0, gap)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(NAVY_DK))
                p.drawRoundedRect(sh, rad, rad)
            fill = lerp_color(base, lerp_color(base, QColor("#FFFFFF"), 0.18), self._hover)
            p.setPen(QPen(NAVY_DK, 1.4)); p.setBrush(QBrush(fill))
            p.drawRoundedRect(face, rad, rad)
            fg = CREAM_TXT
        else:
            if not self._pressed:
                sh = QRectF(face); sh.translate(0, gap)
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(lerp_color(INK, BG, 0.35)))
                p.drawRoundedRect(sh, rad, rad)
            fill = lerp_color(BG, GOLD, self._hover * 0.28)
            p.setPen(QPen(INK, 2)); p.setBrush(QBrush(fill))
            p.drawRoundedRect(face, rad, rad)
            fg = INK
        p.setFont(mono(11 if self._small else 13, bold=True))
        heavy_text_center(p, face, self._text, mono(11 if self._small else 13, bold=True), fg)
        p.end()


def heavy_text_center(p, rect: QRectF, text, font, color, weight=0.7):
    """Faux-bold centred text inside rect."""
    fm = QFontMetrics(font)
    x = rect.center().x() - fm.horizontalAdvance(text) / 2
    baseline = rect.center().y() + fm.ascent() / 2 - fm.descent() / 2
    heavy_text(p, x, baseline, text, font, color, weight)


# =========================================================================== #
#  TuiCheckbox                                                                #
# =========================================================================== #
class TuiCheckbox(QWidget):
    toggled = pyqtSignal(bool)

    def __init__(self, label, checked=False, parent=None):
        super().__init__(parent)
        self._label = label
        self._checked = checked
        self._hover = False
        self.setMinimumHeight(18)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def is_checked(self):
        return self._checked

    def set_checked(self, v):
        if v != self._checked:
            self._checked = v
            self.update()
            self.toggled.emit(v)

    def enterEvent(self, _):
        self._hover = True; self.update()

    def leaveEvent(self, _):
        self._hover = False; self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.set_checked(not self._checked)
            e.accept()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        s = 14
        box = QRectF(1, (self.height() - s) / 2, s, s)
        p.setPen(QPen(INK, 2))
        p.setBrush(QBrush(RED if self._checked else BG))
        p.drawRoundedRect(box, 3, 3)
        if self._checked:
            p.setPen(QPen(CREAM_TXT, 2))
            p.drawLine(int(box.left() + 3), int(box.center().y() + 1),
                       int(box.center().x() - 1), int(box.bottom() - 3))
            p.drawLine(int(box.center().x() - 1), int(box.bottom() - 3),
                       int(box.right() - 2), int(box.top() + 3))
        draw_label(p, QRect(int(s) + 7, 0, self.width() - int(s) - 7, self.height()),
                   self._label, mono(11, bold=True), NAVY if self._hover else INK)
        p.end()


# =========================================================================== #
#  TuiSlider  --  volume slider (moon knob), used on the Radio tab            #
# =========================================================================== #
class TuiSlider(QWidget):
    changed = pyqtSignal(float)

    def __init__(self, value=0.55, parent=None):
        super().__init__(parent)
        self._v = value
        self.setMinimumWidth(50)
        self.setFixedHeight(18)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    R = 5.5          # knob radius
    PAD = 7.0        # knob never comes closer than this to the widget edge

    def value(self):
        return self._v

    def set_value(self, v):
        self._v = max(0.0, min(1.0, v))
        self.update()
        self.changed.emit(self._v)

    def _set_from_x(self, x):
        span = max(1.0, self.width() - 2 * self.PAD)
        self._v = max(0.0, min(1.0, (x - self.PAD) / span))
        self.update()
        self.changed.emit(self._v)

    def mousePressEvent(self, e):
        self._set_from_x(e.position().x()); e.accept()

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._set_from_x(e.position().x()); e.accept()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cy = self.height() / 2
        p.setPen(QPen(INK, 2))
        p.drawLine(int(self.PAD), int(cy), int(self.width() - self.PAD), int(cy))
        # knob stays fully inside the widget at both ends (no clipping)
        kx = self.PAD + self._v * (self.width() - 2 * self.PAD)
        p.setPen(QPen(INK, 1.5))
        p.setBrush(QBrush(GOLD))
        p.drawEllipse(QPointF(kx, cy), self.R, self.R)
        p.end()


# =========================================================================== #
#  SeekBar  --  interactive playback progress bar (Radio tab)                 #
# =========================================================================== #
class SeekBar(QWidget):
    """Local files: shows position/duration and seeks on click/drag.
    Live streams: shows a moving 'LIVE' bar (not seekable)."""
    seek = pyqtSignal(float)          # 0..1 target position

    def __init__(self, parent=None):
        super().__init__(parent)
        self._frac = 0.0
        self._live = False
        self._phase = 0.0
        self._hover = False
        self.setFixedHeight(14)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_progress(self, frac):
        self._frac = max(0.0, min(1.0, frac)); self.update()

    def set_live(self, live):
        if live != self._live:
            self._live = live; self.update()

    def tick_phase(self):
        if self._live:
            self._phase = (self._phase + 0.05) % 1.0; self.update()

    def enterEvent(self, _): self._hover = True; self.update()
    def leaveEvent(self, _): self._hover = False; self.update()

    R = 4.5          # knob radius; the knob is inset by R so it never overhangs

    def _track(self):
        cy = self.height() / 2
        # leave R padding on both sides so nothing is drawn outside the widget
        return QRectF(2 + self.R, cy - 3, self.width() - 4 - 2 * self.R, 6)

    def _emit(self, x):
        if self._live:
            return
        t = self._track()
        frac = (x - t.left()) / max(1.0, t.width())
        self.seek.emit(max(0.0, min(1.0, frac)))

    def mousePressEvent(self, e):
        self._emit(e.position().x()); e.accept()

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._emit(e.position().x()); e.accept()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = self._track()
        cy = self.height() / 2
        p.setPen(QPen(INK, 1.4)); p.setBrush(QBrush(TRACK))
        p.drawRoundedRect(t, 3, 3)
        clip = QPainterPath(); clip.addRoundedRect(t, 3, 3)
        if self._live:
            # just a moving highlight -- the "LIVE" label lives below the bar
            # (in RadioPanel) so nothing overlaps it.
            p.save(); p.setClipPath(clip)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(NAVY))
            w = t.width(); seg = w * 0.3
            x0 = t.left() + self._phase * (w + seg) - seg
            p.drawRoundedRect(QRectF(x0, t.top(), seg, t.height()), 3, 3)
            p.restore()
        else:
            kx = t.left() + self._frac * t.width()
            p.save(); p.setClipPath(clip)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(NAVY))
            fr = QRectF(t); fr.setWidth(max(t.height(), kx - t.left()))
            p.drawRoundedRect(fr, 3, 3)
            p.restore()
            p.setPen(QPen(INK, 1.3)); p.setBrush(QBrush(GOLD if self._hover else CREAM_TXT))
            p.drawEllipse(QPointF(kx, cy), self.R, self.R)
        p.end()


# =========================================================================== #
#  SidebarButton  --  dark dock tab with gold active/hover chip               #
# =========================================================================== #
class SidebarButton(QWidget):
    clicked = pyqtSignal()

    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._active = False
        self._hover = 0.0
        self.setFixedSize(40, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._anim = QPropertyAnimation(self, b"hover", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def get_hover(self):
        return self._hover

    def set_hover(self, v):
        self._hover = v; self.update()

    hover = pyqtProperty(float, fget=get_hover, fset=set_hover)

    def set_active(self, a):
        self._active = a; self.update()

    def enterEvent(self, _):
        self._to(1.0)

    def leaveEvent(self, _):
        self._to(0.0)

    def _to(self, t):
        self._anim.stop(); self._anim.setStartValue(self._hover)
        self._anim.setEndValue(t); self._anim.start()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(); e.accept()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect())
        if self._active or self._hover > 0.01:
            chip = r.adjusted(4, 3, -4, -3)
            col = GOLD if self._active else lerp_color(DARK, GOLD, 0.82 * self._hover)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(col))
            p.drawRoundedRect(chip, 5, 5)
        icon = INK if self._active else lerp_color(ICON_DIM, INK, 0.85 * self._hover)
        self._paint_icon(p, r, icon)
        p.end()

    def _paint_icon(self, p, r, col):
        cx, cy = r.center().x(), r.center().y()
        pen = QPen(col, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)

        if self._kind == "clock":
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(col))
            p.drawEllipse(QPointF(cx, cy), 7, 7)
            hp = QPen(GOLD if self._active else DARK, 1.4); hp.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(hp)
            p.drawLine(QPointF(cx, cy), QPointF(cx, cy - 4))
            p.drawLine(QPointF(cx, cy), QPointF(cx + 3, cy + 1))
        elif self._kind == "radio":
            p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath(); path.moveTo(cx - 8, cy)
            path.cubicTo(cx - 4, cy - 7, cx - 1, cy + 6, cx + 3, cy - 1)
            path.cubicTo(cx + 5, cy - 4, cx + 6, cy - 3, cx + 8, cy - 3)
            p.drawPath(path)
        elif self._kind == "stopwatch":
            # crescent moon (matches taymio's tab-3 glyph)
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(col))
            outer = QPainterPath(); outer.addEllipse(QPointF(cx, cy), 7, 7)
            inner = QPainterPath(); inner.addEllipse(QPointF(cx + 3.2, cy - 1.5), 6, 6)
            p.drawPath(outer.subtracted(inner))
        elif self._kind == "calc":
            p.setPen(QPen(col, 2.6)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawLine(QPointF(cx - 6, cy), QPointF(cx + 6, cy))
            p.drawLine(QPointF(cx, cy - 6), QPointF(cx, cy + 6))
        elif self._kind == "calendar":
            p.setPen(QPen(col, 1.6)); p.setBrush(Qt.BrushStyle.NoBrush)
            body = QRectF(cx - 7, cy - 6, 14, 12)
            p.drawRoundedRect(body, 2, 2)
            p.drawLine(QPointF(cx - 7, cy - 2), QPointF(cx + 7, cy - 2))
            p.setPen(QPen(col, 1.4))
            p.drawLine(QPointF(cx - 4, cy - 8), QPointF(cx - 4, cy - 5))
            p.drawLine(QPointF(cx + 4, cy - 8), QPointF(cx + 4, cy - 5))
        elif self._kind == "timer":
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(col))
            p.drawPolygon(QPolygonF([QPointF(cx, cy - 7), QPointF(cx + 7, cy + 6),
                                     QPointF(cx - 7, cy + 6)]))
        elif self._kind == "shutdown":
            pn = QPen(col, 1.8); pn.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pn); p.setBrush(Qt.BrushStyle.NoBrush)
            ring = QRectF(cx - 5.5, cy - 4.5, 11, 11)
            path = QPainterPath(); path.arcMoveTo(ring, 68)
            path.arcTo(ring, 68, 344)
            p.drawPath(path)
            p.drawLine(QPointF(cx, cy - 7), QPointF(cx, cy - 0.5))
        elif self._kind == "themes":
            p.setPen(QPen(col, 1.3)); p.setBrush(QBrush(col))
            for dx, dy in ((-5, -5), (2, -5), (-5, 2), (2, 2)):
                p.drawRoundedRect(QRectF(cx + dx, cy + dy, 5, 5), 1, 1)


# =========================================================================== #
#  PanelHeader  --  "<glyph> TITLE ....... №N" strip                          #
# =========================================================================== #
class PanelHeader(QWidget):
    def __init__(self, glyph, title, tag, parent=None):
        super().__init__(parent)
        self._glyph = glyph
        self._title = title
        self._tag = tag
        self.setFixedHeight(18)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cy = self.height() / 2
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(INK))
        if self._glyph == "clock":
            p.drawEllipse(QPointF(5, cy), 3.5, 3.5)
        elif self._glyph == "timer":
            p.drawPolygon(QPolygonF([QPointF(5, cy - 4), QPointF(10, cy + 3),
                                     QPointF(0, cy + 3)]))
        elif self._glyph == "moon":
            outer = QPainterPath(); outer.addEllipse(QPointF(5, cy), 4, 4)
            inner = QPainterPath(); inner.addEllipse(QPointF(7, cy - 1), 3.4, 3.4)
            p.drawPath(outer.subtracted(inner))
        elif self._glyph == "radio":
            # a clean tilde, inset from the left edge so it isn't clipped
            pen = QPen(INK, 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            path.moveTo(1.5, cy + 1.5)
            path.cubicTo(3, cy - 3.5, 5, cy - 3.5, 6.5, cy)
            path.cubicTo(8, cy + 3.5, 10, cy + 3.5, 11.5, cy - 1.5)
            p.drawPath(path)
        elif self._glyph == "shutdown":
            # power symbol, inset from the left edge so it isn't clipped
            pen = QPen(INK, 1.6); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
            ring = QRectF(1.5, cy - 4, 9, 9)              # centred at (6, cy)
            path = QPainterPath(); path.arcMoveTo(ring, 68)
            path.arcTo(ring, 68, 344)
            p.drawPath(path)
            p.drawLine(QPointF(6, cy - 6), QPointF(6, cy - 0.5))
        elif self._glyph == "themes":
            # 2x2 swatch grid
            for dx, dy in ((0, 0), (5, 0), (0, 5), (5, 5)):
                p.drawRoundedRect(QRectF(1 + dx, cy - 4.5 + dy, 4, 4), 1, 1)

        p.setPen(INK)
        heavy_text(p, 15, cy + 4, self._title, mono(11, bold=True), INK, 0.5)
        # red №N tag
        f = mono(16, bold=True)
        fm = QFontMetrics(f)
        tw = fm.horizontalAdvance(self._tag)
        heavy_text(p, self.width() - tw, cy + fm.ascent() / 2 - fm.descent() / 2,
                   self._tag, f, RED, 0.6)
        p.setPen(QPen(INK, 2))
        p.drawLine(0, self.height() - 1, self.width(), self.height() - 1)
        p.end()


# =========================================================================== #
#  GpuMonitor  --  best-effort GPU utilisation via nvidia-smi (cached)         #
# =========================================================================== #
class GpuMonitor:
    """Polls `nvidia-smi` for GPU utilisation, cached so the UI thread only
    shells out every couple of seconds. Returns (0..1 fraction, text). Any
    failure (no NVIDIA GPU / tool missing) latches to N/A and stops probing."""
    def __init__(self):
        self._ok = None                 # None=unknown, True/False once probed
        self._val = (0.0, "N/A")
        self._clock = QElapsedTimer(); self._clock.start()
        self._last = -10_000
        self._smi = self._find_smi()

    @staticmethod
    def _find_smi():
        if _IS_WINDOWS:
            cand = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                "System32", "nvidia-smi.exe")
            if os.path.exists(cand):
                return cand
        return "nvidia-smi"

    def read(self):
        if self._ok is False:
            return self._val
        if self._ok is not None and self._clock.elapsed() - self._last < 1800:
            return self._val
        self._last = self._clock.elapsed()
        try:
            flags = 0x08000000 if _IS_WINDOWS else 0     # CREATE_NO_WINDOW
            out = subprocess.run(
                [self._smi, "--query-gpu=utilization.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=1.2, creationflags=flags)
            u = float(out.stdout.strip().splitlines()[0].strip())
            self._val = (max(0.0, min(1.0, u / 100.0)), f"{u:.0f}%")
            self._ok = True
        except Exception:
            self._ok = False
            self._val = (0.0, "N/A")
        return self._val


# =========================================================================== #
#  ClockPanel  (Tab 1 -- TIME)                                                #
# =========================================================================== #
class ClockPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.header = PanelHeader("clock", "TIME", "№1", self)
        self.cpu_row = StatRow("CPU", self)
        self.ram_row = StatRow("RAM", self)
        self.gpu_row = StatRow("GPU", self)
        self.bat_row = StatRow("BAT", self)
        self.cell_date = FooterCell("navy", self)
        self.cell_day = FooterCell("red", self)
        self.cell_week = FooterCell("gold", self)
        self._clock_style = "digital24"     # digital24 | digital12 | analog
        self._opt_24h = True
        self._show_seconds = True
        self._show_cpu = True
        self._show_ram = True
        self._show_gpu = False
        self._show_bat = False
        self._gpu = GpuMonitor()
        self.gpu_row.setVisible(False)
        self.bat_row.setVisible(False)
        if _HAS_PSUTIL:
            try:
                psutil.cpu_percent(interval=None)
            except Exception:
                pass
        self._stats = QTimer(self); self._stats.timeout.connect(self._update_stats)
        self._stats.start(1000)
        self._tick = QTimer(self); self._tick.timeout.connect(self.update)
        self._tick.start(100)
        self._update_stats()

    ROW_H, ROW_GAP = 15, 1

    def apply_options(self, clock_style="digital24", show_seconds=True,
                      show_cpu=True, show_ram=True, show_gpu=False,
                      show_bat=False):
        self._clock_style = clock_style
        self._opt_24h = (clock_style != "digital12")
        self._show_seconds = show_seconds
        self._show_cpu = show_cpu
        self._show_ram = show_ram
        self._show_gpu = show_gpu
        self._show_bat = show_bat
        self.cpu_row.setVisible(show_cpu)
        self.ram_row.setVisible(show_ram)
        self.gpu_row.setVisible(show_gpu)
        self.bat_row.setVisible(show_bat)
        self._relayout_stats()
        self.update()

    def _stat_rows(self):
        return [r for flag, r in ((self._show_cpu, self.cpu_row),
                                  (self._show_ram, self.ram_row),
                                  (self._show_gpu, self.gpu_row),
                                  (self._show_bat, self.bat_row)) if flag]

    def _stats_top(self, n):
        """Y of the top of the stat block for `n` rows, anchored just above the
        date/day/week footer -- so the block grows UPWARD as rows are added."""
        block_h = n * self.ROW_H + (n - 1) * self.ROW_GAP if n else 0
        return self.height() - 33 - block_h

    def _region_bot(self):
        """Bottom of the big-clock area. Shrinks as more stat rows appear so the
        clock always sits clear above them (2 rows == the classic layout)."""
        n = len(self._stat_rows())
        return (self._stats_top(n) - 4) if n else self.height() - 36

    def _relayout_stats(self):
        w = self.width()
        rows = self._stat_rows()
        top = self._stats_top(len(rows))
        for i, r in enumerate(rows):
            r.setGeometry(0, int(top + i * (self.ROW_H + self.ROW_GAP)), w, self.ROW_H)

    def resizeEvent(self, _):
        w = self.width()
        self.header.setGeometry(0, 0, w, 18)
        self._relayout_stats()
        fy = self.height() - 30
        gap = 5
        cw = (w - gap * 2) / 3
        self.cell_date.setGeometry(0, fy, int(cw), 30)
        self.cell_day.setGeometry(int(cw + gap), fy, int(cw), 30)
        self.cell_week.setGeometry(int((cw + gap) * 2), fy, int(cw), 30)

    def _update_stats(self):
        if _HAS_PSUTIL:
            try:
                cpu = psutil.cpu_percent(interval=None)
                vm = psutil.virtual_memory()
                self.cpu_row.set(cpu / 100.0, f"{cpu:.0f}%")
                self.ram_row.set(vm.percent / 100.0, f"{vm.used/(1024**3):.1f} GB")
            except Exception:
                self.cpu_row.set(0, "N/A"); self.ram_row.set(0, "N/A")
        else:
            self.cpu_row.set(0, "N/A"); self.ram_row.set(0, "N/A")
        if self._show_gpu:
            frac, txt = self._gpu.read()
            self.gpu_row.set(frac, txt)
        if self._show_bat:
            self.bat_row.set(*self._battery())
        now = app_now()
        self.cell_date.set(now.strftime("%d"), now.strftime("%b").upper())
        self.cell_day.set(now.strftime("%a").upper(), "DAY")
        self.cell_week.set(str(now.isocalendar()[1]), "WEEK")

    @staticmethod
    def _battery():
        """(fraction, text) for the battery meter -- 'N/A' on desktops."""
        if not _HAS_PSUTIL:
            return 0.0, "N/A"
        try:
            b = psutil.sensors_battery()
        except Exception:
            b = None
        if b is None:
            return 0.0, "N/A"
        pct = max(0, min(100, int(b.percent)))
        tag = " AC" if getattr(b, "power_plugged", False) else ""
        return pct / 100.0, f"{pct}%{tag}"

    def paintEvent(self, _):
        now = app_now()
        p = QPainter(self)
        region_top, region_bot = 20, self._region_bot()
        if self._clock_style == "analog":
            self._paint_analog(p, now, region_top, region_bot)
            p.end()
            return
        if self._opt_24h:
            hh = now.strftime("%H")
        else:
            hh = f"{((now.hour + 11) % 12) + 1:02d}"       # 12-hour, zero-padded
        mm, ss = now.strftime("%M"), now.strftime("%S")
        cy = (region_top + region_bot) / 2
        big = mono(58, bold=True, display=True)
        small = mono(20, bold=True, display=True)
        fm, fms = QFontMetrics(big), QFontMetrics(small)
        slot_b, slot_s = digit_slot(big), digit_slot(small)
        dot = max(3.0, fm.ascent() * 0.15)
        colon_w = dot * 2.4
        # a trailing slot holds either the seconds (":SS") or, in 12-hour mode
        # without seconds, the AM/PM marker; nothing when both are off.
        if self._show_seconds:
            tail = ":" + ss
        elif not self._opt_24h:
            tail = "AM" if now.hour < 12 else "PM"
        else:
            tail = ""
        # everything on fixed slots -> total width is constant -> no dancing
        gap = 5
        tail_w = (3 * slot_s) if tail else 0.0
        core = 2 * slot_b + colon_w + 2 * slot_b
        total = core + (gap + tail_w if tail else 0.0)
        x = (self.width() - total) / 2
        baseline = cy + fm.ascent() / 2 - fm.descent() / 2
        x = draw_digits(p, x, baseline, hh, big, INK, slot_b)
        if now.microsecond < 500_000:          # blinking colon (slot reserved)
            paint_colon_dots(p, x + colon_w / 2, cy, dot, fm.ascent() * 0.11, RED)
        x += colon_w
        x = draw_digits(p, x, baseline, mm, big, INK, slot_b)
        if tail:
            draw_digits(p, x + gap, baseline, tail, small, NAVY, slot_s, 0.6)
        p.end()

    def _paint_analog(self, p, now, region_top, region_bot):
        """A hand-drawn analog face in the live theme: ink dial + ticks, navy
        hour/minute hands, a smooth-sweeping red second hand and a gold cap."""
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() / 2.0
        cy = (region_top + region_bot) / 2.0
        R = min(self.width(), region_bot - region_top) / 2.0 - 6
        if R < 12:
            return
        # face
        p.setPen(QPen(INK, 3)); p.setBrush(QBrush(_mix(BG, INK, 0.04)))
        p.drawEllipse(QPointF(cx, cy), R, R)
        # tick marks: 60 minute ticks, every 5th is a bold hour tick
        for i in range(60):
            ang = math.radians(i * 6)
            sn, cs = math.sin(ang), math.cos(ang)
            hour = (i % 5 == 0)
            r0 = R - (R * 0.16 if hour else R * 0.07)
            p.setPen(QPen(INK, 2.6 if hour else 1.2))
            p.drawLine(QPointF(cx + r0 * sn, cy - r0 * cs),
                       QPointF(cx + (R - 2) * sn, cy - (R - 2) * cs))
        # hand angles (degrees clockwise from 12)
        secf = now.second + now.microsecond / 1e6
        a_h = math.radians(30 * (now.hour % 12) + 0.5 * now.minute)
        a_m = math.radians(6 * now.minute + 0.1 * now.second)
        a_s = math.radians(6 * secf)

        def hand(angle, length, width, color, tail=0.0):
            sn, cs = math.sin(angle), math.cos(angle)
            pen = QPen(color, width)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(QPointF(cx - tail * sn, cy + tail * cs),
                       QPointF(cx + length * sn, cy - length * cs))

        hand(a_h, R * 0.52, 5.0, INK)                       # hour
        hand(a_m, R * 0.76, 3.6, NAVY)                      # minute
        if self._show_seconds:
            hand(a_s, R * 0.82, 1.6, RED, tail=R * 0.20)    # sweeping second
        # centre cap
        p.setPen(QPen(INK, 1.5)); p.setBrush(QBrush(GOLD))
        p.drawEllipse(QPointF(cx, cy), 3.6, 3.6)


# =========================================================================== #
#  StopwatchPanel  (Tab 3 -- HH:MM:SS.cc)                                     #
# =========================================================================== #
class StopwatchPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.header = PanelHeader("moon", "STOPWATCH", "№3", self)
        self._elapsed_ms = 0
        self._running = False
        self._laps = []                    # cumulative ms at each recorded lap
        self._clock = QElapsedTimer()
        self.btn_start = TuiButton("START", primary=True, parent=self)
        self.btn_reset = TuiButton("RESET", primary=False, parent=self)
        self.btn_start.clicked.connect(self._toggle)
        self.btn_reset.clicked.connect(self._reset_or_lap)
        self._ui = QTimer(self); self._ui.timeout.connect(self.update)
        self._ui.setInterval(16)

    def resizeEvent(self, _):
        w = self.width()
        self.header.setGeometry(0, 0, w, 18)
        by = self.height() - 34
        gap = 8
        bw = (w - gap) / 2
        self.btn_start.setGeometry(0, by, int(bw), 32)
        self.btn_reset.setGeometry(int(bw + gap), by, int(bw), 32)

    def _current_ms(self):
        return self._elapsed_ms + (self._clock.elapsed() if self._running else 0)

    @staticmethod
    def _fmt(ms):
        cc = (ms % 1000) // 10; s = ms // 1000
        h, m, sec = s // 3600, (s % 3600) // 60, s % 60
        return (f"{h}:{m:02d}:{sec:02d}.{cc:02d}" if h
                else f"{m:02d}:{sec:02d}.{cc:02d}")

    def _toggle(self):
        if self._running:
            self._elapsed_ms += self._clock.elapsed()
            self._running = False; self._ui.stop(); self.btn_start.set_text("START")
        else:
            self._clock.restart(); self._running = True
            self._ui.start(); self.btn_start.set_text("PAUSE")
        self.btn_reset.set_text("LAP" if self._running else "RESET")
        self.update()

    def _reset_or_lap(self):
        if self._running:                  # while running, this button records a lap
            self._laps.append(self._current_ms())
        else:
            self._elapsed_ms = 0; self._laps = []
        self.update()

    def _reset(self):                      # kept for API compatibility
        self._running = False; self._ui.stop(); self._elapsed_ms = 0
        self._laps = []
        self.btn_start.set_text("START"); self.btn_reset.set_text("RESET")
        self.update()

    def paintEvent(self, _):
        ms = self._current_ms()
        hh = f"{ms // 3600000:02d}"
        mm = f"{(ms // 60000) % 60:02d}"
        ss = f"{(ms // 1000) % 60:02d}"
        cc = f"{(ms % 1000) // 10:02d}"
        p = QPainter(self)
        # when laps exist the big time lifts up to make room for the split list
        region_top = 20
        region_bot = (self.height() - 92) if self._laps else (self.height() - 40)
        cy = (region_top + region_bot) / 2
        big = mono(40, bold=True, display=True)
        small = mono(16, bold=True, display=True)
        base = INK if not self._running else NAVY
        fm = QFontMetrics(big)
        slot_b, slot_s = digit_slot(big), digit_slot(small)
        dot = max(3.0, fm.ascent() * 0.15); colon_w = dot * 2.6
        spread = fm.ascent() * 0.11
        # fixed slots -> HH:MM:SS never shifts as the hundredths race
        gap = 3
        tail = "." + cc
        tail_w = 3 * slot_s
        core = 6 * slot_b + 2 * colon_w
        total = core + gap + tail_w
        x = (self.width() - total) / 2
        baseline = cy + fm.ascent() / 2 - fm.descent() / 2
        for i, g in enumerate((hh, mm, ss)):
            x = draw_digits(p, x, baseline, g, big, base, slot_b)
            if i < 2:
                paint_colon_dots(p, x + colon_w / 2, cy, dot, spread, RED)
                x += colon_w
        draw_digits(p, x + gap, baseline, tail, small, RED, slot_s, 0.6)

        # ---- lap splits (most recent first) --------------------------------
        if self._laps:
            lf = mono(11, bold=True)
            row_h = 15
            ly = self.height() - 40 - row_h
            n = len(self._laps)
            # show up to the 3 latest laps, newest at the top
            for k in range(n - 1, max(-1, n - 4), -1):
                prev = self._laps[k - 1] if k > 0 else 0
                split = self._laps[k] - prev
                rr = QRect(4, int(ly), self.width() - 8, row_h)
                draw_label(p, rr, f"LAP {k + 1:02d}", lf, NAVY,
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, 0.3)
                draw_label(p, rr, self._fmt(split), lf, INK,
                           Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter, 0.3)
                draw_label(p, rr, self._fmt(self._laps[k]), lf, INK_SOFT,
                           Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, 0.3)
                ly -= row_h
        p.end()


# =========================================================================== #
#  CalculatorPanel  (Tab 4)                                                   #
# =========================================================================== #
def safe_eval(expr: str):
    """Evaluate a + - * / ^ expression with correct precedence (no eval()).
    `^` is exponentiation -- right-associative and binds tighter than * / ."""
    tokens = []
    i = 0
    while i < len(expr):
        c = expr[i]
        if c in "0123456789.":
            j = i
            while j < len(expr) and expr[j] in "0123456789.":
                j += 1
            tokens.append(float(expr[i:j])); i = j
        elif c in "+-*/^":
            tokens.append(c); i += 1
        else:
            i += 1
    # shunting-yard -> RPN (^ is right-associative, so equal-prec ^ does NOT pop)
    prec = {"+": 1, "-": 1, "*": 2, "/": 2, "^": 3}
    RIGHT = {"^"}
    out, ops = [], []
    for t in tokens:
        if isinstance(t, float):
            out.append(t)
        else:
            while ops and (prec[ops[-1]] > prec[t]
                           or (prec[ops[-1]] == prec[t] and t not in RIGHT)):
                out.append(ops.pop())
            ops.append(t)
    while ops:
        out.append(ops.pop())
    st = []
    for t in out:
        if isinstance(t, float):
            st.append(t)
        else:
            if len(st) < 2:
                raise ValueError
            b, a = st.pop(), st.pop()
            if t == "+": st.append(a + b)
            elif t == "-": st.append(a - b)
            elif t == "*": st.append(a * b)
            elif t == "/":
                if b == 0:
                    raise ZeroDivisionError
                st.append(a / b)
            elif t == "^":
                try:
                    r = a ** b
                except Exception:
                    raise ValueError
                # floats overflow to OverflowError (-> ERR); a negative base with
                # a fractional exponent yields a complex -> treat as an error too
                if isinstance(r, complex):
                    raise ValueError
                st.append(r)
    if len(st) != 1:
        raise ValueError
    return st[0]


class CalculatorPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._expr = ""
        self._display = "0"
        self.buttons = {}
        specs = [
            ("C", "op2"), ("BS", "op2"), ("/", "nav"), ("*", "nav"),
            ("7", "num"), ("8", "num"), ("9", "num"), ("-", "nav"),
            ("4", "num"), ("5", "num"), ("6", "num"), ("+", "nav"),
            ("1", "num"), ("2", "num"), ("3", "num"), ("=", "eq"),
            ("0", "num"), (".", "num"), ("^", "nav"),
        ]
        for label, kind in specs:
            b = TuiButton(label, primary=(kind in ("nav", "eq")), small=True, parent=self)
            b.clicked.connect(lambda l=label: self._press(l))
            self.buttons[label] = (b, kind)
        # accept keyboard input when this tab is active (type instead of click)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def showEvent(self, e):
        super().showEvent(e)
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def mousePressEvent(self, e):
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        k, t = e.key(), e.text()
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._press("="); e.accept(); return
        if k == Qt.Key.Key_Backspace:
            self._press("BS"); e.accept(); return
        if k in (Qt.Key.Key_Escape, Qt.Key.Key_Delete):
            self._press("C"); e.accept(); return
        if t == "=":
            self._press("="); e.accept(); return
        if t in "0123456789.+-*/^":
            self._press(t); e.accept(); return
        if t in ("x", "X"):
            self._press("*"); e.accept(); return
        super().keyPressEvent(e)

    def resizeEvent(self, _):
        w, H = self.width(), self.height()
        disp_h = 34
        self._disp_rect = QRect(0, 2, w, disp_h)
        gy = disp_h + 8
        gh = H - gy - 2
        cols, rows = 4, 5
        gap = 5
        bw = (w - gap * (cols - 1)) / cols
        bh = (gh - gap * (rows - 1)) / rows

        def place(label, col, row, cspan=1, rspan=1):
            b = self.buttons[label][0]
            x = col * (bw + gap)
            y = gy + row * (bh + gap)
            b.setGeometry(int(x), int(y),
                          int(bw * cspan + gap * (cspan - 1)),
                          int(bh * rspan + gap * (rspan - 1)))

        place("C", 0, 0); place("BS", 1, 0); place("/", 2, 0); place("*", 3, 0)
        place("7", 0, 1); place("8", 1, 1); place("9", 2, 1); place("-", 3, 1)
        place("4", 0, 2); place("5", 1, 2); place("6", 2, 2); place("+", 3, 2)
        place("1", 0, 3); place("2", 1, 3); place("3", 2, 3)
        place("=", 3, 3, 1, 2)                 # tall equals
        place("0", 0, 4); place(".", 1, 4); place("^", 2, 4)

    def _press(self, label):
        if label == "C":
            self._expr = ""; self._display = "0"
        elif label == "BS":
            self._expr = self._expr[:-1]
            self._display = self._expr or "0"
        elif label == "=":
            try:
                val = safe_eval(self._expr)
                self._display = self._fmt_result(val)
                self._expr = self._display
            except ZeroDivisionError:
                self._display = "DIV/0"; self._expr = ""
            except Exception:
                self._display = "ERR"; self._expr = ""
        else:
            if self._display in ("ERR", "DIV/0"):
                self._expr = ""
            self._expr += label
            self._display = self._expr
        self.update()

    @staticmethod
    def _fmt_result(val):
        """Format an evaluated result compactly: plain integers when whole,
        trimmed decimals otherwise, and scientific notation for values too big
        or too small to read -- so the display never turns into a giant string."""
        if isinstance(val, float):
            if val == int(val) and abs(val) < 1e16:
                val = int(val)
            elif val != 0 and (abs(val) >= 1e12 or abs(val) < 1e-6):
                return f"{val:.6g}"                 # e.g. 1.23457e+15
            else:
                return f"{val:.10g}"                # trims trailing zeros
        return str(val)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self._disp_rect).adjusted(1, 1, -1, -1)
        p.setPen(QPen(INK, 2)); p.setBrush(QBrush(BG))
        p.drawRoundedRect(r, 4, 4)
        # keep the number inside the box: shrink the font to fit, and clip as a
        # hard guard so a long value can never spill past the display edges.
        pad = 8
        avail = r.width() - 2 * pad
        txt = self._display
        size = 20
        f = mono(size, bold=True, display=True)
        fm = QFontMetrics(f)
        while fm.horizontalAdvance(txt) > avail and size > 9:
            size -= 1
            f = mono(size, bold=True, display=True)
            fm = QFontMetrics(f)
        p.save()
        clip = QPainterPath(); clip.addRoundedRect(r, 4, 4)
        p.setClipPath(clip)
        heavy_text(p, r.right() - pad - fm.horizontalAdvance(txt),
                   r.center().y() + fm.ascent() / 2 - fm.descent() / 2, txt, f, INK, 0.6)
        p.restore()
        p.end()


# =========================================================================== #
#  CalendarPanel  (Tab 5)                                                     #
# =========================================================================== #
class CalendarPanel(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        today = app_today()
        self._y, self._m = today.year, today.month
        self.btn_prev = TuiButton("<", primary=False, small=True, parent=self)
        self.btn_next = TuiButton(">", primary=False, small=True, parent=self)
        self.btn_prev.clicked.connect(lambda: self._shift(-1))
        self.btn_next.clicked.connect(lambda: self._shift(1))

    def resizeEvent(self, _):
        w = self.width()
        self.btn_prev.setGeometry(w - 58, 2, 26, 20)
        self.btn_next.setGeometry(w - 30, 2, 26, 20)

    def _shift(self, d):
        m = self._m + d
        self._y += (m - 1) // 12
        self._m = (m - 1) % 12 + 1
        self.update()

    def _jump_today(self):
        t = app_today()
        self._y, self._m = t.year, t.month
        self.update()

    def _on_current_month(self):
        t = app_today()
        return (self._y, self._m) == (t.year, t.month)

    def mousePressEvent(self, e):
        # click the month title to jump back to the current month
        if (e.button() == Qt.MouseButton.LeftButton
                and QRect(0, 0, self.width() - 64, 24).contains(e.position().toPoint())):
            self._jump_today(); e.accept()
        else:
            super().mousePressEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, H = self.width(), self.height()
        title = f"{calendar.month_abbr[self._m].upper()} {self._y}"
        # navy (and a • hint) when you've navigated away -> click title = today
        cur = self._on_current_month()
        heavy_text(p, 2, 18, title, mono(16, bold=True, display=True),
                   INK if cur else NAVY, 0.6)
        if not cur:
            tw = QFontMetrics(mono(16, bold=True, display=True)).horizontalAdvance(title)
            draw_label(p, QRect(int(tw) + 8, 2, 80, 16), "• TODAY",
                       mono(8, bold=True), NAVY, Qt.AlignmentFlag.AlignLeft
                       | Qt.AlignmentFlag.AlignVCenter, 0.2)

        top = 30
        cols = 7
        cw = w / cols
        # weekday header (Mon..Sun)
        hf = mono(10, bold=True)
        hdr = ["M", "T", "W", "T", "F", "S", "S"]
        for c, name in enumerate(hdr):
            draw_label(p, QRectF(c * cw, top, cw, 14), name, hf,
                       RED if c >= 5 else INK_SOFT, Qt.AlignmentFlag.AlignCenter)

        cal = calendar.Calendar(firstweekday=0)
        weeks = cal.monthdatescalendar(self._y, self._m)
        today = app_today()
        gy = top + 16
        rows = len(weeks)
        rh = (H - gy) / rows
        f = mono(12, bold=True)
        for rr, week in enumerate(weeks):
            for c, d in enumerate(week):
                cell = QRectF(c * cw, gy + rr * rh, cw, rh)
                if d == today:
                    box = cell.adjusted(cw * 0.14, rh * 0.08, -cw * 0.14, -rh * 0.08)
                    p.setPen(QPen(INK, 1.5)); p.setBrush(QBrush(GOLD))
                    p.drawRoundedRect(box, 3, 3)
                    col = INK
                elif d.month != self._m:
                    col = GREY
                elif c >= 5:
                    col = RED
                else:
                    col = INK
                fm = QFontMetrics(f)
                s = str(d.day)
                heavy_text(p, cell.center().x() - fm.horizontalAdvance(s) / 2,
                           cell.center().y() + fm.ascent() / 2 - fm.descent() / 2,
                           s, f, col, 0.4)
        p.end()


# =========================================================================== #
#  _CountdownBase  --  shared logic for Timer & Shutdown (click/scroll to set)#
# =========================================================================== #
class _CountdownBase(QWidget):
    IDLE, RUNNING, DONE = 0, 1, 2
    HOLD_DELAY = 320          # ms held before the value starts auto-repeating
    HOLD_FAST = 45           # fastest repeat interval it ramps down to

    def __init__(self, glyph, title, tag, parent=None):
        super().__init__(parent)
        self.header = PanelHeader(glyph, title, tag, self)
        self._state = self.IDLE
        self._default_total_ms = 5 * 60 * 1000
        self._total_ms = self._default_total_ms
        self._clock = QElapsedTimer()
        self._flash_on = False
        self.btn_start = TuiButton("START", primary=True, parent=self)
        self.btn_reset = TuiButton("RESET", primary=False, parent=self)
        self.btn_start.clicked.connect(self._toggle)
        self.btn_reset.clicked.connect(self._reset)
        self._ui = QTimer(self); self._ui.timeout.connect(self._on_ui); self._ui.setInterval(40)
        self._flash = QTimer(self); self._flash.timeout.connect(self._toggle_flash)

        # --- press-and-hold auto-repeat for the invisible set-buttons -------
        self._hold_unit = 1000
        self._hold_sign = 0
        self._hold_region = None          # 'h' | 'm' | 's' while adjusting
        self._hold_count = 0
        self._hold_timer = QTimer(self)
        self._hold_timer.timeout.connect(self._on_hold)
        self._hold_pulse = 0.0            # pulsing glow over the active group
        self._pulse_anim = QPropertyAnimation(self, b"holdpulse", self)
        self._pulse_anim.setDuration(520)
        self._pulse_anim.setStartValue(0.35)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._pulse_anim.setLoopCount(-1)

    # -- pulsing-highlight animation property ------------------------------ #
    def get_holdpulse(self):
        return self._hold_pulse

    def set_holdpulse(self, v):
        self._hold_pulse = v
        self.update()

    holdpulse = pyqtProperty(float, fget=get_holdpulse, fset=set_holdpulse)

    # -- geometry of the three digit groups (for click/scroll editing) ----- #
    def _group_at(self, x):
        w = self.width()
        if x < w * 0.36:
            return 3600_000          # hours
        if x < w * 0.64:
            return 60_000            # minutes
        return 1000                  # seconds

    def wheelEvent(self, e):
        if self._state != self.IDLE:
            return
        unit = self._group_at(e.position().x())
        step = unit if unit != 1000 else 15_000
        self._adjust(step if e.angleDelta().y() > 0 else -step)

    def _base_step(self, unit):
        # per-tap granularity (seconds nudge by 15s, matching the scroll wheel)
        return unit if unit != 1000 else 15_000

    def mousePressEvent(self, e):
        # invisible set-buttons respond to the LEFT button only -- a right-click
        # must fall through so the overlay's context menu can open.
        if e.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(e)
        if self._state != self.IDLE:
            return super().mousePressEvent(e)
        # only the digits band is clickable -- keep a clear strip at the top
        # (so the window can be dragged from there) and at the bottom (hint +
        # checkbox + Start/Reset). Clicks outside the band fall through to drag.
        y = e.position().y()
        top_lim, bot_lim = 30, self.height() - 70
        if top_lim <= y <= bot_lim:
            unit = self._group_at(e.position().x())
            mid = (top_lim + bot_lim) / 2
            self._begin_hold(unit, 1 if y < mid else -1)
            e.accept()
        else:
            super().mousePressEvent(e)

    def _begin_hold(self, unit, sign):
        self._hold_unit = unit
        self._hold_sign = sign
        self._hold_region = ("h" if unit == 3600_000
                             else "m" if unit == 60_000 else "s")
        self._hold_count = 0
        self._adjust(sign * self._base_step(unit))     # immediate first step
        self._hold_timer.start(self.HOLD_DELAY)
        self._pulse_anim.stop()
        self._hold_pulse = 1.0
        self._pulse_anim.start()
        self.update()

    def _on_hold(self):
        if self._state != self.IDLE:                   # started/reset while held
            self._end_hold()
            return
        self._hold_count += 1
        r = self._hold_count
        # accelerate: larger jumps the longer the button is held
        mult = 1 if r < 6 else 2 if r < 14 else 4 if r < 26 else 8
        self._adjust(self._hold_sign * self._base_step(self._hold_unit) * mult)
        # ramp the repeat interval down for a smooth "spin up"
        self._hold_timer.setInterval(max(self.HOLD_FAST, 150 - r * 8))

    def _end_hold(self):
        if self._hold_region is not None:
            self._hold_timer.stop()
            self._pulse_anim.stop()
            self._hold_region = None
            self._hold_pulse = 0.0
            self.update()

    def mouseReleaseEvent(self, e):
        self._end_hold()
        super().mouseReleaseEvent(e)

    def leaveEvent(self, _):
        # stop repeating if the cursor slides off the widget while held
        self._end_hold()

    def _adjust(self, delta):
        self._total_ms = max(0, min(99 * 3600_000 + 59 * 60_000 + 59_000,
                                    self._total_ms + delta))
        self.update()

    def _remaining_ms(self):
        if self._state == self.RUNNING:
            return max(0, self._total_ms - self._clock.elapsed())
        return self._total_ms

    def _toggle(self):
        self._end_hold()
        if self._state == self.IDLE:
            if self._total_ms <= 0:
                return
            self._state = self.RUNNING
            self._clock.restart()
            self._prev_sec = math.ceil(self._total_ms / 1000)
            self._ui.start(); self.btn_start.set_text("PAUSE")
            self._on_start()
        elif self._state == self.RUNNING:
            self._total_ms = self._remaining_ms()
            self._state = self.IDLE
            self._ui.stop(); self.btn_start.set_text("START")
            self._on_pause()
        self.update()

    def _reset(self):
        self._end_hold()
        self._state = self.IDLE
        self._ui.stop(); self._flash.stop(); self._flash_on = False
        self._total_ms = self._default_total_ms
        self.btn_start.set_text("START")
        self._on_reset()
        self.update()

    def _on_ui(self):
        remaining = self._remaining_ms()
        cur = math.ceil(remaining / 1000)
        if cur != self._prev_sec:
            self._on_second(cur)
            self._prev_sec = cur
        if remaining <= 0:
            self._finish()
        self.update()

    def _finish(self):
        self._state = self.DONE
        self._ui.stop(); self.btn_start.set_text("START")
        self._flash.start(300)
        self._on_finish()

    def _toggle_flash(self):
        self._flash_on = not self._flash_on
        self.update()

    # hooks for subclasses
    def _on_start(self): pass
    def _on_pause(self): pass
    def _on_reset(self): pass
    def _on_second(self, cur): pass
    def _on_finish(self): pass

    def resizeEvent(self, _):
        w = self.width()
        self.header.setGeometry(0, 0, w, 18)
        by = self.height() - 34
        gap = 8
        bw = (w - gap) / 2
        self.btn_start.setGeometry(0, by, int(bw), 32)
        self.btn_reset.setGeometry(int(bw + gap), by, int(bw), 32)

    def _draw_number(self, p, done_text):
        remaining = self._remaining_ms()
        total_s = remaining // 1000
        hh = f"{total_s // 3600:02d}"
        mm = f"{(total_s % 3600) // 60:02d}"
        ss = f"{total_s % 60:02d}"
        flash = self._state == self.DONE and self._flash_on
        if flash:
            p.setBrush(QBrush(RED)); p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(2, 20, self.width() - 4, self.height() - 74), 6, 6)
        region_top, region_bot = 22, self.height() - 68
        cy = (region_top + region_bot) / 2
        # pulsing highlight over the digit group currently being held/adjusted
        if self._hold_region is not None and not flash:
            bx0, bx1 = ({"h": (0.02, 0.34), "m": (0.36, 0.64),
                         "s": (0.66, 0.98)})[self._hold_region]
            band = QRectF(self.width() * bx0, region_top,
                          self.width() * (bx1 - bx0), region_bot - region_top)
            glow = QColor(GOLD); glow.setAlpha(int(28 + 46 * self._hold_pulse))
            p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(glow))
            p.drawRoundedRect(band, 6, 6)
        num_col = CREAM_TXT if flash else INK
        sec_col = CREAM_TXT if flash else RED
        col_col = CREAM_TXT if flash else RED
        draw_hms(p, self.width(), cy, [(hh, num_col), (mm, num_col), (ss, sec_col)],
                 mono(42, bold=True, display=True), col_col)
        if self._state == self.IDLE:
            draw_label(p, QRect(0, self.height() - 68, self.width(), 14),
                       "scroll / click digits to set", mono(8, bold=True),
                       INK_SOFT, Qt.AlignmentFlag.AlignCenter, 0.2)
        elif self._state == self.DONE and done_text:
            draw_label(p, QRect(0, self.height() - 68, self.width(), 16),
                       done_text, mono(12, bold=True),
                       INK if not flash else CREAM_TXT, Qt.AlignmentFlag.AlignCenter)


# =========================================================================== #
#  TimerPanel  (Tab 6)                                                        #
# =========================================================================== #
class TimerPanel(_CountdownBase):
    def __init__(self, tick_sound, siren_sound=None, parent=None):
        super().__init__("timer", "TIMER", "№6", parent)
        self._sound = tick_sound
        self._siren = siren_sound
        self.chk_tick = TuiCheckbox("PLAY TICK", checked=False, parent=self)
        self.chk_tick.toggled.connect(self._on_tick_toggle)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.chk_tick.setGeometry(2, self.height() - 52, self.width(), 16)

    def _on_tick_toggle(self, checked):
        if not checked:
            self._sound.stop()

    def apply_options(self, preset_min=5, tick_default=False):
        self._default_total_ms = max(0, int(preset_min)) * 60 * 1000
        if self._state == self.IDLE:
            self._total_ms = self._default_total_ms
        self.chk_tick.set_checked(bool(tick_default))
        self.update()

    def _on_second(self, cur):
        if cur >= 0 and self.chk_tick.is_checked():
            self._sound.tick()

    def _on_pause(self):
        self._sound.stop()

    def _on_reset(self):
        self._sound.stop()
        if self._siren:
            self._siren.stop()               # silence the siren on reset

    def _on_finish(self):
        self._sound.stop()                   # stop the per-second ticking
        if self._siren:
            self._siren.play_once()          # siren plays exactly once

    def paintEvent(self, _):
        p = QPainter(self)
        # hide the "scroll to set" hint line when the checkbox occupies that row
        self._draw_number(p, "TIME'S UP")
        p.end()


# =========================================================================== #
#  ShutdownPanel  (Tab 7)                                                     #
# =========================================================================== #
class ShutdownPanel(_CountdownBase):
    GRACE = 60          # seconds of cancelable warning before power-off

    def __init__(self, parent=None):
        super().__init__("shutdown", "SHUTDOWN", "№7", parent)
        self._total_ms = 30 * 60 * 1000          # default 30 min
        self._armed = False
        self.btn_cancel = TuiButton("CANCEL SHUTDOWN", danger=True, parent=self)
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_cancel.hide()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.btn_cancel.setGeometry(0, self.height() - 34, self.width(), 32)

    def _finish(self):
        super()._finish()

    def _on_finish(self):
        # Schedule a real, cancelable shutdown (Windows or Linux).
        self._armed = True
        self.btn_start.hide(); self.btn_reset.hide(); self.btn_cancel.show()
        try:
            if _IS_WINDOWS:
                subprocess.run(["shutdown", "/s", "/t", str(self.GRACE),
                                "/c", "TUI-CLOCK shutdown timer elapsed"],
                               check=False, creationflags=0x08000000)
            else:                                           # Linux: 1-minute grace
                subprocess.run(["shutdown", "-h", "+1",
                                "TUI-CLOCK shutdown timer elapsed"], check=False)
            print(f"[TUI-CLOCK] shutdown scheduled (press CANCEL to abort).")
        except Exception as exc:                            # pragma: no cover
            print(f"[TUI-CLOCK] warning: could not schedule shutdown ({exc}).")

    def _cancel(self):
        self._armed = False
        try:
            if _IS_WINDOWS:
                subprocess.run(["shutdown", "/a"], check=False,
                               creationflags=0x08000000)
            else:
                subprocess.run(["shutdown", "-c"], check=False)
            print("[TUI-CLOCK] shutdown aborted.")
        except Exception:
            pass
        self._flash.stop(); self._flash_on = False
        self.btn_cancel.hide(); self.btn_start.show(); self.btn_reset.show()
        self._state = self.IDLE
        self._total_ms = 30 * 60 * 1000
        self.btn_start.set_text("START")
        self.update()

    def _reset(self):
        if self._armed:
            self._cancel()
            return
        super()._reset()
        self._total_ms = 30 * 60 * 1000

    def paintEvent(self, _):
        p = QPainter(self)
        self._draw_number(p, "SHUTTING DOWN!")
        p.end()


# =========================================================================== #
#  FindTrackModal  --  gold source picker overlay on the Radio tab            #
# =========================================================================== #
class FindTrackModal(QWidget):
    SOURCES = {
        "YANDEX": "https://music.yandex.com/",
        "SPOTIFY": "https://open.spotify.com/search",
        "APPLE": "https://music.apple.com/",
        "YOUTUBE": "https://music.youtube.com/",
        "SOUNDCLOUD": "https://soundcloud.com/",
        "DEEZER": "https://www.deezer.com/",
    }

    def __init__(self, radio, parent=None):
        super().__init__(parent)
        self._radio = radio
        self.btn_close = TuiButton("X", primary=False, small=True, parent=self)
        self.btn_close.clicked.connect(self.hide)
        self.src_buttons = {}
        for name in self.SOURCES:
            b = TuiButton(name, primary=False, small=True, parent=self)
            b.clicked.connect(lambda n=name: self._pick(n))
            self.src_buttons[name] = b
        self.btn_local = TuiButton("LOAD LOCAL FOLDER", primary=True, parent=self)
        self.btn_local.clicked.connect(self._pick_local)
        self.hide()

    def _pick(self, name):
        try:
            webbrowser.open(self.SOURCES[name])
        except Exception:
            pass
        self.hide()

    def _pick_local(self):
        self.hide()
        self._radio.load_local_folder()

    def resizeEvent(self, _):
        w, H = self.width(), self.height()
        self.btn_close.setGeometry(w - 26, 6, 20, 18)
        names = list(self.SOURCES)
        gy = 34
        gap = 6
        bw = (w - 20 - gap) / 2
        bh = 24
        for i, name in enumerate(names):
            r, c = divmod(i, 2)
            self.src_buttons[name].setGeometry(int(10 + c * (bw + gap)),
                                               int(gy + r * (bh + gap)),
                                               int(bw), bh)
        self.btn_local.setGeometry(10, H - 34, w - 20, 28)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(QPen(INK, 2)); p.setBrush(QBrush(GOLD))
        p.drawRoundedRect(r, 6, 6)
        heavy_text(p, 10, 22, "FIND TRACK", mono(15, bold=True, display=True), INK, 0.6)
        p.end()


# =========================================================================== #
#  MiniIconButton  --  compact icon button/toggle for the media controls      #
# =========================================================================== #
class MiniIconButton(QWidget):
    clicked = pyqtSignal()

    def __init__(self, kind, primary=False, parent=None):
        super().__init__(parent)
        self._kind = kind
        self._primary = primary
        self._active = False
        self._level = 3                  # speaker wave count (0..3)
        self._hover = 0.0
        self._pressed = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._anim = QPropertyAnimation(self, b"hover", self)
        self._anim.setDuration(120)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)

    def get_hover(self):
        return self._hover

    def set_hover(self, v):
        self._hover = v; self.update()

    hover = pyqtProperty(float, fget=get_hover, fset=set_hover)

    def set_kind(self, k):
        self._kind = k; self.update()

    def set_active(self, a):
        self._active = a; self.update()

    def set_level(self, lvl):
        lvl = max(0, min(3, int(lvl)))
        if lvl != self._level:
            self._level = lvl; self.update()

    def enterEvent(self, _):
        self._anim.stop(); self._anim.setStartValue(self._hover)
        self._anim.setEndValue(1.0); self._anim.start()

    def leaveEvent(self, _):
        self._anim.stop(); self._anim.setStartValue(self._hover)
        self._anim.setEndValue(0.0); self._anim.start()

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._pressed = True; self.update(); e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self._pressed:
            self._pressed = False; self.update()
            if self.rect().contains(e.position().toPoint()):
                self.clicked.emit()
            e.accept()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        face = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        if self._pressed:
            face.translate(0, 1)
        if self._primary:
            fill, fg = lerp_color(NAVY, NAVY_HI, self._hover), CREAM_TXT
        elif self._active:
            fill, fg = GOLD, INK
        else:
            fill = lerp_color(BG, GOLD, self._hover * 0.30); fg = INK
        p.setPen(QPen(INK, 1.8)); p.setBrush(QBrush(fill))
        p.drawRoundedRect(face, 5, 5)
        self._paint_icon(p, face.center().x(), face.center().y(), fg)
        p.end()

    def _paint_icon(self, p, cx, cy, col):
        pen = QPen(col, 1.7)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen); p.setBrush(QBrush(col))
        k = self._kind
        if k == "play":
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(cx - 4, cy - 5), QPointF(cx + 5, cy),
                                     QPointF(cx - 4, cy + 5)]))
        elif k == "pause":
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(cx - 4.5, cy - 5, 3, 10), 1, 1)
            p.drawRoundedRect(QRectF(cx + 1.5, cy - 5, 3, 10), 1, 1)
        elif k == "prev":
            p.setPen(QPen(col, 2)); p.drawLine(QPointF(cx - 5, cy - 5), QPointF(cx - 5, cy + 5))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(cx + 4, cy - 5), QPointF(cx - 3, cy),
                                     QPointF(cx + 4, cy + 5)]))
        elif k == "next":
            p.setPen(QPen(col, 2)); p.drawLine(QPointF(cx + 5, cy - 5), QPointF(cx + 5, cy + 5))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(cx - 4, cy - 5), QPointF(cx + 3, cy),
                                     QPointF(cx - 4, cy + 5)]))
        elif k == "shuffle":
            p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawLine(QPointF(cx - 6, cy - 3), QPointF(cx + 3, cy + 4))
            p.drawLine(QPointF(cx - 6, cy + 4), QPointF(cx + 3, cy - 3))
            p.setPen(Qt.PenStyle.NoPen)
            for yy in (cy - 3, cy + 4):
                p.drawPolygon(QPolygonF([QPointF(cx + 3, yy - 3), QPointF(cx + 6, yy),
                                         QPointF(cx + 3, yy + 3)]))
        elif k in ("repeat", "repeat1"):
            p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
            loop = QRectF(cx - 6, cy - 5, 12, 10)
            path = QPainterPath()
            path.moveTo(cx + 3, cy - 5); path.lineTo(cx - 3, cy - 5)
            path.arcTo(loop, 90, 180)
            path.lineTo(cx + 3, cy + 5)
            path.arcTo(loop, 270, 120)
            p.drawPath(path)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(cx + 1, cy - 7.5), QPointF(cx + 5, cy - 5),
                                     QPointF(cx + 1, cy - 2.5)]))
            if k == "repeat1":
                p.setPen(QPen(col, 1)); p.setFont(mono(7, bold=True))
                p.drawText(QRectF(cx - 3, cy - 3, 6, 7), Qt.AlignmentFlag.AlignCenter, "1")
        elif k == "autoplay":                 # infinity -> "keep playing"
            p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx - 3.2, cy), 3.0, 3.4)
            p.drawEllipse(QPointF(cx + 3.2, cy), 3.0, 3.4)
        elif k in ("speaker", "mute"):
            # solid speaker (no ring); nudged left so the waves/X fit the button
            ox = cx - 2.5
            p.setPen(Qt.PenStyle.NoPen)
            p.drawPolygon(QPolygonF([QPointF(ox - 6, cy - 2.5), QPointF(ox - 3, cy - 2.5),
                                     QPointF(ox, cy - 5.5), QPointF(ox, cy + 5.5),
                                     QPointF(ox - 3, cy + 2.5), QPointF(ox - 6, cy + 2.5)]))
            if k == "mute":
                xp = QPen(col, 1.9); xp.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(xp)
                p.drawLine(QPointF(ox + 2.5, cy - 3.2), QPointF(ox + 7, cy + 3.2))
                p.drawLine(QPointF(ox + 7, cy - 3.2), QPointF(ox + 2.5, cy + 3.2))
            else:
                wpen = QPen(col, 1.4); wpen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(wpen); p.setBrush(Qt.BrushStyle.NoBrush)
                waves = [(QRectF(ox + 1, cy - 2.8, 3.2, 5.6), 1),
                         (QRectF(ox + 2.2, cy - 4.6, 4.6, 9.2), 2),
                         (QRectF(ox + 3.4, cy - 6.4, 6.0, 12.8), 3)]
                for rc, need in waves:
                    if self._level >= need:
                        p.drawArc(rc, -52 * 16, 104 * 16)


# =========================================================================== #
#  TrackListPopup  --  themed, scrollable local-track picker (Radio tab)      #
# =========================================================================== #
def draw_search_icon(p, cx, cy, col, r=4.2, w=1.7):
    """A little magnifying-glass glyph (lens up-left, handle to lower-right),
    drawn in the same rounded-stroke style as the rest of the widget's icons."""
    pen = QPen(col, w)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
    lens = QPointF(cx - r * 0.4, cy - r * 0.4)
    p.drawEllipse(lens, r, r)
    a = QPointF(lens.x() + r * 0.72, lens.y() + r * 0.72)
    p.drawLine(a, QPointF(cx + r * 1.35, cy + r * 1.35))


class TrackListPopup(QWidget):
    """A little dropdown list that appears under the local track name. The first
    row is a live keyword search; the rest scrolls with the wheel (or a drag on
    its scrollbar), highlights the current + hovered row, and emits `picked`
    (with the track's index into the full playlist) when a row is clicked.
    Painted from the live palette so it matches whatever theme is active."""
    picked = pyqtSignal(int)
    ROW_H = 20
    PAD = 4
    SEARCH_H = 26

    def __init__(self, parent=None):
        super().__init__(parent)
        self._all = []            # [(orig_index, name), ...] -- full playlist
        self._items = []          # filtered view of _all
        self._current = 0         # orig index of the playing track
        self._hover = -1
        self._scroll = 0.0
        self._drag_bar = False
        self._query = ""
        self._caret_on = True
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._caret = QTimer(self)
        self._caret.setInterval(530)
        self._caret.timeout.connect(self._blink)
        self.hide()

    def _blink(self):
        self._caret_on = not self._caret_on
        self.update()

    # -- data / geometry --------------------------------------------------- #
    def set_items(self, names, current):
        self._all = list(enumerate(names))
        self._current = current
        self._query = ""
        self._apply_filter()
        self._scroll = 0.0
        # open scrolled so the current track is in view
        row = next((r for r, (i, _) in enumerate(self._items) if i == current), 0)
        self._scroll = max(0.0, min(self._max_scroll(),
                                    row * self.ROW_H - self._view_h() / 2))
        self._caret_on = True
        self._caret.start()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self.update()

    def _apply_filter(self):
        q = self._query.strip().lower()
        self._items = ([(i, n) for (i, n) in self._all if q in n.lower()]
                       if q else list(self._all))
        self._hover = -1
        self._clamp()

    def _view_top(self):
        return self.PAD + self.SEARCH_H

    def _content_h(self):
        return self.ROW_H * len(self._items)

    def _view_h(self):
        return max(1, self.height() - self._view_top() - self.PAD)

    def _max_scroll(self):
        return max(0.0, self._content_h() - self._view_h())

    def _clamp(self):
        self._scroll = max(0.0, min(self._max_scroll(), self._scroll))

    def _row_at(self, y):
        if y < self._view_top():
            return -1
        idx = int((y - self._view_top() + self._scroll) // self.ROW_H)
        return idx if 0 <= idx < len(self._items) else -1

    # -- keyboard search --------------------------------------------------- #
    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Escape:
            if self._query:
                self._query = ""; self._apply_filter()
            else:
                self.hide()
            self.update(); e.accept(); return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self._items:
                self.picked.emit(self._items[0][0])
            e.accept(); return
        if k == Qt.Key.Key_Backspace:
            if self._query:
                self._query = self._query[:-1]; self._apply_filter(); self.update()
            e.accept(); return
        if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            self._scroll += self.ROW_H * (1 if k == Qt.Key.Key_Down else -1)
            self._clamp(); self.update(); e.accept(); return
        t = e.text()
        if t and t.isprintable() and len(self._query) < 40:
            self._query += t; self._apply_filter(); self.update(); e.accept(); return
        super().keyPressEvent(e)

    # -- interaction ------------------------------------------------------- #
    def wheelEvent(self, e):
        self._scroll -= (1 if e.angleDelta().y() > 0 else -1) * self.ROW_H
        self._clamp(); self.update(); e.accept()

    def mouseMoveEvent(self, e):
        if self._drag_bar:
            self._scroll_from_bar(e.position().y()); e.accept(); return
        h = self._row_at(e.position().y())
        if h != self._hover:
            self._hover = h; self.update()

    def leaveEvent(self, _):
        if self._hover != -1:
            self._hover = -1; self.update()

    def hideEvent(self, e):
        self._caret.stop()
        super().hideEvent(e)

    def _bar_rect(self):
        if self._max_scroll() <= 0:
            return None
        vt, vh = self._view_top(), self._view_h()
        th = max(20.0, vh * vh / self._content_h())
        ty = vt + (vh - th) * (self._scroll / self._max_scroll())
        return QRectF(self.width() - self.PAD - 4, ty, 4, th)

    def _scroll_from_bar(self, y):
        vt, vh = self._view_top(), self._view_h()
        bar = self._bar_rect()
        th = bar.height() if bar else 20.0
        frac = (y - vt - th / 2) / max(1.0, vh - th)
        self._scroll = max(0.0, min(1.0, frac)) * self._max_scroll()
        self.update()

    def mousePressEvent(self, e):
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        if e.position().y() < self._view_top():
            e.accept(); return                       # clicked the search field
        bar = self._bar_rect()
        if bar and e.position().x() >= bar.left() - 3:
            self._drag_bar = True
            self._scroll_from_bar(e.position().y()); e.accept(); return
        idx = self._row_at(e.position().y())
        if idx >= 0:
            self.picked.emit(self._items[idx][0])
        e.accept()

    def mouseReleaseEvent(self, e):
        self._drag_bar = False; e.accept()

    # -- paint ------------------------------------------------------------- #
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        # soft shadow, then the themed panel
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QColor(0, 0, 0, 55))
        p.drawRoundedRect(r.adjusted(-1, 1, 1, 2), 7, 7)
        p.setPen(QPen(INK, 2)); p.setBrush(QBrush(BG))
        p.drawRoundedRect(r, 6, 6)

        # ---- search field (first row) --------------------------------------
        sf = QRectF(self.PAD + 1, self.PAD + 1,
                    self.width() - 2 * self.PAD - 2, self.SEARCH_H - 3)
        p.setPen(QPen(INK, 1.4)); p.setBrush(QBrush(lerp_color(BG, INK, 0.06)))
        p.drawRoundedRect(sf, 5, 5)
        focused = self.hasFocus()
        draw_search_icon(p, sf.left() + 11, sf.center().y(),
                         INK if focused else INK_SOFT)
        tf = mono(11, bold=True)
        tx = sf.left() + 22
        text_area = QRectF(tx, sf.top(), sf.right() - tx - 34, sf.height())
        if self._query:
            draw_label(p, text_area, self._query.upper(), tf, INK,
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, 0.3)
        else:
            draw_label(p, text_area, "SEARCH SONGS", tf, INK_SOFT,
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, 0.0)
        if focused and self._caret_on:
            cw = QFontMetrics(tf).horizontalAdvance(self._query.upper()) if self._query else 0
            cx = tx + cw + 1
            p.setPen(QPen(INK, 1.4))
            p.drawLine(QPointF(cx, sf.center().y() - 6), QPointF(cx, sf.center().y() + 6))
        # result count (n / total) pinned right when searching
        if self._query:
            draw_label(p, QRectF(sf.right() - 34, sf.top(), 30, sf.height()),
                       f"{len(self._items)}/{len(self._all)}", mono(8, bold=True),
                       INK_SOFT, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        # ---- track rows ----------------------------------------------------
        view = QRectF(self.PAD, self._view_top(),
                      self.width() - 2 * self.PAD, self._view_h())
        p.save()
        clip = QPainterPath(); clip.addRoundedRect(view, 4, 4)
        p.setClipPath(clip)
        f = mono(11, bold=True)
        y0 = self._view_top() - self._scroll
        if not self._items:
            draw_label(p, view, "NO MATCHES", mono(10, bold=True), INK_SOFT,
                       Qt.AlignmentFlag.AlignCenter, 0.2)
        for row_i, (orig, name) in enumerate(self._items):
            ry = y0 + row_i * self.ROW_H
            if ry + self.ROW_H < view.top() or ry > view.bottom():
                continue
            row = QRectF(self.PAD, ry, view.width(), self.ROW_H)
            if orig == self._current:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(NAVY))
                p.drawRoundedRect(row.adjusted(1, 1, -1, -1), 4, 4)
                col = CREAM_TXT
            elif row_i == self._hover:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(lerp_color(BG, GOLD, 0.32)))
                p.drawRoundedRect(row.adjusted(1, 1, -1, -1), 4, 4)
                col = INK
            else:
                col = INK
            # a little ► marker on the current row, otherwise plain text
            tx = 9
            if orig == self._current:
                p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(CREAM_TXT))
                cy = row.center().y()
                p.drawPolygon(QPolygonF([QPointF(row.left() + 6, cy - 3),
                                         QPointF(row.left() + 10, cy),
                                         QPointF(row.left() + 6, cy + 3)]))
                tx = 16
            draw_label(p, row.adjusted(tx, 0, -8, 0), name, f, col,
                       Qt.AlignmentFlag.AlignLeft, 0.3)
        p.restore()

        bar = self._bar_rect()
        if bar is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(lerp_color(BG, INK, 0.10)))
            track = QRectF(bar.left(), self._view_top(), bar.width(), self._view_h())
            p.drawRoundedRect(track, 2, 2)
            p.setBrush(QBrush(lerp_color(INK, BG, 0.25)))
            p.drawRoundedRect(bar, 2, 2)
        p.end()


# =========================================================================== #
#  RadioPanel  (Tab 2)                                                        #
# =========================================================================== #
class RadioPanel(QWidget):
    # reliable public streams (SomaFM) -- direct MP3, no auth
    STATIONS = [
        ("GROOVE SALAD", "AMBIENT",  "https://ice1.somafm.com/groovesalad-128-mp3"),
        ("LUSH",         "VOCAL",    "https://ice1.somafm.com/lush-128-mp3"),
        ("DRONE ZONE",   "AMBIENT",  "https://ice1.somafm.com/dronezone-128-mp3"),
        ("BEAT BLENDER", "DEEP HSE", "https://ice1.somafm.com/beatblender-128-mp3"),
        ("FLUID",        "CHILL",    "https://ice1.somafm.com/fluid-128-mp3"),
    ]

    def __init__(self, music: MusicPlayer, parent=None):
        super().__init__(parent)
        self.header = PanelHeader("radio", "RADIO STREAMS", "№2", self)
        self._music = music
        self._idx = 0
        self._local = []          # local file playlist (when loaded)
        self._local_mode = False
        self._eq = [0.0 for _ in range(11)]          # current bar heights (0..1)
        self._eq_target = [random.random() for _ in range(11)]

        self._muted = False
        self._pre_mute = 0.55
        self._loaded_key = None          # (local_mode, idx) currently loaded

        # transport
        self.btn_prev = MiniIconButton("prev", parent=self)
        self.btn_play = MiniIconButton("play", primary=True, parent=self)
        self.btn_next = MiniIconButton("next", parent=self)
        self.btn_prev.clicked.connect(lambda: self._change(-1))
        self.btn_next.clicked.connect(lambda: self._change(1))
        self.btn_play.clicked.connect(self._toggle_play)
        # mute (click the speaker) + search
        self.btn_mute = MiniIconButton("speaker", parent=self)
        self.btn_mute.clicked.connect(self._toggle_mute)
        self.btn_search = TuiButton("Q", primary=False, small=True, parent=self)
        self.btn_search.clicked.connect(self._open_find)

        self.slider = TuiSlider(0.55, self)
        self.slider.changed.connect(self._on_volume)
        self.btn_mute.set_level(self._vol_level(0.55))

        self.seek = SeekBar(self)
        self.seek.seek.connect(self._seek_to)
        self._dur_ms = 0
        self._pos_ms = 0
        if self._music.ok:
            try:
                self._music.player.positionChanged.connect(self._on_pos)
                self._music.player.durationChanged.connect(self._on_dur)
                self._music.player.mediaStatusChanged.connect(self._on_media_status)
            except Exception:
                pass

        self.modal = FindTrackModal(self, self)

        # dropdown list of local tracks (opened by clicking the track name)
        self.track_list = TrackListPopup(self)
        self.track_list.picked.connect(self._pick_local_index)

        # marquee scroll for a title that's too wide to fit (train back-and-forth)
        self._marquee_off = 0.0
        self._marquee_dir = 1
        self._marquee_wait = 20
        self._marquee_timer = QTimer(self)
        self._marquee_timer.setInterval(33)
        self._marquee_timer.timeout.connect(self._tick_marquee)

        self._eq_timer = QTimer(self)
        self._eq_timer.timeout.connect(self._animate_eq)
        self._eq_timer.setInterval(55)               # ~18 fps for smooth motion

    # -- seek / progress --------------------------------------------------- #
    def _refresh_live(self):
        # A local file is always a seekable track; only a station stream is
        # "LIVE". Classify by mode, NOT by duration -- on the macOS FFmpeg
        # backend a local file's duration can arrive late/at 0, which used to
        # make local tracks masquerade as live streams (LIVE bar, no seek).
        self.seek.set_live(self._music.playing and not self._local_mode)

    def _on_dur(self, ms):
        self._dur_ms = ms
        self._refresh_live()

    def _on_pos(self, ms):
        self._pos_ms = ms
        if self._dur_ms <= 0 and self._music.ok:     # duration came late? re-query
            try:
                self._dur_ms = self._music.player.duration()
            except Exception:
                pass
        if self._dur_ms > 0:
            self.seek.set_progress(ms / self._dur_ms)
        self.update()                       # redraw the elapsed-time label

    @staticmethod
    def _fmt(ms):
        s = max(0, ms) // 1000
        h = s // 3600
        return (f"{h}:{(s % 3600) // 60:02d}:{s % 60:02d}" if h
                else f"{s // 60}:{s % 60:02d}")

    def _seek_to(self, frac):
        if self._dur_ms > 0 and self._music.ok:
            try:
                self._music.player.setPosition(int(frac * self._dur_ms))
            except Exception:
                pass

    # -- data --------------------------------------------------------------- #
    def _current(self):
        if self._local_mode and self._local:
            # full name (no truncation) -- the title marquee-scrolls if too long
            name = os.path.splitext(os.path.basename(self._local[self._idx]))[0]
            return (name.upper(), "LOCAL", None)
        return self.STATIONS[self._idx % len(self.STATIONS)]

    def _change(self, d):
        self._hide_track_list()
        self._reset_marquee()
        n = len(self._local) if self._local_mode else len(self.STATIONS)
        if n == 0:
            return
        self._idx = (self._idx + d) % n
        if self._music.playing:
            self._start_current()
        self.update()

    def _start_current(self):
        if self._local_mode and self._local:
            self._music.play_file(self._local[self._idx])
        else:
            self._music.play_url(self.STATIONS[self._idx][2])
        self._loaded_key = (self._local_mode, self._idx)
        self._dur_ms = 0                     # reset until the new track reports it
        self._refresh_live()

    def _toggle_play(self):
        self._hide_track_list()
        if self._music.playing:
            self._music.toggle()                # pause -- keeps the position
            self.btn_play.set_kind("play")
            self.seek.set_live(False)
        else:
            if self._music.has_source and self._loaded_key == (self._local_mode, self._idx):
                self._music.resume()            # resume from where we left off
            else:
                self._start_current()           # first play / new selection
            self.btn_play.set_kind("pause")
            self._refresh_live()
        if not self._eq_timer.isActive():
            self._eq_timer.start()              # animate up, or decay to rest
        self.update()

    # -- volume / mute ----------------------------------------------------- #
    @staticmethod
    def _vol_level(v):
        return 3 if v > 0.66 else 2 if v > 0.33 else 1 if v > 0.04 else 0

    def set_default_volume(self, percent):
        self.slider.set_value(max(0.0, min(1.0, percent / 100.0)))

    def _on_volume(self, v):
        if self._muted:                         # any manual change unmutes
            self._muted = False
            self.btn_mute.set_kind("speaker")
            self.btn_mute.set_active(False)
        self.btn_mute.set_level(self._vol_level(v))
        self._music.set_volume(v)

    def _toggle_mute(self):
        self._muted = not self._muted
        if self._muted:
            self._pre_mute = self.slider.value()
            self._music.set_volume(0.0)
            self.btn_mute.set_kind("mute")
        else:
            self._music.set_volume(self._pre_mute)
            self.btn_mute.set_kind("speaker")
            self.btn_mute.set_level(self._vol_level(self._pre_mute))
        self.btn_mute.set_active(self._muted)

    def _on_media_status(self, status):
        """Auto-advance to the next track when one ends (local playlists)."""
        try:
            from PyQt6.QtMultimedia import QMediaPlayer
            if status != QMediaPlayer.MediaStatus.EndOfMedia:
                return
        except Exception:
            return
        n = len(self._local) if self._local_mode else len(self.STATIONS)
        if n > 1:
            self._idx = (self._idx + 1) % n
            self._start_current()

    def _open_find(self):
        m = self.modal
        m.setGeometry(6, 22, self.width() - 12, self.height() - 28)
        m.raise_(); m.show()

    def load_folder(self, folder, autoplay=False):
        """Scan `folder` for audio files and make it the active playlist.
        With autoplay it starts the first track; otherwise it just loads the
        list (used for the saved default folder on startup)."""
        if not folder or not os.path.isdir(folder):
            return False
        exts = (".mp3", ".wav", ".flac", ".m4a", ".ogg")
        try:
            files = [os.path.join(folder, f) for f in sorted(os.listdir(folder))
                     if f.lower().endswith(exts)]
        except Exception:
            return False
        if not files:
            return False
        self._local = files
        self._local_mode = True
        self._idx = 0
        self._reset_marquee()
        if autoplay:
            self._start_current()
            self.btn_play.set_kind("pause")
            self._eq_timer.start()
        self.update()
        return True

    def load_local_folder(self):
        # On macOS the widget runs as a Dock-less (accessory) app; bring it
        # forward first so the folder picker is focused and interactive.
        mac_activate_app()
        try:
            folder = QFileDialog.getExistingDirectory(self, "Choose a music folder")
        except Exception:
            folder = ""
        self.load_folder(folder, autoplay=True)

    # -- title layout / marquee ------------------------------------------- #
    def _title_layout(self):
        """Resolve the horizontal slots for the title row so the scrolling name,
        the ▾ picker chevron and the genre caption never overlap each other.
        Returns (name, genre, name_left, name_right, chevron_x, genre_left)."""
        name, genre, _ = self._current()
        gw = QFontMetrics(mono(9, bold=True)).horizontalAdvance(genre)
        gleft = self.width() - 30 - gw                 # genre pinned to the right
        has_chev = bool(self._local_mode and self._local)
        chev_x = (gleft - 16) if has_chev else gleft
        nleft = 2
        nright = (chev_x - 6) if has_chev else (gleft - 8)
        return name, genre, nleft, max(nleft + 10, nright), chev_x, gleft

    def _reset_marquee(self):
        self._marquee_off = 0.0
        self._marquee_dir = 1
        self._marquee_wait = 20

    def _tick_marquee(self):
        name, _, nleft, nright, _, _ = self._title_layout()
        tw = QFontMetrics(mono(15, bold=True, display=True)).horizontalAdvance(name)
        max_off = tw - (nright - nleft)
        if max_off <= 0:                               # fits -> nothing to scroll
            if self._marquee_off != 0.0:
                self._marquee_off = 0.0; self.update()
            return
        if self._marquee_wait > 0:                     # dwell at each end
            self._marquee_wait -= 1
            return
        self._marquee_off += self._marquee_dir * 1.3
        if self._marquee_off >= max_off:
            self._marquee_off = float(max_off)
            self._marquee_dir = -1; self._marquee_wait = 28
        elif self._marquee_off <= 0.0:
            self._marquee_off = 0.0
            self._marquee_dir = 1; self._marquee_wait = 28
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        self._reset_marquee()
        self._marquee_timer.start()

    def hideEvent(self, e):
        super().hideEvent(e)
        self._marquee_timer.stop()

    # -- local-track dropdown --------------------------------------------- #
    def _name_rect(self):
        """Clickable region around the (local) track title + its ▾ chevron."""
        gleft = self._title_layout()[5]
        return QRect(0, 26, max(20, int(gleft) - 4), 22)

    def _hide_track_list(self):
        if self.track_list.isVisible():
            self.track_list.hide()

    def _toggle_track_list(self):
        if self.track_list.isVisible():
            self.track_list.hide()
            return
        names = [os.path.splitext(os.path.basename(f))[0][:60].upper()
                 for f in self._local]
        if not names:
            return
        self.track_list.set_items(names, self._idx)
        x, y = 2, 48
        w = self.width() - 8
        avail = self.height() - y - 34            # keep clear of the transport row
        rows = min(len(names), 5)
        chrome = TrackListPopup.SEARCH_H + 2 * TrackListPopup.PAD
        h = min(avail, rows * TrackListPopup.ROW_H + chrome)
        self.track_list.setGeometry(x, y, w, max(chrome + TrackListPopup.ROW_H, h))
        self.track_list.raise_()
        self.track_list.show()

    def _pick_local_index(self, i):
        if not (0 <= i < len(self._local)):
            return
        self._local_mode = True
        self._idx = i
        self._reset_marquee()
        self._start_current()
        self.btn_play.set_kind("pause")
        if not self._eq_timer.isActive():
            self._eq_timer.start()
        self._hide_track_list()
        self.update()

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton:      # let right-click reach the menu
            return super().mousePressEvent(e)
        if (self._local_mode and self._local
                and self._name_rect().contains(e.position().toPoint())):
            self._toggle_track_list()
            e.accept()
        else:
            self._hide_track_list()
            super().mousePressEvent(e)

    def _animate_eq(self):
        if self._music.playing and not self._muted:      # muted -> bars fall still
            # ease each bar toward a target that occasionally changes -> smooth
            for i in range(len(self._eq)):
                if random.random() < 0.25:
                    self._eq_target[i] = random.uniform(0.18, 1.0)
                self._eq[i] += (self._eq_target[i] - self._eq[i]) * 0.30
        else:
            # smooth decay down to rest, then stop the timer (no snapping to 0)
            still = False
            for i in range(len(self._eq)):
                self._eq[i] *= 0.82
                if self._eq[i] > 0.015:
                    still = True
                else:
                    self._eq[i] = 0.0
            if not still:
                self._eq_timer.stop()
        self.seek.tick_phase()
        self.update()

    # -- layout ------------------------------------------------------------- #
    def resizeEvent(self, _):
        w, H = self.width(), self.height()
        self._hide_track_list()
        self.header.setGeometry(0, 0, w, 18)
        self.btn_search.setGeometry(w - 26, 26, 22, 18)
        self.seek.setGeometry(2, 56, w - 4, 14)          # progress under the title
        # transport (left) + mute/volume (right)
        by = H - 30
        self.btn_prev.setGeometry(6, by, 28, 26)
        self.btn_play.setGeometry(40, by, 32, 26)
        self.btn_next.setGeometry(78, by, 28, 26)
        self.btn_mute.setGeometry(w - 96, by, 26, 26)
        self.slider.setGeometry(w - 66, by + 4, 66, 18)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        name, genre, nleft, nright, chev_x, gleft = self._title_layout()
        nf = mono(15, bold=True, display=True)
        tw = QFontMetrics(nf).horizontalAdvance(name)
        avail = nright - nleft
        # title, clipped to its slot; scrolls "like a train" when it overflows
        p.save()
        p.setClipRect(QRectF(nleft, 24, avail, 24))
        x = nleft - (self._marquee_off if tw > avail else 0.0)
        heavy_text(p, x, 44, name, nf, NAVY, 0.6)
        p.restore()
        # ▾ / ▲ picker affordance (fixed slot, between the title and the genre)
        if self._local_mode and self._local:
            cx = chev_x
            pen = QPen(NAVY, 1.8); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen); p.setBrush(Qt.BrushStyle.NoBrush)
            if self.track_list.isVisible():          # ▲ when the list is open
                p.drawLine(QPointF(cx, 42), QPointF(cx + 4, 37))
                p.drawLine(QPointF(cx + 4, 37), QPointF(cx + 8, 42))
            else:                                    # ▾ when closed
                p.drawLine(QPointF(cx, 38), QPointF(cx + 4, 43))
                p.drawLine(QPointF(cx + 4, 43), QPointF(cx + 8, 38))
        # genre caption pinned to the right (no longer overlaps the title)
        draw_label(p, QRect(int(gleft), 30, self.width() - 28 - int(gleft), 14),
                   genre, mono(9, bold=True), INK_SOFT, Qt.AlignmentFlag.AlignRight)
        # elapsed (left) / total-or-LIVE (right) below the progress bar
        sb = self.seek.geometry()
        trow = QRect(2, sb.bottom() + 2, self.width() - 4, 13)
        tf = mono(9, bold=True)
        live = self._music.playing and self._dur_ms <= 0
        draw_label(p, trow, self._fmt(self._pos_ms), tf, INK_SOFT,
                   Qt.AlignmentFlag.AlignLeft)
        if self._dur_ms > 0:
            draw_label(p, trow, self._fmt(self._dur_ms), tf, INK_SOFT,
                       Qt.AlignmentFlag.AlignRight)
        elif live:
            draw_label(p, trow, "● LIVE", tf, RED, Qt.AlignmentFlag.AlignRight)
        # equalizer bars (red) -- sit above the volume slider, right side
        n = len(self._eq)
        bw = 4; gap = 2
        total = n * bw + (n - 1) * gap
        x0 = self.width() - total - 4
        base_y = self.height() - 34
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(RED))
        for i, v in enumerate(self._eq):
            h = 2 + v * 16          # follows the (decaying) value -> smooth fall
            p.drawRoundedRect(QRectF(x0 + i * (bw + gap), base_y - h, bw, h), 1, 1)
        p.end()


# =========================================================================== #
#  ThemeCard / ThemesPanel  (Tab 8)  --  live previews of every theme          #
# =========================================================================== #
class ThemeCard(QWidget):
    selected = pyqtSignal(int)

    def __init__(self, idx, parent=None):
        super().__init__(parent)
        self._idx = idx
        self._P = derive_palette(THEMES[idx])
        self._active = False
        self._hover = False
        self.setFixedSize(112, 54)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def set_active(self, a):
        if a != self._active:
            self._active = a; self.update()

    def enterEvent(self, _):
        self._hover = True; self.update()

    def leaveEvent(self, _):
        self._hover = False; self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self._idx); e.accept()

    def paintEvent(self, _):
        P = self._P
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        # showcase card: the theme's own background + border
        p.setPen(QPen(P.ink, 1.5)); p.setBrush(QBrush(P.bg))
        p.drawRoundedRect(r, 6, 6)
        # mini clock "12:34" in the theme's display face + red dot-colon
        bigf = QFont(P.time_family); bigf.setPixelSize(20); bigf.setWeight(P.time_weight)
        fm = QFontMetrics(bigf)
        base = r.top() + 22
        x = r.left() + 8
        x += heavy_text(p, x, base, "12", bigf, P.ink, 0.25)
        dot = 2.2
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(P.red))
        p.drawRoundedRect(QRectF(x + 1, base - 11, dot, dot), 1, 1)
        p.drawRoundedRect(QRectF(x + 1, base - 4, dot, dot), 1, 1)
        heavy_text(p, x + 6, base, "34", bigf, P.ink, 0.25)
        # swatch dots (secondary / alert / accent) top-right
        for i, c in enumerate((P.gold, P.red, P.navy)):
            p.setPen(QPen(P.ink, 1)); p.setBrush(QBrush(c))
            p.drawEllipse(QPointF(r.right() - 9 - i * 9, r.top() + 10), 3.4, 3.4)
        # theme name in the theme's label face
        nf = QFont(P.meta_family); nf.setPixelSize(11); nf.setWeight(P.meta_weight)
        draw_label(p, QRectF(r.left() + 7, r.bottom() - 17, r.width() - 12, 14),
                   THEMES[self._idx]["name"], nf, P.ink, Qt.AlignmentFlag.AlignLeft, 0.2)
        # selection / hover ring
        if self._active:
            p.setPen(QPen(P.gold, 3)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 5, 5)
        elif self._hover:
            p.setPen(QPen(P.ink, 2)); p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        p.end()


class ThemesPanel(QWidget):
    themeSelected = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.header = PanelHeader("themes", "THEMES", "№8", self)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setStyleSheet(
            "QScrollArea,QWidget{background:transparent;}"
            "QScrollBar:vertical{background:transparent;width:6px;margin:0;}"
            "QScrollBar::handle:vertical{background:rgba(0,0,0,80);border-radius:3px;min-height:20px;}"
            "QScrollBar::add-line,QScrollBar::sub-line{height:0;}")
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 2, 4, 2)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        self.cards = []
        for i in range(len(THEMES)):
            c = ThemeCard(i)
            c.selected.connect(self._pick)
            grid.addWidget(c, i // 2, i % 2)
            self.cards.append(c)
        self.scroll.setWidget(content)
        self.set_active(_theme_idx)

    def _pick(self, idx):
        self.set_active(idx)
        self.themeSelected.emit(idx)

    def set_active(self, idx):
        for i, c in enumerate(self.cards):
            c.set_active(i == idx)

    def resizeEvent(self, _):
        self.header.setGeometry(0, 0, self.width(), 18)
        self.scroll.setGeometry(0, 22, self.width(), self.height() - 22)


# =========================================================================== #
#  Sidebar  --  dark vertical navigation dock (7 tabs)                        #
# =========================================================================== #
class Sidebar(QWidget):
    tab_selected = pyqtSignal(int)

    KINDS = ("clock", "radio", "stopwatch", "calc", "calendar", "timer",
             "shutdown", "themes")

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedWidth(40)
        self.tabs = [SidebarButton(k, self) for k in self.KINDS]
        for i, b in enumerate(self.tabs):
            b.clicked.connect(lambda ix=i: self.tab_selected.emit(ix))
        self.set_active(0)

    def set_active(self, index):
        for i, b in enumerate(self.tabs):
            b.set_active(i == index)

    def resizeEvent(self, _):
        n = len(self.tabs)
        bh = self.tabs[0].height()
        gap = max(1, min(3, (self.height() - 8 - n * bh) // max(1, n - 1)))
        total = n * bh + (n - 1) * gap
        y = max(3, (self.height() - total) / 2)
        for b in self.tabs:
            b.move(0, int(y)); y += bh + gap

    def paintEvent(self, _):
        p = QPainter(self)
        p.setPen(QPen(QColor(255, 255, 255, 18), 1))
        p.drawLine(self.rect().left(), 4, self.rect().left(), self.height() - 4)
        p.end()


# =========================================================================== #
#  Card  --  dark frame + cream panel + paper grain                          #
# =========================================================================== #
class Card(QWidget):
    FRAME = 4
    SIDEBAR_W = 40

    def __init__(self, parent=None):
        super().__init__(parent)
        self.locked = False
        self._grain = None

    def cream_rect(self):
        r = QRectF(self.rect())
        return QRectF(self.FRAME, self.FRAME,
                      r.width() - self.SIDEBAR_W - self.FRAME,
                      r.height() - self.FRAME * 2)

    @staticmethod
    def _make_grain(w, h):
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        rnd = random.Random(1977)
        for _ in range(int(w * h * 0.07)):
            x, y = rnd.randrange(w), rnd.randrange(h)
            c = QColor(24, 22, 16) if rnd.random() < 0.6 else QColor(255, 250, 232)
            c.setAlpha(rnd.randint(5, 15))
            img.setPixelColor(x, y, c)
        return QPixmap.fromImage(img)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.PenStyle.NoPen); p.setBrush(QBrush(DARK))
        p.drawRoundedRect(r, 10, 10)
        cr = self.cream_rect()
        p.setPen(QPen(INK, 1)); p.setBrush(QBrush(BG))
        p.drawRoundedRect(cr, 6, 6)
        if self._grain is None or self._grain.width() != int(cr.width()):
            self._grain = self._make_grain(int(cr.width()), int(cr.height()))
        clip = QPainterPath(); clip.addRoundedRect(cr, 6, 6)
        p.save(); p.setClipPath(clip)
        p.drawPixmap(int(cr.left()), int(cr.top()), self._grain)
        p.restore()
        p.end()


# =========================================================================== #
#  DockHandle  --  the little gold tab shown when the widget is auto-hidden    #
# =========================================================================== #
class DockHandle(QWidget):
    """A small always-on-top gold tab (with a chevron) that peeks at the screen
    edge while the widget is hidden.  Hovering (or clicking) it reveals."""

    revealed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._edge = "right"

    def set_edge(self, edge):
        self._edge = edge
        if edge in ("left", "right"):
            self.setFixedSize(26, 58)
        else:
            self.setFixedSize(58, 26)
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        # match the overlay: transparent, no native shadow, status-level, stays
        # put across Spaces / app switches (no-op off macOS).
        if _IS_MAC and not getattr(self, "_mac_configured", False):
            self._mac_configured = True
            QTimer.singleShot(0, lambda: mac_configure_overlay(self))

    def enterEvent(self, _):
        self.revealed.emit()

    def mousePressEvent(self, e):
        self.revealed.emit(); e.accept()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        # soft shadow + gold tab
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 60))
        p.drawRoundedRect(r.adjusted(-1, 1, 1, 2), 7, 7)
        p.setPen(QPen(INK, 2))
        p.setBrush(QBrush(GOLD))
        p.drawRoundedRect(r, 6, 6)
        # chevron pointing toward where the widget will slide in from
        cx, cy = r.center().x(), r.center().y()
        pen = QPen(INK, 2.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        d = 5
        e = self._edge
        if e == "right":            # tab at right edge -> chevron points left
            p.drawLine(QPointF(cx + 3, cy - d), QPointF(cx - 3, cy))
            p.drawLine(QPointF(cx - 3, cy), QPointF(cx + 3, cy + d))
        elif e == "left":           # points right
            p.drawLine(QPointF(cx - 3, cy - d), QPointF(cx + 3, cy))
            p.drawLine(QPointF(cx + 3, cy), QPointF(cx - 3, cy + d))
        elif e == "top":            # points down
            p.drawLine(QPointF(cx - d, cy - 3), QPointF(cx, cy + 3))
            p.drawLine(QPointF(cx, cy + 3), QPointF(cx + d, cy - 3))
        else:                       # bottom -> points up
            p.drawLine(QPointF(cx - d, cy + 3), QPointF(cx, cy - 3))
            p.drawLine(QPointF(cx, cy - 3), QPointF(cx + d, cy + 3))
        p.end()


# =========================================================================== #
#  SlidingStackedWidget                                                       #
# =========================================================================== #
class SlidingStackedWidget(QStackedWidget):
    """A QStackedWidget that slides its pages vertically when the current page
    changes, matching taymio.app's reference transition.

    Selecting a tab *lower* in the list (a higher index) slides the pages up:
    the new page glides in from the bottom while the old one exits out the top.
    Selecting a tab *higher* in the list slides the other way. Child widgets are
    clipped to the stack's rectangle by Qt, so nothing spills over the frame.
    """

    def __init__(self, parent=None, duration=300,
                 easing=QEasingCurve.Type.OutCubic):
        super().__init__(parent)
        self._duration = duration
        self._easing = easing
        self._anim = None
        self._in_flight = None          # (outgoing_index, incoming_index)

    @property
    def target_index(self):
        """The page the stack shows, or is currently sliding toward."""
        return self._in_flight[1] if self._in_flight is not None \
            else self.currentIndex()

    def slide_to(self, index):
        """Animate to *index*. If a slide is already running it is settled
        instantly first, so rapid tab clicks stay responsive without piling up
        overlapping animations."""
        if self._anim is not None:      # a slide is mid-flight -> settle it now
            self._anim.stop()
            self._finalize()

        now = self.currentIndex()
        if index == now or not (0 <= index < self.count()):
            return

        cur = self.widget(now)
        nxt = self.widget(index)
        w, h = self.width(), self.height()

        # Down the list (index increases) -> incoming enters from below (+h).
        offset = h if index > now else -h

        # Park the incoming page just off-screen, full-size, ready to slide in.
        nxt.setGeometry(0, offset, w, h)
        nxt.show()
        nxt.raise_()

        group = QParallelAnimationGroup(self)
        for widget, start_y, end_y in ((cur, 0, -offset), (nxt, offset, 0)):
            a = QPropertyAnimation(widget, b"pos", group)
            a.setDuration(self._duration)
            a.setEasingCurve(self._easing)
            a.setStartValue(QPoint(0, start_y))
            a.setEndValue(QPoint(0, end_y))
            group.addAnimation(a)

        self._in_flight = (now, index)
        self._anim = group
        group.finished.connect(self._finalize)
        group.start()

    def _finalize(self):
        if self._in_flight is None:
            return
        now, index = self._in_flight
        self._in_flight = None
        self._anim = None
        # Make the target the real current page (hides the others) and put the
        # outgoing page back at the origin so the stack is normal afterwards.
        self.setCurrentIndex(index)
        self.widget(now).move(0, 0)


def make_app_icon(pal=None):
    """A small clock glyph in the current theme's colours, for the taskbar /
    title-bar / alt-tab -- so the app looks like a real desktop application."""
    pal = pal or derive_palette(THEMES[_theme_idx])
    pm = QPixmap(64, 64); pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(pal.ink, 3)); p.setBrush(QBrush(pal.bg))
    p.drawRoundedRect(QRectF(5, 5, 54, 54), 14, 14)
    c = QPointF(32, 32)
    p.setBrush(Qt.BrushStyle.NoBrush); p.setPen(QPen(pal.ink, 3))
    p.drawEllipse(c, 16, 16)
    pen = QPen(pal.navy, 4); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen); p.drawLine(c, QPointF(32, 21))          # minute hand
    pen = QPen(pal.red, 4); pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen); p.drawLine(c, QPointF(42, 35))          # hour hand
    p.end()
    return QIcon(pm)


# =========================================================================== #
#  StyledCheck  --  a themed checkbox that paints a real tick (not a black box)#
# =========================================================================== #
class StyledCheck(QCheckBox):
    def __init__(self, text="", palette_getter=None, parent=None):
        super().__init__(text, parent)
        self._pal_get = palette_getter or (lambda: derive_palette(THEMES[0]))
        self._hover = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(28)

    def hitButton(self, pos):                # whole widget toggles, not just box
        return self.rect().contains(pos)

    def enterEvent(self, _):
        self._hover = True; self.update()

    def leaveEvent(self, _):
        self._hover = False; self.update()

    def paintEvent(self, _):
        # mirrors the widget's own TuiCheckbox: red fill + cream tick, bold ink
        # outline, theme meta-font label.
        pal = self._pal_get()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        s = 18.0
        box = QRectF(1, (self.height() - s) / 2, s, s)
        p.setPen(QPen(pal.ink, 2))
        p.setBrush(QBrush(pal.red if self.isChecked() else pal.bg))
        p.drawRoundedRect(box, 4, 4)
        if self.isChecked():
            pen = QPen(pal.cream_txt, 2.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPolyline(QPolygonF([
                QPointF(box.left() + 4.0, box.center().y() + 0.5),
                QPointF(box.center().x() - 1.0, box.bottom() - 4.0),
                QPointF(box.right() - 3.0, box.top() + 4.5)]))
        if self.text():
            f = QFont(pal.meta_family); f.setPixelSize(13); f.setWeight(pal.meta_weight)
            p.setFont(f)
            p.setPen(QPen(pal.navy if self._hover else pal.ink_soft))
            tr = QRectF(box.right() + 11, 0,
                        self.width() - box.right() - 11, self.height())
            p.drawText(tr, int(Qt.AlignmentFlag.AlignLeft
                               | Qt.AlignmentFlag.AlignVCenter), self.text())
        p.end()


# =========================================================================== #
#  HotkeyEdit  --  click, then press a chord to rebind a global hotkey         #
# =========================================================================== #
class HotkeyEdit(QPushButton):
    changed = pyqtSignal(str)

    def __init__(self, value="", parent=None):
        super().__init__(parent)
        self._value = value or ""
        self._capturing = False
        self.setObjectName("hotkey")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.clicked.connect(self._begin)
        self._refresh()

    def value(self):
        return self._value

    def set_value(self, v):
        self._value = v or ""; self._refresh()

    def _refresh(self):
        self.setText("Press keys…" if self._capturing
                     else (self._value or "Unassigned"))

    def _begin(self):
        self._capturing = True; self._refresh()
        self.grabKeyboard(); self.setFocus()

    def _end(self):
        self._capturing = False
        self.releaseKeyboard(); self._refresh()

    def focusOutEvent(self, e):
        if self._capturing:
            self._end()
        super().focusOutEvent(e)

    def keyPressEvent(self, e):
        if not self._capturing:
            return super().keyPressEvent(e)
        k = e.key()
        mods_only = {Qt.Key.Key_Control.value, Qt.Key.Key_Shift.value,
                     Qt.Key.Key_Alt.value, Qt.Key.Key_Meta.value}
        if k == Qt.Key.Key_Escape.value:
            self._end(); return
        if k in mods_only:
            return                              # wait for a non-modifier key
        name = self._key_name(k)
        if not name:
            return
        m = e.modifiers()
        mods = []
        if m & Qt.KeyboardModifier.ControlModifier: mods.append("Ctrl")
        if m & Qt.KeyboardModifier.ShiftModifier:   mods.append("Shift")
        if m & Qt.KeyboardModifier.AltModifier:     mods.append("Alt")
        if m & Qt.KeyboardModifier.MetaModifier:    mods.append("Win")
        if not any(x in mods for x in ("Ctrl", "Alt", "Win")):
            return                              # need a global-safe modifier
        self._value = "+".join(mods + [name])
        self._end(); self.changed.emit(self._value)

    @staticmethod
    def _key_name(k):
        K = Qt.Key
        if K.Key_A.value <= k <= K.Key_Z.value:
            return chr(k)
        if K.Key_0.value <= k <= K.Key_9.value:
            return chr(k)
        if K.Key_F1.value <= k <= K.Key_F12.value:
            return f"F{k - K.Key_F1.value + 1}"
        named = {K.Key_Space.value: "Space", K.Key_Tab.value: "Tab",
                 K.Key_Return.value: "Enter", K.Key_Enter.value: "Enter",
                 K.Key_Home.value: "Home", K.Key_End.value: "End",
                 K.Key_Insert.value: "Insert", K.Key_Delete.value: "Delete",
                 K.Key_PageUp.value: "PgUp", K.Key_PageDown.value: "PgDn",
                 K.Key_Up.value: "Up", K.Key_Down.value: "Down",
                 K.Key_Left.value: "Left", K.Key_Right.value: "Right"}
        return named.get(k)


# =========================================================================== #
#  ConfigWindow  --  the "Widget Settings" control panel (Unity-launcher style)#
# =========================================================================== #
class ConfigWindow(QWidget):
    """A standalone settings window shown before the widget launches (and
    reopenable any time with Ctrl+Shift+P). The user picks options here; on
    Save they are persisted and applied to the live widget."""

    NAV = ["General", "Clock", "Timer", "Radio streams", "Placement",
           "Shortcuts", "About"]

    def __init__(self, cfg, on_apply, launch_mode=True):
        super().__init__()
        self._orig = dict(cfg)
        self._cfg = dict(cfg)
        self._on_apply = on_apply
        self._launch = launch_mode
        self._proceeded = False
        self._music_folder = cfg.get("music_folder", "") or ""
        self._pal = derive_palette(THEMES[int(cfg.get("theme", 0))])
        self.setWindowTitle("Widget Settings")
        self.setWindowIcon(make_app_icon(self._pal))
        self.resize(820, 520)
        self.setMinimumSize(720, 470)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 16)
        root.setSpacing(12)

        # ---- header -------------------------------------------------------
        head = QHBoxLayout(); head.setSpacing(12)
        htext = QVBoxLayout(); htext.setSpacing(3)
        title = QLabel("Widget Settings"); title.setObjectName("title")
        sub = QLabel("Theme, clock style, desktop position, timer preset, and "
                     "startup behavior."); sub.setObjectName("subtitle")
        htext.addWidget(title); htext.addWidget(sub)
        head.addLayout(htext); head.addStretch(1)
        pill = QLabel(f"v{APP_VERSION}"); pill.setObjectName("pill")
        pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        vbox = QVBoxLayout(); vbox.addWidget(pill); vbox.addStretch(1)
        head.addLayout(vbox)
        root.addLayout(head)

        # ---- body: nav + stacked pages ------------------------------------
        body = QHBoxLayout(); body.setSpacing(16)

        nav_card = QFrame(); nav_card.setObjectName("card")
        nav_card.setFixedWidth(176)
        nav_lay = QVBoxLayout(nav_card)
        nav_lay.setContentsMargins(12, 14, 12, 14); nav_lay.setSpacing(4)
        brand = QLabel(APP_NAME); brand.setObjectName("brand")
        nav_lay.addWidget(brand)
        div = QFrame(); div.setObjectName("navdiv"); div.setFixedHeight(2)
        nav_lay.addWidget(div)
        nav_lay.addSpacing(8)
        self._nav_group = QButtonGroup(self); self._nav_group.setExclusive(True)
        self.stack = QStackedWidget()
        for i, name in enumerate(self.NAV):
            b = QPushButton(name); b.setObjectName("nav"); b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda _=False, ix=i: self.stack.setCurrentIndex(ix))
            self._nav_group.addButton(b, i)
            nav_lay.addWidget(b)
        nav_lay.addStretch(1)
        self._nav_group.button(0).setChecked(True)
        body.addWidget(nav_card)

        content_card = QFrame(); content_card.setObjectName("card")
        cc_lay = QVBoxLayout(content_card)
        cc_lay.setContentsMargins(6, 6, 6, 6)
        cc_lay.addWidget(self.stack)
        body.addWidget(content_card, 1)
        root.addLayout(body, 1)

        # ---- footer -------------------------------------------------------
        foot = QHBoxLayout(); foot.addStretch(1)
        self.btn_cancel = QPushButton("Cancel"); self.btn_cancel.setObjectName("ghost")
        self.btn_save = QPushButton("Save"); self.btn_save.setObjectName("primary")
        for b in (self.btn_cancel, self.btn_save):
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setFixedHeight(40); b.setMinimumWidth(120)
        if self._launch:
            self.btn_save.setText("Apply && Launch")
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_save.clicked.connect(self._save)
        foot.addWidget(self.btn_cancel); foot.addSpacing(10); foot.addWidget(self.btn_save)
        root.addLayout(foot)

        # ---- build the pages ----------------------------------------------
        self._build_pages()
        self._load_values()
        self._restyle()

    # ---- page/row construction helpers ------------------------------------ #
    def _page(self, heading, subtitle):
        page = QScrollArea(); page.setWidgetResizable(True)
        page.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget(); lay = QVBoxLayout(inner)
        lay.setContentsMargins(20, 16, 20, 16); lay.setSpacing(3)
        h = QLabel(heading); h.setObjectName("pageheading")
        s = QLabel(subtitle); s.setObjectName("pagesub"); s.setWordWrap(True)
        lay.addWidget(h); lay.addWidget(s); lay.addSpacing(8)
        page.setWidget(inner)
        page._lay = lay          # stash so callers can append rows
        self.stack.addWidget(page)
        return lay

    @staticmethod
    def _group(lay, text):
        g = QLabel(text.upper()); g.setObjectName("group")
        lay.addSpacing(8); lay.addWidget(g); lay.addSpacing(2)

    @staticmethod
    def _row(lay, label, control):
        row = QWidget(); h = QHBoxLayout(row)
        h.setContentsMargins(0, 5, 0, 5); h.setSpacing(12)
        lb = QLabel(label); lb.setObjectName("rowlabel")
        lb.setFixedWidth(188); lb.setWordWrap(True)
        h.addWidget(lb)
        if isinstance(control, QWidget):
            h.addWidget(control, 1)
        else:                                    # a nested layout (slider + %)
            h.addLayout(control, 1)
        lay.addWidget(row)

    def _slider_row(self, lay, label, lo, hi, key, suffix="%"):
        s = QSlider(Qt.Orientation.Horizontal); s.setRange(lo, hi)
        s.setFixedHeight(24)
        s.setCursor(Qt.CursorShape.PointingHandCursor)
        val = QLabel(); val.setObjectName("valuelabel"); val.setFixedWidth(56)
        val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        s.valueChanged.connect(lambda v: val.setText(f"{v}{suffix}"))
        box = QHBoxLayout(); box.setSpacing(12); box.addWidget(s, 1); box.addWidget(val)
        self._row(lay, label, box)
        setattr(self, key, s)
        return s

    def _combo_row(self, lay, label, items, key):
        c = QComboBox(); c.addItems(items)
        c.setCursor(Qt.CursorShape.PointingHandCursor)
        self._row(lay, label, c)
        setattr(self, key, c)
        return c

    def _check_row(self, lay, label, key, hint=""):
        c = StyledCheck(hint, lambda: self._pal)
        c.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._row(lay, label, c)
        setattr(self, key, c)
        return c

    def _hotkey_row(self, lay, label, key, default):
        h = HotkeyEdit(default); h.setFixedHeight(34); h.setMinimumWidth(190)
        box = QHBoxLayout(); box.setSpacing(8); box.addWidget(h); box.addStretch(1)
        self._row(lay, label, box)
        setattr(self, key, h)
        return h

    def _folder_row(self, lay):
        box = QHBoxLayout(); box.setSpacing(8)
        self.lbl_folder = QLabel(); self.lbl_folder.setObjectName("pathfield")
        self.lbl_folder.setMinimumWidth(200)
        browse = QPushButton("Browse…"); browse.setObjectName("ghost")
        browse.setCursor(Qt.CursorShape.PointingHandCursor)
        browse.setFixedHeight(34); browse.clicked.connect(self._browse_folder)
        clear = QPushButton("Clear"); clear.setObjectName("ghost")
        clear.setCursor(Qt.CursorShape.PointingHandCursor)
        clear.setFixedHeight(34); clear.clicked.connect(self._clear_folder)
        box.addWidget(self.lbl_folder, 1); box.addWidget(browse); box.addWidget(clear)
        self._row(lay, "Default music folder", box)

    def _browse_folder(self):
        try:
            d = QFileDialog.getExistingDirectory(self, "Choose default music folder")
        except Exception:
            d = ""
        if d:
            self._music_folder = d
            self.lbl_folder.setText(d)

    def _clear_folder(self):
        self._music_folder = ""
        self.lbl_folder.setText("Not set")

    def _build_pages(self):
        # -- General --------------------------------------------------------
        g = self._page("General", "Language, time zone, appearance and "
                       "start-up behavior.")
        self._group(g, "Region")
        self._combo_row(g, "Language", ["English"], "cmb_language")
        self._combo_row(g, "Time Zone", [t[0] for t in TIMEZONES], "cmb_timezone")
        self._group(g, "Appearance")
        self._combo_row(g, "Theme", [t["name"] for t in THEMES], "cmb_theme")
        self.cmb_theme.currentIndexChanged.connect(self._restyle)
        self._combo_row(g, "Clock Style",
                        ["Digital · 24-hour", "Digital · 12-hour", "Analog"],
                        "cmb_clock")
        self._slider_row(g, "Widget Opacity", 50, 100, "sld_opacity")
        self._slider_row(g, "Widget Size", 80, 130, "sld_scale")
        g.addStretch(1)

        # -- Clock ----------------------------------------------------------
        c = self._page("Clock", "What the TIME tab shows.")
        self._group(c, "Display")
        self._check_row(c, "Show seconds", "chk_seconds", "show the :SS field")
        self._group(c, "System meters")
        self._check_row(c, "Show CPU usage", "chk_cpu", "processor load")
        self._check_row(c, "Show RAM usage", "chk_ram", "memory in use")
        self._check_row(c, "Show GPU usage", "chk_gpu",
                        "NVIDIA only, via nvidia-smi")
        self._check_row(c, "Show battery", "chk_bat", "laptops only")
        c.addStretch(1)

        # -- Timer ----------------------------------------------------------
        t = self._page("Timer", "Defaults applied when the timer resets.")
        self._group(t, "Defaults")
        self._slider_row(t, "Default preset", 1, 120, "sld_preset", " min")
        self._check_row(t, "Play tick each second", "chk_tick",
                        "audible per-second tick")
        t.addStretch(1)

        # -- Radio ----------------------------------------------------------
        r = self._page("Radio streams", "Playback defaults for the RADIO tab.")
        self._group(r, "Playback")
        self._slider_row(r, "Default volume", 0, 100, "sld_volume")
        self._group(r, "Local library")
        self._folder_row(r)
        note = QLabel("Set a folder and its songs load automatically at startup — "
                      "no need to pick it each time.")
        note.setObjectName("hint"); note.setWordWrap(True)
        r.addWidget(note)
        r.addStretch(1)

        # -- Placement ------------------------------------------------------
        pl = self._page("Placement", "Where the widget sits and how it starts.")
        self._group(pl, "On screen")
        self._combo_row(pl, "Screen corner", POSITIONS, "cmb_position")
        self._combo_row(pl, "Start on tab", TAB_NAMES, "cmb_starttab")
        self._check_row(pl, "Lock position", "chk_lock", "can't be dragged")
        self._check_row(pl, "Auto-hide to edge", "chk_autohide")
        self._check_row(pl, "Start in click-through mode", "chk_clickthrough")
        self._group(pl, "Behavior")
        self._check_row(pl, "Jump to a running timer / stopwatch / shutdown",
                        "chk_autoswitch")
        self._slider_row(pl, "Jump delay", 2, 20, "sld_delay", " s")
        self._group(pl, "Windows")
        self._check_row(pl, "Run at Windows startup", "chk_startup")
        pl.addStretch(1)

        # -- Shortcuts ------------------------------------------------------
        sc = self._page("Shortcuts", "Click a shortcut, then press the new key "
                        "combo. Needs Ctrl, Alt or Win plus a key.")
        self._group(sc, "Global hotkeys")
        self._hotkey_row(sc, "Open settings", "hk_settings", "Ctrl+Shift+P")
        self._hotkey_row(sc, "Toggle click-through", "hk_clickthrough",
                         "Ctrl+Shift+O")
        self._hotkey_row(sc, "Auto-hide to edge", "hk_autohide", "Ctrl+Shift+I")
        self._hotkey_row(sc, "Quit", "hk_quit", "Ctrl+Shift+U")
        sc.addStretch(1)

        # -- About ----------------------------------------------------------
        a = self._page("About", "")
        cfg_loc = config_path().replace("\\", "/")
        about = QLabel(
            f"<b>{APP_NAME}</b> &nbsp; v{APP_VERSION}<br><br>"
            "A retro Terminal-UI desktop clock overlay — clock, radio, "
            "stopwatch, calculator, calendar, timer and shutdown, in eleven "
            "themes.<br><br>"
            "Global hotkeys are configurable in the Shortcuts section. "
            "Esc quits · right-click opens the menu.<br><br>"
            f"<span style='color:gray'>Settings file:<br>{cfg_loc}</span>")
        about.setObjectName("about"); about.setWordWrap(True)
        about.setTextFormat(Qt.TextFormat.RichText)
        a.addWidget(about); a.addStretch(1)

    # ---- values in / out --------------------------------------------------- #
    def _load_values(self):
        c = self._cfg
        self.cmb_language.setCurrentText(c.get("language", "English"))
        self.cmb_timezone.setCurrentText(c.get("timezone", "System (local)"))
        self.cmb_theme.setCurrentIndex(int(c.get("theme", 0)))
        self.cmb_clock.setCurrentIndex(
            {"digital24": 0, "digital12": 1, "analog": 2}.get(
                c.get("clock_style", "digital24"), 0))
        self.sld_opacity.setValue(int(c.get("opacity", 100)))
        self.sld_scale.setValue(int(c.get("scale", 100)))
        self.chk_seconds.setChecked(bool(c.get("show_seconds", True)))
        self.chk_cpu.setChecked(bool(c.get("show_cpu", True)))
        self.chk_ram.setChecked(bool(c.get("show_ram", True)))
        self.chk_gpu.setChecked(bool(c.get("show_gpu", False)))
        self.chk_bat.setChecked(bool(c.get("show_bat", False)))
        self.sld_preset.setValue(int(c.get("timer_preset_min", 5)))
        self.chk_tick.setChecked(bool(c.get("tick_default", False)))
        self.sld_volume.setValue(int(c.get("radio_volume", 55)))
        self._music_folder = c.get("music_folder", "") or ""
        self.lbl_folder.setText(self._music_folder or "Not set")
        self.hk_settings.set_value(c.get("hk_settings", "Ctrl+Shift+P"))
        self.hk_clickthrough.set_value(c.get("hk_clickthrough", "Ctrl+Shift+O"))
        self.hk_autohide.set_value(c.get("hk_autohide", "Ctrl+Shift+I"))
        self.hk_quit.set_value(c.get("hk_quit", "Ctrl+Shift+U"))
        self.cmb_position.setCurrentText(c.get("position", "Top-Right"))
        self.cmb_starttab.setCurrentIndex(
            max(0, min(len(TAB_NAMES) - 1, int(c.get("start_tab", 0)))))
        self.chk_lock.setChecked(bool(c.get("lock_position", False)))
        self.chk_autohide.setChecked(bool(c.get("auto_hide", False)))
        self.chk_clickthrough.setChecked(bool(c.get("click_through", False)))
        self.chk_autoswitch.setChecked(bool(c.get("auto_switch", True)))
        self.sld_delay.setValue(int(c.get("auto_switch_delay", 5)))
        self.chk_startup.setChecked(bool(c.get("run_at_startup", False))
                                    or is_run_at_startup())

    def _gather(self):
        c = dict(self._cfg)
        c["language"] = self.cmb_language.currentText()
        c["timezone"] = self.cmb_timezone.currentText()
        c["theme"] = self.cmb_theme.currentIndex()
        c["clock_style"] = ["digital24", "digital12", "analog"][
            self.cmb_clock.currentIndex()]
        c["opacity"] = self.sld_opacity.value()
        c["scale"] = self.sld_scale.value()
        c["show_seconds"] = self.chk_seconds.isChecked()
        c["show_cpu"] = self.chk_cpu.isChecked()
        c["show_ram"] = self.chk_ram.isChecked()
        c["show_gpu"] = self.chk_gpu.isChecked()
        c["show_bat"] = self.chk_bat.isChecked()
        c["timer_preset_min"] = self.sld_preset.value()
        c["tick_default"] = self.chk_tick.isChecked()
        c["radio_volume"] = self.sld_volume.value()
        c["music_folder"] = self._music_folder
        c["position"] = self.cmb_position.currentText()
        c["start_tab"] = self.cmb_starttab.currentIndex()
        c["lock_position"] = self.chk_lock.isChecked()
        c["auto_hide"] = self.chk_autohide.isChecked()
        c["click_through"] = self.chk_clickthrough.isChecked()
        c["auto_switch"] = self.chk_autoswitch.isChecked()
        c["auto_switch_delay"] = self.sld_delay.value()
        c["run_at_startup"] = self.chk_startup.isChecked()
        c["hk_settings"] = self.hk_settings.value()
        c["hk_clickthrough"] = self.hk_clickthrough.value()
        c["hk_autohide"] = self.hk_autohide.value()
        c["hk_quit"] = self.hk_quit.value()
        return c

    def _save(self):
        cfg = self._gather()
        set_run_at_startup(cfg["run_at_startup"])
        save_config(cfg)
        self._proceeded = True
        self._on_apply(cfg)
        self.close()

    def _cancel(self):
        self._proceeded = True
        if self._launch:
            self._on_apply(self._orig)       # launch with the previous settings
        self.close()

    def closeEvent(self, e):
        # closing via the window's X before proceeding: quit if nothing launched
        if self._launch and not self._proceeded:
            super().closeEvent(e)
            QApplication.quit()
            return
        super().closeEvent(e)

    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_centered", False):        # centre on first show
            scr = QGuiApplication.primaryScreen().availableGeometry()
            self.move(scr.center().x() - self.width() // 2,
                      scr.center().y() - self.height() // 2)
            self._centered = True

    def keyPressEvent(self, e):
        mod = e.modifiers()
        if e.key() == Qt.Key.Key_Escape:
            self._cancel(); return
        if (mod & Qt.KeyboardModifier.ControlModifier) and e.key() in (
                Qt.Key.Key_S, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._save(); return
        super().keyPressEvent(e)

    # ---- theming ----------------------------------------------------------- #
    def _restyle(self, *_):
        idx = max(0, min(len(THEMES) - 1, self.cmb_theme.currentIndex()))
        self._pal = derive_palette(THEMES[idx])
        self.setStyleSheet(self._qss(self._pal))
        self.setWindowIcon(make_app_icon(self._pal))
        for c in self.findChildren(StyledCheck):     # custom-painted -> repaint
            c.update()

    @classmethod
    def _qss(cls, pal):
        """Build a stylesheet that mirrors the widget itself: the theme's own
        Time face for headings + Meta face for everything else, and the widget's
        exact accent roles (navy = primary, gold = active/knob, red = checks,
        bold ink outlines on cream panels)."""
        def hx(c):
            return c.name()
        bg = hx(pal.bg)                                   # one uniform surface
        win = bg                                          # window == cards (flat)
        card = bg
        field = hx(_mix(pal.bg, pal.ink, 0.07))           # inputs on the panel
        border = hx(pal.ink)                              # bold outline (widget)
        border_s = hx(_mix(pal.bg, pal.ink, 0.28))
        ink = hx(pal.ink)
        soft = hx(pal.ink_soft)
        navy = hx(pal.navy)
        navy_dk = hx(pal.navy_dk)
        gold = hx(pal.gold)
        gold_hi = hx(_mix(pal.bg, pal.gold, 0.35))
        on_navy = hx(pal.cream_txt)
        on_gold = hx(pal.ink)
        # theme faces (family + numeric weight), just like the widget uses
        tfam, twt = pal.time_family, int(pal.time_weight)
        mfam, mwt = pal.meta_family, int(pal.meta_weight)
        return f"""
        QWidget {{ background:{win}; color:{ink};
                   font-family:'{mfam}'; font-size:13px; font-weight:{mwt}; }}
        QLabel#title {{ font-family:'{tfam}'; font-size:30px; font-weight:{twt};
                       color:{ink}; }}
        QLabel#subtitle {{ color:{soft}; font-size:12px; }}
        QLabel#pill {{ background:{card}; border:2px solid {border};
                       border-radius:11px; padding:3px 12px; font-weight:{twt};
                       font-family:'{tfam}'; color:{ink}; }}
        QFrame#card {{ background:{card}; border:2px solid {border};
                       border-radius:14px; }}
        QLabel#group {{ color:{soft}; font-size:10px;
                       font-weight:700; letter-spacing:1.5px; }}
        QLabel#brand {{ font-family:'{tfam}'; font-size:16px; font-weight:{twt};
                       color:{ink}; padding:2px 6px 9px 6px; }}
        QFrame#navdiv {{ background:{border_s}; border:none; }}
        QPushButton#nav {{ text-align:left; padding:10px 14px; border:none;
                       border-radius:9px; background:transparent; color:{ink};
                       font-size:14px; }}
        QPushButton#nav:hover {{ background:{gold_hi}; }}
        QPushButton#nav:checked {{ background:{gold}; color:{on_gold};
                       font-weight:700; }}
        QLabel#pageheading {{ font-family:'{tfam}'; font-size:26px;
                       font-weight:{twt}; color:{ink}; }}
        QLabel#pagesub {{ color:{soft}; font-size:12px; }}
        QLabel#rowlabel {{ font-size:13px; }}
        QLabel#valuelabel {{ color:{navy}; font-weight:700; }}
        QLabel#hint {{ color:{soft}; font-size:11px; font-style:italic; }}
        QLabel#about {{ font-size:14px; line-height:165%; }}
        QLabel#pathfield {{ background:{field}; border:2px solid {border_s};
                       border-radius:7px; padding:6px 11px; color:{soft}; }}
        QComboBox {{ background:{field}; border:2px solid {border};
                     border-radius:7px; padding:6px 11px; min-height:20px;
                     color:{ink}; }}
        QComboBox:hover {{ border:2px solid {navy}; }}
        QComboBox::drop-down {{ border:none; width:24px; }}
        QComboBox QAbstractItemView {{ background:{card}; color:{ink};
                     border:2px solid {border}; outline:none; padding:4px;
                     selection-background-color:{navy};
                     selection-color:{on_navy}; }}
        QSlider {{ min-height:22px; }}
        QSlider::groove:horizontal {{ height:5px; border-radius:2px;
                     background:{border_s}; margin:0 9px; }}
        QSlider::sub-page:horizontal {{ height:5px; border-radius:2px;
                     background:{navy}; margin:0 9px; }}
        QSlider::handle:horizontal {{ width:16px; height:16px; margin:-7px 0;
                     border-radius:9px; background:{gold};
                     border:2px solid {border}; }}
        QScrollArea {{ border:none; background:transparent; }}
        QScrollBar:vertical {{ background:transparent; width:10px; margin:2px; }}
        QScrollBar::handle:vertical {{ background:{border_s}; border-radius:5px;
                     min-height:30px; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ height:0; }}
        QPushButton#hotkey {{ background:{field}; color:{ink};
                     border:2px solid {border}; border-radius:7px;
                     padding:5px 13px; font-family:'{mfam}';
                     font-size:13px; font-weight:700; }}
        QPushButton#hotkey:hover {{ border:2px solid {navy}; background:{gold_hi}; }}
        QPushButton#primary {{ background:{navy}; color:{on_navy};
                     border:2px solid {navy_dk}; border-radius:9px;
                     padding:0 20px; font-size:14px; font-weight:700; }}
        QPushButton#primary:hover {{ background:{navy_dk}; }}
        QPushButton#ghost {{ background:{card}; color:{ink};
                     border:2px solid {border}; border-radius:9px;
                     padding:0 16px; font-size:13px; font-weight:700; }}
        QPushButton#ghost:hover {{ background:{gold_hi}; }}
        """


# =========================================================================== #
#  OverlayWindow                                                              #
# =========================================================================== #
class OverlayWindow(QWidget):
    HOTKEY_ID = 0xB001          # Ctrl+Shift+O -> click-through
    HOTKEY_ID_HIDE = 0xB002     # Ctrl+Shift+I -> auto-hide to edge
    HOTKEY_ID_QUIT = 0xB003     # Ctrl+Shift+U -> quit the app
    HOTKEY_ID_SETTINGS = 0xB004  # Ctrl+Shift+P -> open settings
    WM_HOTKEY = 0x0312
    MARGIN = 14
    BASE_W, BASE_H = 306, 214   # unscaled content size (widget scales from this)

    def __init__(self, cfg=None):
        super().__init__()
        self._cfg = dict(DEFAULT_CONFIG)
        if cfg:
            self._cfg.update({k: cfg[k] for k in DEFAULT_CONFIG if k in cfg})
        self._settings_win = None
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("TUI-CLOCK")
        self.setWindowIcon(make_app_icon())
        self._drag_offset = None
        self._click_through = False
        self._locked_pos = False           # when True, the widget can't be dragged

        self._sound = TickSound(os.path.join(APP_DIR, "tick.mp3"))
        self._siren = TickSound(os.path.join(APP_DIR, "siren.mp3"),
                                label="siren", volume=0.9)
        self._music = MusicPlayer()

        self.card = Card(self)
        # IMPORTANT: no QGraphicsEffect on the card. A live graphics effect on a
        # container re-rasterises the whole subtree on every child repaint, which
        # made button hovers flicker/"vibrate" and drop mouse events. The drop
        # shadow is painted directly in paintEvent() instead.

        self.stack = SlidingStackedWidget(self.card)
        self.stack.setStyleSheet("background: transparent;")
        self.clock_panel = ClockPanel()
        self.radio_panel = RadioPanel(self._music)
        self.stopwatch_panel = StopwatchPanel()
        self.calc_panel = CalculatorPanel()
        self.calendar_panel = CalendarPanel()
        self.timer_panel = TimerPanel(self._sound, self._siren)
        self.shutdown_panel = ShutdownPanel()
        self.themes_panel = ThemesPanel()
        self.themes_panel.themeSelected.connect(self.set_theme)
        for pnl in (self.clock_panel, self.radio_panel, self.stopwatch_panel,
                    self.calc_panel, self.calendar_panel, self.timer_panel,
                    self.shutdown_panel, self.themes_panel):
            pnl.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            self.stack.addWidget(pnl)

        self.sidebar = Sidebar(self.card)
        self.sidebar.tab_selected.connect(self.switch_panel)

        self.resize(self.BASE_W + self.MARGIN * 2, self.BASE_H + self.MARGIN * 2)
        self.setFixedSize(self.size())
        self._place_top_right()
        self._anim_ref = None

        # --- macOS-dock-style auto-hide ------------------------------------
        self._autohide = False              # is auto-hide mode engaged?
        self._revealed = True               # is the widget currently slid in?
        self._sliding = False               # is a slide animation in progress?
        self._edge = "right"                # which screen edge it hides toward
        self._shown_pos = self.pos()        # resting on-screen position
        self._handle = DockHandle()
        self._handle.revealed.connect(self._slide_in)
        self._slide_anim = QPropertyAnimation(self, b"pos", self)
        self._slide_anim.setDuration(260)
        self._slide_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_timer = QTimer(self)    # re-hides when the cursor leaves
        self._hover_timer.setInterval(350)
        self._hover_timer.timeout.connect(self._maybe_rehide)

        # --- keep it genuinely on top of EVERYTHING -------------------------
        # Qt's WindowStaysOnTopHint alone loses the fight against fullscreen
        # apps and newly-focused windows, so re-assert topmost on a timer.
        self._topmost_timer = QTimer(self)
        self._topmost_timer.setInterval(1200)
        self._topmost_timer.timeout.connect(self._reassert_topmost)
        self._topmost_timer.start()

        # --- auto-jump to a running timer/stopwatch/shutdown ---------------
        self._auto_switch = True
        self._auto_switch_delay = 5
        self._base_opacity = 1.0
        self._loaded_music_folder = ""
        self._last_interaction = QElapsedTimer(); self._last_interaction.start()
        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(1000)
        self._auto_timer.timeout.connect(self._check_auto_switch)
        self._auto_timer.start()

        # apply the persisted / launcher-chosen settings
        self.apply_settings(self._cfg, initial=True)

        # open on the configured tab (no slide animation on first show)
        start = max(0, min(self.stack.count() - 1, int(self._cfg.get("start_tab", 0))))
        if start:
            self.sidebar.set_active(start)
            self.stack.setCurrentIndex(start)

    # -- applying settings from the control panel -------------------------- #
    def apply_settings(self, cfg, initial=False):
        self._cfg.update({k: cfg[k] for k in DEFAULT_CONFIG if k in cfg})
        c = self._cfg
        set_tz_offset(tz_offset_for(c.get("timezone", "System (local)")))
        # theme
        apply_theme(int(c.get("theme", 0)))
        self.themes_panel.set_active(int(c.get("theme", 0)))
        # per-panel options
        self.clock_panel.apply_options(c.get("clock_style", "digital24"),
                                       bool(c.get("show_seconds", True)),
                                       bool(c.get("show_cpu", True)),
                                       bool(c.get("show_ram", True)),
                                       bool(c.get("show_gpu", False)),
                                       bool(c.get("show_bat", False)))
        self.timer_panel.apply_options(int(c.get("timer_preset_min", 5)),
                                       bool(c.get("tick_default", False)))
        self.radio_panel.set_default_volume(int(c.get("radio_volume", 55)))
        # default local-music folder: load it once so it's ready in the dropdown
        folder = c.get("music_folder", "") or ""
        if folder and folder != self._loaded_music_folder:
            if self.radio_panel.load_folder(folder, autoplay=False):
                self._loaded_music_folder = folder
        # auto-jump
        self._auto_switch = bool(c.get("auto_switch", True))
        self._auto_switch_delay = max(1, int(c.get("auto_switch_delay", 5)))
        # size (scale) + opacity
        self._apply_scale(int(c.get("scale", 100)))
        self._base_opacity = max(0.3, min(1.0, int(c.get("opacity", 100)) / 100.0))
        if not self._click_through:
            self.setWindowOpacity(self._base_opacity)
        # placement + interaction modes
        self._locked_pos = bool(c.get("lock_position", False))
        self._place_corner(c.get("position", "Top-Right"))
        self.set_click_through(bool(c.get("click_through", False)))
        want_hide = bool(c.get("auto_hide", False))
        if want_hide and not self._autohide:
            self.toggle_autohide()
        elif not want_hide and self._autohide:
            self.toggle_autohide()
        # re-bind global hotkeys if they changed (only once the window exists)
        if not initial:
            self._reregister_hotkeys()
        # repaint everything with the new palette
        for w in self.findChildren(QWidget):
            w.update()
        self.update()
        self._handle.update()

    def _reregister_hotkeys(self):
        if _IS_WINDOWS and _user32 and self.isVisible():
            self._unregister_hotkey()
            self._register_hotkey()

    def _apply_scale(self, percent):
        s = max(50, min(160, int(percent))) / 100.0
        w = int(self.BASE_W * s) + self.MARGIN * 2
        h = int(self.BASE_H * s) + self.MARGIN * 2
        if (w, h) != (self.width(), self.height()):
            self.setFixedSize(w, h)

    def _place_corner(self, corner):
        scr = QGuiApplication.primaryScreen().availableGeometry()
        m = 24
        right = max(scr.left(), scr.right() - self.width() - m)
        left = scr.left() + m
        top = scr.top() + m
        bottom = max(scr.top(), scr.bottom() - self.height() - m)
        pos = {"Top-Right": (right, top), "Top-Left": (left, top),
               "Bottom-Right": (right, bottom), "Bottom-Left": (left, bottom)}
        x, y = pos.get(corner, (right, top))
        self.move(int(x), int(y))
        if hasattr(self, "_shown_pos"):
            self._shown_pos = self.pos()

    # -- auto-jump to whatever is running ---------------------------------- #
    def _note_interaction(self):
        self._last_interaction.restart()

    def _active_running_index(self):
        """Index of a running timer/stopwatch/shutdown panel, or None."""
        if self.timer_panel._state == _CountdownBase.RUNNING:
            return self.stack.indexOf(self.timer_panel)
        if self.shutdown_panel._state == _CountdownBase.RUNNING:
            return self.stack.indexOf(self.shutdown_panel)
        if self.stopwatch_panel._running:
            return self.stack.indexOf(self.stopwatch_panel)
        return None

    def _check_auto_switch(self):
        if not self._auto_switch or self._sliding or not self._revealed:
            return
        if self._last_interaction.elapsed() < self._auto_switch_delay * 1000:
            return
        idx = self._active_running_index()
        if idx is not None and idx != self.stack.target_index:
            self.switch_panel(idx)

    def _place_top_right(self):
        scr = QGuiApplication.primaryScreen().availableGeometry()
        self.move(max(scr.left(), scr.right() - self.width() - 24), scr.top() + 24)
        if hasattr(self, "_shown_pos"):
            self._shown_pos = self.pos()

    def showEvent(self, e):
        super().showEvent(e)
        # Apply the native macOS window tweaks once the NSWindow exists (kills
        # the white border, keeps it visible/on-top when the app is deactivated,
        # and lets the auto-hide slide move it off-screen). No-op elsewhere.
        if _IS_MAC and not getattr(self, "_mac_configured", False):
            self._mac_configured = True
            QTimer.singleShot(0, lambda: mac_configure_overlay(self))

    def resizeEvent(self, _):
        m = self.MARGIN
        self.card.setGeometry(m, m, self.width() - m * 2, self.height() - m * 2)
        self.sidebar.setGeometry(self.card.width() - Card.SIDEBAR_W, 0,
                                 Card.SIDEBAR_W, self.card.height())
        cr = self.card.cream_rect()
        pad = 10
        self.stack.setGeometry(int(cr.left() + pad), int(cr.top() + pad),
                               int(cr.width() - pad * 2), int(cr.height() - pad * 2))

    def paintEvent(self, _):
        # Painted soft drop shadow behind the card (no live QGraphicsEffect, so
        # button hovers stay smooth and reliable). Only runs on move/resize.
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        m = self.MARGIN
        base = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)
        layers = 10
        for i in range(layers):
            grow = (layers - i) * (m - 3) / layers          # large -> small
            rr = base.adjusted(-grow, -grow + 3, grow, grow + 3)   # offset down 3
            p.setBrush(QColor(0, 0, 0, 11))                 # accumulates toward card
            p.drawRoundedRect(rr, 12 + grow, 12 + grow)
        p.end()

    def switch_panel(self, index):
        # any navigation counts as interaction -> defers the auto-jump timer
        self._note_interaction()
        # ignore clicks on the tab we're already on/heading to, but allow a
        # click that reverses an in-flight slide (target_index tracks both).
        if index == self.stack.target_index:
            return
        self.sidebar.set_active(index)
        # clear any stray effect (defensive) -- a live opacity/graphics effect
        # would re-rasterise the page and glitch hovers during the slide.
        for i in range(self.stack.count()):
            w = self.stack.widget(i)
            if w.graphicsEffect() is not None:
                w.setGraphicsEffect(None)
        # smooth vertical slide toward the chosen tab (see SlidingStackedWidget)
        self.stack.slide_to(index)

    def set_theme(self, idx):
        """Apply a theme everywhere: reassign the palette + fonts, then repaint
        the whole widget tree (all paint code reads the live globals)."""
        apply_theme(idx)
        self._cfg["theme"] = idx          # remember for the settings panel
        self.themes_panel.set_active(idx)
        icon = make_app_icon()
        self.setWindowIcon(icon)
        app = QApplication.instance()
        if app:
            app.setWindowIcon(icon)
        for w in self.findChildren(QWidget):
            w.update()
        self.update()
        self._handle.update()

    # -- dragging ---------------------------------------------------------- #
    def _in_drag_zone(self, pos):
        """The widget may only be dragged by its top strip (the frame + title
        row) -- never from the centre, sides or bottom."""
        return pos.y() <= self.MARGIN + Card.FRAME + 30

    def mousePressEvent(self, e):
        self._note_interaction()
        if (e.button() == Qt.MouseButton.LeftButton and not self._locked_pos
                and self._in_drag_zone(e.position())):
            self._drag_offset = (e.globalPosition().toPoint()
                                 - self.frameGeometry().topLeft())
            e.accept()
        else:
            self._drag_offset = None

    def mouseMoveEvent(self, e):
        if self._drag_offset is not None and (e.buttons() & Qt.MouseButton.LeftButton):
            self.move(e.globalPosition().toPoint() - self._drag_offset)
            e.accept()

    def mouseReleaseEvent(self, e):
        self._drag_offset = None
        # remember the resting position (so auto-hide reveals to the right spot)
        if self._revealed and not self._sliding:
            self._shown_pos = self.pos()

    # -- macOS-dock-style auto-hide --------------------------------------- #
    def _screen(self):
        return (QGuiApplication.screenAt(self.frameGeometry().center())
                or QGuiApplication.primaryScreen())

    def _nearest_edge(self):
        g = self._screen().availableGeometry()
        fg = self.frameGeometry()
        dl, dr = fg.left() - g.left(), g.right() - fg.right()
        dt, db = fg.top() - g.top(), g.bottom() - fg.bottom()
        m = min(dl, dr, dt, db)
        return ("right" if m == dr else "left" if m == dl
                else "top" if m == dt else "bottom")

    def _hidden_pos(self, edge):
        g = self._screen().availableGeometry()
        p = self._shown_pos
        if edge == "right":  return QPoint(g.right() + 1, p.y())
        if edge == "left":   return QPoint(g.left() - self.width() - 1, p.y())
        if edge == "top":    return QPoint(p.x(), g.top() - self.height() - 1)
        return QPoint(p.x(), g.bottom() + 1)

    def _position_handle(self):
        g = self._screen().availableGeometry()
        self._handle.set_edge(self._edge)
        hw, hh = self._handle.width(), self._handle.height()
        p = self._shown_pos
        if self._edge in ("left", "right"):
            y = max(g.top(), min(g.bottom() - hh, p.y() + (self.height() - hh) // 2))
            x = g.left() if self._edge == "left" else g.right() - hw + 1
        else:
            x = max(g.left(), min(g.right() - hw, p.x() + (self.width() - hw) // 2))
            y = g.top() if self._edge == "top" else g.bottom() - hh + 1
        self._handle.move(int(x), int(y))

    def _animate_to(self, target, on_done=None):
        self._slide_anim.stop()
        try:
            self._slide_anim.finished.disconnect()
        except Exception:
            pass
        self._sliding = True
        self._slide_anim.setStartValue(self.pos())
        self._slide_anim.setEndValue(target)

        def _done():
            self._sliding = False
            if on_done:
                on_done()
        self._slide_anim.finished.connect(_done)
        self._slide_anim.start()

    def toggle_autohide(self):
        if not self._autohide:
            self._autohide = True
            if self._revealed:
                self._shown_pos = self.pos()
            self._edge = self._nearest_edge()
            self._slide_out()
        else:
            self._autohide = False
            self._hover_timer.stop()
            self._handle.hide()
            self._slide_in()

    def _reassert_topmost(self):
        """Force this widget (and its edge handle) back to the very top."""
        try:
            if _IS_WINDOWS and _user32:
                HWND_TOPMOST = -1
                SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x0001, 0x0002, 0x0010
                flags = SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
                for w in (self, self._handle):
                    if w.isVisible():
                        _user32.SetWindowPos(int(w.winId()), HWND_TOPMOST,
                                             0, 0, 0, 0, flags)
            elif _IS_MAC:
                # The native status-level window level keeps it on top; calling
                # raise_() here would order-front (and can steal focus back), so
                # do nothing -- this is exactly what fixes the click-away flicker.
                return
            else:
                for w in (self, self._handle):
                    if w.isVisible():
                        w.raise_()
        except Exception:                                   # pragma: no cover
            pass

    def _slide_out(self):
        self._hover_timer.stop()
        if _IS_WINDOWS or _IS_MAC:
            # macOS: the status-level NSWindow is exempt from screen clamping,
            # so it can animate fully off-screen just like on Windows.
            self._animate_to(self._hidden_pos(self._edge), self._after_hide)
        else:
            # Most Linux WMs clamp windows to the visible area, so an off-screen
            # slide never actually hides the widget (the old bug). Hide the
            # window outright and let the edge handle bring it back.
            self._after_hide()
            self.hide()

    def _after_hide(self):
        self._revealed = False
        self._position_handle()
        self._handle.show()
        self._handle.raise_()

    def _slide_in(self):
        if not self._autohide and not self._handle.isVisible() and self._revealed:
            return
        self._handle.hide()
        if _IS_WINDOWS or _IS_MAC:
            self._animate_to(self._shown_pos, self._after_show)
        else:
            if not self.isVisible():
                self.move(self._shown_pos)
                self.show()
                self.raise_()
                self.activateWindow()
            self._after_show()

    def _after_show(self):
        self._revealed = True
        if self._autohide:
            self._hover_timer.start()

    def _maybe_rehide(self):
        if self._autohide and self._revealed and not self._sliding:
            if not self.frameGeometry().contains(QCursor.pos()):
                self._slide_out()

    # -- right-click menu (lock / reset / quit) ---------------------------- #
    def contextMenuEvent(self, e):
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu{background:#1B1B17;color:#F1E8CB;border:1px solid #000;"
            "font-family:Consolas;font-size:12px;}"
            "QMenu::item:selected{background:#1D3559;}")
        hk = self._cfg
        a_settings = QAction(f"Settings…  ({hk.get('hk_settings','Ctrl+Shift+P')})", self)
        a_settings.triggered.connect(self.open_settings)
        a_lockpos = QAction("✓ Lock position" if self._locked_pos else "Lock position", self)
        a_lockpos.triggered.connect(self.toggle_lock_pos)
        a_lock = QAction("Interactive" if self._click_through
                         else f"Click-through  ({hk.get('hk_clickthrough','Ctrl+Shift+O')})", self)
        a_lock.triggered.connect(self.toggle_click_through)
        _hh = hk.get("hk_autohide", "Ctrl+Shift+I")
        a_hide = QAction((f"✓ Auto-hide  ({_hh})" if self._autohide
                          else f"Auto-hide  ({_hh})"), self)
        a_hide.triggered.connect(self.toggle_autohide)
        a_pos = QAction("Reset position", self); a_pos.triggered.connect(self._place_top_right)
        a_quit = QAction(f"Quit  ({hk.get('hk_quit','Ctrl+Shift+U')})", self)
        a_quit.triggered.connect(self.quit_app)
        menu.addAction(a_settings); menu.addSeparator()
        menu.addAction(a_lockpos); menu.addAction(a_lock); menu.addAction(a_hide)
        menu.addAction(a_pos); menu.addSeparator(); menu.addAction(a_quit)
        menu.exec(e.globalPos())

    def open_settings(self):
        """Open (or focus) the Widget Settings control panel."""
        if self._settings_win is not None:
            try:
                self._settings_win.raise_(); self._settings_win.activateWindow()
                return
            except Exception:
                self._settings_win = None
        self._settings_win = ConfigWindow(self._cfg, self.apply_settings,
                                          launch_mode=False)
        self._settings_win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._settings_win.destroyed.connect(
            lambda: setattr(self, "_settings_win", None))
        self._settings_win.show()
        self._settings_win.raise_(); self._settings_win.activateWindow()

    def toggle_lock_pos(self):
        self._locked_pos = not self._locked_pos
        self._drag_offset = None
        # keep a normal arrow cursor whether locked or draggable (no move cursor)
        self.setCursor(Qt.CursorShape.ArrowCursor)

    # -- click-through ----------------------------------------------------- #
    def toggle_click_through(self):
        self.set_click_through(not self._click_through)

    def set_click_through(self, enabled):
        self._click_through = enabled
        self.card.locked = enabled
        base = getattr(self, "_base_opacity", 1.0)
        self.setWindowOpacity(min(base, 0.82) if enabled else base)
        self.card.update()
        if not (_IS_WINDOWS and _user32):
            return
        try:
            GWL_EXSTYLE, WS_EX_LAYERED, WS_EX_TRANSPARENT = -20, 0x00080000, 0x00000020
            hwnd = int(self.winId())
            ex = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ex = (ex | WS_EX_LAYERED | WS_EX_TRANSPARENT) if enabled else (ex & ~WS_EX_TRANSPARENT)
            _user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
        except Exception as exc:                            # pragma: no cover
            print(f"[TUI-CLOCK] warning: could not toggle click-through ({exc})")

    # -- global hotkey ----------------------------------------------------- #
    def _hotkey_specs(self):
        c = self._cfg
        return ((self.HOTKEY_ID, c.get("hk_clickthrough", "Ctrl+Shift+O")),
                (self.HOTKEY_ID_HIDE, c.get("hk_autohide", "Ctrl+Shift+I")),
                (self.HOTKEY_ID_QUIT, c.get("hk_quit", "Ctrl+Shift+U")),
                (self.HOTKEY_ID_SETTINGS, c.get("hk_settings", "Ctrl+Shift+P")))

    def _register_hotkey(self):
        if not (_IS_WINDOWS and _user32):
            return
        NOREP = 0x4000
        hwnd = int(self.winId())
        for hid, combo in self._hotkey_specs():
            parsed = parse_hotkey(combo)
            if not parsed:
                continue
            mods, vk = parsed
            if not _user32.RegisterHotKey(hwnd, hid, mods | NOREP, vk):
                print(f"[TUI-CLOCK] warning: could not register {combo} "
                      f"(another app may own it). Use the right-click menu instead.")

    def _unregister_hotkey(self):
        if _IS_WINDOWS and _user32:
            for hid in (self.HOTKEY_ID, self.HOTKEY_ID_HIDE, self.HOTKEY_ID_QUIT,
                        self.HOTKEY_ID_SETTINGS):
                try:
                    _user32.UnregisterHotKey(int(self.winId()), hid)
                except Exception:
                    pass

    def nativeEvent(self, event_type, message):
        # Never call super().nativeEvent() here -- it recurses natively.
        if _IS_WINDOWS and event_type in (b"windows_generic_MSG", "windows_generic_MSG"):
            try:
                msg = wintypes.MSG.from_address(int(message))
                if msg.message == self.WM_HOTKEY:
                    if msg.wParam == self.HOTKEY_ID:
                        self.toggle_click_through()
                        return True, 0
                    if msg.wParam == self.HOTKEY_ID_HIDE:
                        self.toggle_autohide()
                        return True, 0
                    if msg.wParam == self.HOTKEY_ID_QUIT:
                        self.quit_app()
                        return True, 0
                    if msg.wParam == self.HOTKEY_ID_SETTINGS:
                        self.open_settings()
                        return True, 0
            except Exception:
                pass
        return False, 0

    def quit_app(self):
        """Close the widget entirely and end the process."""
        try:
            self._unregister_hotkey()
            self._hover_timer.stop()
            self._topmost_timer.stop()
            self._handle.close()
        except Exception:
            pass
        QApplication.quit()

    def showEvent(self, e):
        super().showEvent(e)
        self._register_hotkey()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Escape:
            self.close()

    def closeEvent(self, e):
        self._unregister_hotkey()
        self._hover_timer.stop()
        self._topmost_timer.stop()
        self._handle.close()
        super().closeEvent(e)
        # the app runs with quitOnLastWindowClosed disabled (so closing the
        # settings window never kills the overlay) -> quit explicitly here.
        QApplication.quit()


# =========================================================================== #
#  main()                                                                     #
# =========================================================================== #
def main():
    # Line-buffer stdout so the [TUI-CLOCK] diagnostics (audio device, media
    # errors, "play local: ...") appear immediately when the app is launched
    # from a terminal -- handy for diagnosing "no sound" reports.
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass
    app = QApplication(sys.argv)
    # The overlay is a Qt::Tool window, which Qt does NOT count for
    # "last window closed". With auto-quit on, closing the settings window
    # would quit the whole app and kill the just-launched overlay. So manage
    # quitting explicitly (overlay close / quit action / launcher cancel).
    app.setQuitOnLastWindowClosed(False)

    # pythonw has no console, so log any unhandled error to a file for diagnosis
    def _log_exc(exctype, value, tb):
        try:
            import traceback
            with open(os.path.join(config_dir(), "tui_clock.log"), "a",
                      encoding="utf-8") as fh:
                fh.write(f"\n--- {datetime.datetime.now()} ---\n")
                traceback.print_exception(exctype, value, tb, file=fh)
        except Exception:
            pass
        sys.__excepthook__(exctype, value, tb)
    sys.excepthook = _log_exc

    # desktop-app identity: name + taskbar icon (own AppUserModelID on Windows,
    # so the taskbar shows OUR icon rather than the generic python one)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    if _IS_WINDOWS:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                f"Anthropic.{APP_NAME}.{APP_VERSION}")
        except Exception:
            pass

    ensure_fonts()

    cfg = load_config()
    apply_theme(int(cfg.get("theme", 0)))
    set_tz_offset(tz_offset_for(cfg.get("timezone", "System (local)")))
    app.setWindowIcon(make_app_icon())

    # Boot straight into the widget with the saved settings. The control panel
    # never auto-opens -- it's reachable only via right-click -> Settings (or
    # the Ctrl+Shift+P hotkey).
    holder = {}
    win = OverlayWindow(cfg)
    holder["win"] = win
    win.show()
    print("[TUI-CLOCK] running.  Right-click / Ctrl+Shift+P = settings  |  "
          "drag to move  |  Ctrl+Shift+O = click-through  |  Esc = quit")

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
