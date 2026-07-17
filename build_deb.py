#!/usr/bin/env python3
"""
Build a Debian package (.deb) for TUI-CLOCK -- pure Python, so it works on any
platform (no dpkg-deb needed). Produces dist/tui-clock_<ver>_all.deb.

The package installs the app under /usr/lib/tui-clock, a launcher at
/usr/bin/tui-clock and a desktop entry, and declares its apt dependencies
(PyQt6 + QtMultimedia + psutil) so `apt install ./tui-clock_..._all.deb`
pulls everything in.
"""
import io
import os
import gzip
import tarfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
VERSION = "1.0.0"
PKG = "tui-clock"
MTIME = int(time.time())

CONTROL = f"""Package: {PKG}
Version: {VERSION}
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.9), python3-pyqt6, python3-pyqt6.qtmultimedia, python3-psutil
Recommends: gstreamer1.0-plugins-good, gstreamer1.0-plugins-bad, gstreamer1.0-libav
Maintainer: TUI-CLOCK <noreply@example.com>
Installed-Size: {{size}}
Description: Retro terminal-style desktop widget overlay
 A frameless, always-on-top desktop widget with a clock + system stats,
 internet/local radio, stopwatch, calculator, calendar, timer (with alarm),
 shutdown timer and 11 switchable themes. Inspired by taymio.app.
"""

LAUNCHER = ("#!/bin/sh\n"
            'exec python3 /usr/lib/tui-clock/tui_clock.py "$@"\n')

DESKTOP = """[Desktop Entry]
Type=Application
Name=TUI-CLOCK
Comment=Retro terminal-style desktop widget (clock, timer, themes, ...)
Exec=tui-clock
Terminal=false
Categories=Utility;Clock;
StartupNotify=false
"""


def _ti(name, size, mode, mtime=MTIME, typ=tarfile.REGTYPE):
    ti = tarfile.TarInfo(name)
    ti.size = size
    ti.mode = mode
    ti.mtime = mtime
    ti.uid = ti.gid = 0
    ti.uname = ti.gname = "root"
    ti.type = typ
    return ti


def _add_bytes(tar, name, data: bytes, mode=0o644):
    tar.addfile(_ti(name, len(data), mode), io.BytesIO(data))


def _add_dir(tar, name):
    tar.addfile(_ti(name if name.endswith("/") else name + "/", 0, 0o755,
                    typ=tarfile.DIRTYPE))


def build_data_tar() -> bytes:
    buf = io.BytesIO()
    tar = tarfile.open(fileobj=buf, mode="w")
    total = 0
    for d in ("./usr/", "./usr/bin/", "./usr/lib/", "./usr/lib/tui-clock/",
              "./usr/lib/tui-clock/assets/", "./usr/lib/tui-clock/assets/fonts/",
              "./usr/share/", "./usr/share/applications/"):
        _add_dir(tar, d)

    def add_file(src, dst, mode=0o644):
        nonlocal total
        with open(src, "rb") as f:
            data = f.read()
        total += len(data)
        _add_bytes(tar, dst, data, mode)

    add_file(os.path.join(HERE, "tui_clock.py"),
             "./usr/lib/tui-clock/tui_clock.py")
    for snd in ("tick.mp3", "siren.mp3"):
        p = os.path.join(HERE, snd)
        if os.path.exists(p):
            add_file(p, f"./usr/lib/tui-clock/{snd}")
    fonts_dir = os.path.join(HERE, "assets", "fonts")
    for fn in sorted(os.listdir(fonts_dir)):
        if fn.lower().endswith((".ttf", ".otf")):
            add_file(os.path.join(fonts_dir, fn),
                     f"./usr/lib/tui-clock/assets/fonts/{fn}")
    _add_bytes(tar, "./usr/bin/tui-clock", LAUNCHER.encode(), 0o755)
    total += len(LAUNCHER)
    _add_bytes(tar, "./usr/share/applications/tui-clock.desktop", DESKTOP.encode())
    total += len(DESKTOP)
    tar.close()
    return gzip.compress(buf.getvalue()), max(1, total // 1024)


def build_control_tar(installed_kb) -> bytes:
    buf = io.BytesIO()
    tar = tarfile.open(fileobj=buf, mode="w")
    _add_dir(tar, "./")
    ctrl = CONTROL.format(size=installed_kb).encode()
    _add_bytes(tar, "./control", ctrl, 0o644)
    tar.close()
    return gzip.compress(buf.getvalue())


def _ar_member(name, data: bytes) -> bytes:
    hdr = "{:<16}{:<12}{:<6}{:<6}{:<8}{:<10}`\n".format(
        name, MTIME, 0, 0, "100644", len(data)).encode()
    out = hdr + data
    if len(data) % 2:                      # ar members are 2-byte aligned
        out += b"\n"
    return out


def main():
    data_gz, installed_kb = build_data_tar()
    control_gz = build_control_tar(installed_kb)
    ar = b"!<arch>\n"
    ar += _ar_member("debian-binary", b"2.0\n")
    ar += _ar_member("control.tar.gz", control_gz)
    ar += _ar_member("data.tar.gz", data_gz)
    out_dir = os.path.join(HERE, "dist")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"{PKG}_{VERSION}_all.deb")
    with open(out, "wb") as f:
        f.write(ar)
    print(f"[build_deb] wrote {out}  ({len(ar)/1024:.1f} KB, "
          f"installed ~{installed_kb} KB)")


if __name__ == "__main__":
    main()
