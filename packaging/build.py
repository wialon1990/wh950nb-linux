#!/usr/bin/python3
"""Повторяемая сборка ELF и deb для Ubuntu 24.04 amd64 на системном CPython."""

import hashlib
import os
import platform
import py_compile
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bundle import VERSION

DIST = ROOT / "dist"
PACK = ROOT / "packaging"
# Явный список исключает упаковку профилей, местных ресурсов и содержимого .git.
MODULES = (
    "__main__",
    "app",
    "audio",
    "bundle",
    "curve",
    "device",
    "edifier",
    "features",
    "ldac",
    "indicator",
    "onboarding",
    "setup_filter",
)
DATA = ("filter.lua.in", "style.css")
DEPS = (
    "libc6, libpython3.12t64, python3.12, python3-gi, python3-gi-cairo, "
    "python3-cairo, python3-dbus, gir1.2-gtk-3.0, gir1.2-pango-1.0, "
    "gir1.2-ayatanaappindicator3-0.1, librsvg2-common, bluez, pipewire-bin, "
    "libpipewire-0.3-modules, libspa-0.2-bluetooth, wireplumber (<< 0.5), "
    "swh-plugins, systemd"
)
ELF = DIST / f"wh950nb-{VERSION}-ubuntu24.04-x86_64"
DEB = DIST / f"wh950nb_{VERSION}_amd64.deb"


def command(*args):
    """Сборка останавливается при первой ошибке компилятора или упаковщика."""
    subprocess.run(args, check=True, cwd=ROOT)


def executable(work):
    """Компилируем запускатель и добавляем байт-код с относительными именами."""
    command(
        "cc",
        "-std=gnu11",
        "-O2",
        "-Werror",
        "-Wall",
        "-Wextra",
        "-fstack-protector-strong",
        "-D_FORTIFY_SOURCE=2",
        "-fPIE",
        "-pie",
        "-Wl,-z,relro,-z,now",
        "-s",
        "-I/usr/include/python3.12",
        PACK / "launcher.c",
        "-lpython3.12",
        "-o",
        ELF,
    )
    # Явный ZipInfo фиксирует время, порядок байтов и режим каждого файла.
    with zipfile.ZipFile(ELF, "a") as archive:
        for name in MODULES:
            source = name + ".py"
            out = work / (source + "c")
            py_compile.compile(
                str(ROOT / source),
                str(out),
                dfile=source,
                doraise=True,
                invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
            )
            archive.writestr(
                zipfile.ZipInfo(out.name), out.read_bytes(), zipfile.ZIP_DEFLATED
            )
        for name in DATA:
            archive.writestr(
                zipfile.ZipInfo(name), (ROOT / name).read_bytes(), zipfile.ZIP_DEFLATED
            )
    command(ELF, "--check")


def package(work):
    """Системные зависимости предоставляет APT. Скриптов установки от root нет."""
    folder = work / "package"
    control = folder / "DEBIAN"
    control.mkdir(parents=True)
    (control / "control").write_text(f"""Package: wh950nb
Version: {VERSION}
Architecture: amd64
Homepage: https://github.com/wialon1990/wh950nb-linux
Section: sound
Priority: optional
Maintainer: WH950NB Linux contributors <191754864+wialon1990@users.noreply.github.com>
Depends: {DEPS}
Recommends: gnome-shell-extension-appindicator | plasma-workspace
Description: Unofficial Edifier WH950NB controls for Ubuntu
 Bluetooth noise modes, LDAC settings, device presets, sleep timer,
 battery-aware tray icon and nine-band PipeWire equalizer. Russian interface.
""")
    files = {
        ELF: "bin/wh950nb",
        PACK / "wh950nb.desktop": "share/applications/local.wh950nb.Control.desktop",
        ROOT / "resources/wh950nb.svg": "share/icons/hicolor/scalable/apps/wh950nb.svg",
        ROOT / "LICENSE": "share/doc/wh950nb/copyright",
        ROOT / "README.md": "share/doc/wh950nb/README.md",
    }
    # Добавляем только иллюстрации и ссылки из README, без локальных снимков.
    for filename in (
        "LICENSE",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "docs/cover.svg",
        "docs/charge.svg",
        "docs/download.svg",
        "docs/panel.png",
        "docs/device.png",
    ):
        files[ROOT / filename] = "share/doc/wh950nb/" + filename
    for source, target in files.items():
        out = folder / "usr" / target
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, out)
        out.chmod(0o755 if source == ELF else 0o644)
    command("desktop-file-validate", PACK / "wh950nb.desktop")
    command("dpkg-deb", "--build", "--root-owner-group", "-Zxz", folder, DEB)


def build():
    """Привязываем артефакты к ABI Ubuntu 24.04 и пишем SHA-256 для проверки."""
    if sys.version_info[:2] != (3, 12) or platform.machine() != "x86_64":
        raise SystemExit("Требуется CPython 3.12 x86_64")
    os.environ.setdefault("SOURCE_DATE_EPOCH", "1767225600")
    os.umask(0o022)
    DIST.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as work:
        executable(Path(work))
        package(Path(work))
    sums = "".join(
        f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in (DEB, ELF)
    )
    (DIST / "SHA256SUMS").write_text(sums)
    print(sums, end="")


if __name__ == "__main__":
    build()
