# TUI-CLOCK

![Python](https://img.shields.io/badge/python-3.9%2B-blue)
![PyQt6](https://img.shields.io/badge/UI-PyQt6-41cd52)
![Platforms](https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey)
![License](https://img.shields.io/badge/license-MIT-green)

A retro **Terminal-UI–style** desktop widget overlay for **Windows, macOS, and
Linux**, built with **PyQt6**. It *looks* like a TUI — cream/beige panel,
stark black borders, blocky monospace numbers, red accents, paper grain — but
runs as a native, hardware-accelerated, borderless, always-on-top overlay,
modelled tab-for-tab on [taymio.app](https://taymio.app/).

![demo](assets/demo.gif)

## What it is

TUI-CLOCK sits on top of everything else on your screen — games, browsers,
IDEs — as a small, draggable, always-on-top panel. It bundles eight tools
(clock, radio, stopwatch, calculator, calendar, timer, shutdown timer, and a
theme switcher) behind a dark vertical sidebar dock, and can be toggled
between fully interactive and click-through modes so it never gets in the
way of a game or fullscreen app.

![reference](instance%20of%20the%20app%20running.png)

## Features

### 🕐 Time
Huge blocky `HH:MM` clock with a blinking red dot-colon and navy seconds,
live **CPU/RAM** meters, and a date / day / week-number footer.

<img src="looks.png" alt="Time tab close-up" width="320">


### 📻 Radio
Streams internet radio (built-in SomaFM stations) **or** plays a local
folder of your own music. Full transport (`⏮ ⏯ ⏭`), a volume slider, a live
equalizer, and an **interactive progress bar** — drag to seek local tracks,
or watch a moving `LIVE` bar for streams. The **FIND TRACK** modal opens the
track on Yandex, Spotify, Apple Music, YouTube, SoundCloud, or Deezer, or
lets you load a local folder.

### ⏱️ Stopwatch
Precise `HH:MM:SS.cc` stopwatch with START/PAUSE and RESET.

### 🧮 Calculator
A working four-function calculator with correct operator precedence,
`C` / `BS` / `=`, and a divide-by-zero guard.

### 📅 Calendar
A month grid — today boxed in gold, weekends in red, other-month days
greyed out, with `‹ ›` controls to change month.

### ⏲️ Timer
`HH:MM:SS` countdown. **Scroll or click** the digits to set it. Optional
**`[x] PLAY TICK`** loops a tick sound once per second, and the panel flashes
**TIME'S UP** when it hits zero.

### 🔌 Shutdown
`HH:MM:SS` countdown that **really shuts the machine down**, with a
**60-second cancelable warning** — a big red **CANCEL SHUTDOWN** button
appears and can abort it at any time.

### 🎨 Themes
A live 2-column gallery of all **11 taymio themes** — each card previews
that theme's colours and font. Click one and the **entire widget** re-skins:
background, text, accents, and typeface all change together.

## Overlay behaviour

- **Frameless**, **always-on-top**, off the taskbar, translucent with a soft
  shadow and paper-grain texture.
- **Drag** anywhere on the body to move it.
- **`Ctrl+Shift+O`** (global hotkey) or right-click → **Click-through**
  toggles between:
  - **Interactive mode** — clicks hit the TUI, and
  - **Click-through mode** — clicks pass straight through (a flawless game
    overlay); the widget dims to signal the mode. Toggle back with the same
    hotkey.
- **Lock position** — right-click → **Lock position** stops the widget from
  being dragged (it stays interactive; useful once you've placed it).
- **Auto-hide (macOS-dock style)** — **`Ctrl+Shift+I`** (or right-click →
  Auto-hide) slides the widget off the nearest screen edge, leaving a small
  gold **handle** with a chevron. Hover the handle to slide it back in; move
  the cursor away and it re-hides. The slide direction follows whichever
  edge it's near (right/left/top/bottom).
- **Quit** — **`Ctrl+Shift+U`** (global hotkey), right-click → Quit, or
  **`Esc`**.
- **Right-click** anywhere for the full menu (Lock position / Click-through
  / Auto-hide / Reset position / Quit).

### Hotkeys

| Shortcut | Action |
|----------|--------|
| `Ctrl+Shift+O` | Toggle click-through |
| `Ctrl+Shift+I` | Toggle macOS-dock-style auto-hide |
| `Ctrl+Shift+U` | Quit the app |

> Global hotkeys and click-through are **Windows-only** (Win32 API). On
> macOS/Linux the same actions are available from the right-click menu.

## Install

Grab the prebuilt package for your OS from the
**[Releases page](https://github.com/Bisaam/TUI-clock/releases/latest)** —
no Python install required.

**Windows — `TUI-CLOCK.exe`** (single self-contained file, ~49 MB). Copy it
to any Windows PC and double-click. Fonts, sounds, and the audio codec are
all bundled.

**Ubuntu / Debian — `tui-clock_1.0.0_all.deb`**
```bash
sudo apt install ./tui-clock_1.0.0_all.deb    # pulls PyQt6 + QtMultimedia + psutil
```
Then run `tui-clock`, or launch it from the app menu.

**macOS (Apple Silicon) — `TUI-CLOCK-macos.zip`**. Unzip it (gives you
`TUI-CLOCK.app`) and drag the app to `/Applications` or anywhere you like.
Because the app isn't notarized, the first launch is gated by Gatekeeper —
**right-click the app → Open → Open** (only needed once), or clear the
quarantine flag from a terminal:
```bash
unzip TUI-CLOCK-macos.zip
xattr -dr com.apple.quarantine TUI-CLOCK.app
open TUI-CLOCK.app
```
Fonts, sounds, and the audio codec are bundled.

> Linux/macOS notes: the app is fully functional, but the **global hotkeys**
> and **click-through** are Windows-only (use the right-click menu / drag
> elsewhere), and the **shutdown timer** needs privileges (`sudo`/polkit on
> Linux) to actually power off. On macOS it runs as a menu-bar accessory (no
> Dock icon); quit it with **`Esc`** or right-click → Quit. mp3 playback on
> Linux needs the GStreamer plugins the package recommends.

## Run from source

Requires **Python 3.9+** (developed on 3.12), `PyQt6`, and `psutil`.

```bash
python -m pip install -r requirements.txt
python tui_clock.py
```

On Windows, double-click **`run.bat`** instead — it creates a `.venv`,
installs dependencies, and launches the app for you.

## Building the packages yourself

| Platform | Command | Output |
|----------|---------|--------|
| Windows | `build_exe.bat` (PyInstaller) | `dist/TUI-CLOCK.exe` |
| Ubuntu/Debian | `python3 build_deb.py` | `dist/tui-clock_1.0.0_all.deb` |
| macOS | `./build_mac.sh` (PyInstaller, run on a Mac) | `dist/TUI-CLOCK.app` + `.zip` |

> Always distribute the macOS **`.zip`**, not the bare `.app` — unzipping
> restores the executable bit, which exFAT/FAT drives silently drop.

## Fonts & colours

All 11 themes' colours and fonts were extracted from taymio's own desktop
app. The theme fonts are bundled under `assets/fonts/` (Archivo Black,
Archivo, JetBrains Mono, VT323, Instrument Serif, IBM Plex Sans — all
OFL-licensed); the rest (Consolas, Bahnschrift, Georgia, Segoe UI) are stock
OS faces. Each theme switches both its **display face** (big numbers) and
its **label face**, and the full colour set is derived from the theme's core
hues. The default is taymio's **Bauhaus** theme (Archivo Black, cream
`#F4EBD0`, gold `#FFB400`, red `#E63946`, navy `#1D3557`) — change it any
time from the **Themes** tab.

## Project layout

| File | Purpose |
|------|---------|
| `tui_clock.py` | The entire application. |
| `assets/fonts/` | Bundled theme fonts. |
| `assets/demo.gif` | Demo clip used in this README. |
| `tick.mp3` | Per-second tick sound for the Timer (optional `PLAY TICK`). |
| `siren.mp3` | Alarm that plays once when the Timer reaches zero. |
| `requirements.txt` | `PyQt6`, `psutil`. |
| `run.bat` | One-click setup + launch on Windows (from source). |
| `build_exe.bat` | Builds the single-file Windows `.exe` (PyInstaller). |
| `build_deb.py` | Builds the Ubuntu/Debian `.deb` (pure Python). |
| `build_mac.sh` | Builds the macOS `.app` + zip (PyInstaller, run on a Mac). |
| `TUI-CLOCK.spec` / `TUI-CLOCK-mac.spec` | PyInstaller specs for Windows/macOS builds. |

## Graceful degradation

- Missing `tick.mp3` → warning, timer runs silently.
- No `psutil` → CPU/RAM show `N/A`.
- No audio backend / no internet → radio just won't play; the rest of the UI
  still works.

## Notes

- **Radio stations** are public [SomaFM](https://somafm.com/) streams; edit
  `RadioPanel.STATIONS` in `tui_clock.py` to change them.
- **Palette / sizing** live in the constants near the top of `tui_clock.py`.
- **Shutdown grace period** is `ShutdownPanel.GRACE` (default 60 s).

## License

[MIT](LICENSE)
