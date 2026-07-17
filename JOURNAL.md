# Project Journal (for the next agent)

This file exists so a future session doesn't have to re-explore the whole
codebase from scratch. It's not part of the public-facing docs — it's
internal context. Update it as things change; don't let it go stale.

## What this project is

TUI-CLOCK is a single-file PyQt6 desktop app: a borderless, always-on-top
"widget overlay" styled like a retro terminal UI, cloned tab-for-tab from
[taymio.app](https://taymio.app/). It runs on Windows, macOS, and Linux.
Everything lives in **`tui_clock.py`** (~4,950 lines, no other Python
modules) — there is no package structure, no tests, no CI. It was built
iteratively via AI pair-programming prompts (see `git log` — none yet beyond
the initial commit, this was published from a pre-existing local folder).

## Repo state as of 2026-07-17

- **GitHub repo**: https://github.com/Bisaam/TUI-clock (public, owned by
  account `Bisaam`, authenticated locally via `gh`).
- Local folder was NOT a git repo until this session. I ran `git init -b main`,
  made one initial commit, pushed it, and created a `v1.0.0` GitHub Release
  with the three prebuilt binaries attached (NOT committed to git — see
  below).
- License: MIT (user's explicit choice, confirmed via AskUserQuestion — they
  were not asked to reconsider, so don't relitigate this).
- Repo has a description and topics set (`pyqt6`, `desktop-widget`,
  `overlay`, `python`, `windows`, `macos`, `linux`, `tui`).

## Files intentionally EXCLUDED from git (still present locally)

These were a deliberate curation decision, not an oversight — don't
"discover" them and add them to git without checking with the user first:

- `tui_clock.txt`, `tui_clock_requirements.md`,
  `Instructions_gemini-code-1783364507887.md` — these are the user's raw
  dev-prompt notes to an AI assistant (feature requests, build instructions),
  not documentation meant for public consumption.
- `video_desktop.mp4` — a short (17s, 224×152, 60fps) screen recording of the
  actual running app cycling through several tabs (Find Track modal,
  Stopwatch, Shutdown, etc., in more than one theme). This was the *source*
  used to generate `assets/demo.gif` for the README (via ffmpeg, palette-based
  GIF at 448px wide / 15fps / bayer dither, ~4.4 MB). The raw mp4 itself
  wasn't committed since the derived GIF already serves the README's needs.
- `.venv/`, `__pycache__/`, `build/` — standard ignorable build/dev cruft
  (in `.gitignore`).
- `dist/` — contains the three prebuilt binaries; **intentionally gitignored**
  and instead attached to the GitHub Release (see below), not committed to
  git history, because ~86 MB of binaries doesn't belong in git diffs.
- macOS AppleDouble sidecar files (`._*`) were deleted outright (they're
  filesystem junk, not real content) — don't recreate them.

## Where the release binaries live

`dist/TUI-CLOCK.exe` (Windows, ~49 MB), `dist/tui-clock_1.0.0_all.deb`
(~1.9 MB), `dist/TUI-CLOCK-macos.zip` (~34 MB, Apple Silicon `.app` zipped)
are attached to **GitHub Release `v1.0.0`**:
https://github.com/Bisaam/TUI-clock/releases/tag/v1.0.0

If the app gets updated and rebuilt, the pattern to follow for a new release:
1. Rebuild all three via `build_exe.bat` / `python3 build_deb.py` /
   `./build_mac.sh` (the last one must run on an actual Mac).
2. Bump the version tag (currently `v1.0.0`) and `deb` filename version to
   match.
3. `gh release create vX.Y.Z dist/... --title "..." --notes "..."` — see the
   notes format used for v1.0.0 as a template (table of platform / file /
   install notes).
4. Do NOT commit the binaries to git — same reasoning as above.

## README structure (already rewritten, don't redo from scratch)

`README.md` was restructured from a single giant feature table into:
badges → demo GIF → intro paragraph → one `##` section per feature (Time,
Radio, Stopwatch, Calculator, Calendar, Timer, Shutdown, Themes, each with
an emoji header) → overlay behaviour + hotkeys → Install (points at GitHub
Releases, not a local `dist/` folder) → run-from-source → build-it-yourself
table → fonts/colours attribution → project layout table → graceful
degradation → notes → license. If asked to update the README, follow this
existing section order rather than reinventing structure.

## Code architecture quick-reference (`tui_clock.py`)

No modules — one file, top-to-bottom in roughly this order:
- `Palette` (~line 481) — theme color definitions, all 11 taymio themes.
- Small reusable widgets: `TickSound`, `MusicPlayer`, `StatBar`, `StatRow`,
  `FooterCell`, `TuiButton`, `TuiCheckbox`, `TuiSlider`, `SeekBar`,
  `SidebarButton`, `PanelHeader`, `GpuMonitor`.
- One `*Panel` class per sidebar tab: `ClockPanel` (Time), `StopwatchPanel`,
  `CalculatorPanel`, `CalendarPanel`, `_CountdownBase` (shared base for
  Timer/Shutdown) → `TimerPanel`, `ShutdownPanel`, `RadioPanel` (largest,
  ~450 lines, includes `FindTrackModal`, `MiniIconButton`, `TrackListPopup`),
  `ThemesPanel` (with `ThemeCard`).
- Chrome: `Sidebar`, `Card`, `DockHandle` (auto-hide handle),
  `SlidingStackedWidget` (tab transition animation), `StyledCheck`,
  `HotkeyEdit`, `ConfigWindow` (first-run settings dialog — noted in the old
  dev-prompt notes as a "control panel" feature), and finally
  `OverlayWindow` (~line 4294, the top-level frameless/always-on-top window
  that owns everything — click-through toggle, drag, right-click menu,
  auto-hide, global hotkeys via Win32 on Windows).

Constants worth knowing about if asked to tweak behavior:
- `RadioPanel.STATIONS` — the SomaFM station list.
- `ShutdownPanel.GRACE` — cancelable shutdown warning window (default 60s).
- Palette/sizing constants live near the top of the file, before the
  `Palette` class.

## Things that came up and might resurface

- The user's old dev-notes (`tui_clock.txt`) mention several *unimplemented
  or partially-implemented* feature requests (searchable local-song
  dropdown with search box, drag-only-from-top-bar, more reliable
  always-on-top on Linux, auto-hide not working on Ubuntu, hold-to-repeat on
  invisible timer/stopwatch buttons, auto-switch to the active tab when a
  timer/countdown is running, run-at-startup option, auto-hide on launch).
  Don't assume these are done just because a `ConfigWindow` class exists —
  verify against current code if asked to work on any of them.
- No automated tests exist. No CI/CD is configured. If the user asks about
  either, that's new work, not something to "fix."
