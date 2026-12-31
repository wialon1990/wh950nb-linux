"""Пользовательская установка из исходников. Системные пакеты ставятся отдельно."""

from pathlib import Path
import shutil
import subprocess

import audio
from bundle import ROOT

LOCAL = Path.home() / ".local" / "share"
APP = LOCAL / "wh950nb"
DESKTOP = LOCAL / "applications" / "local.wh950nb.Control.desktop"


def install():
    """Копируем только исполняемые модули, не затрагивая профили и состояние трея."""
    APP.mkdir(parents=True, exist_ok=True)
    for path in ROOT.glob("*.py"):
        if path.name != "install.py":
            shutil.copy2(path, APP / path.name)
    for filename in ("style.css", "filter.lua.in"):
        shutil.copy2(ROOT / filename, APP / filename)
    # Локальное фото первой версии остаётся в домашнем каталоге владельца.
    icon = APP / "resources" / "wh950nb.svg"
    photo = audio.CONF / "headphones.svg"
    if (
        icon.is_file()
        and "data:image/png;base64," in icon.read_text()
        and not photo.exists()
    ):
        audio.CONF.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon, photo)
    icon.parent.mkdir(exist_ok=True)
    shutil.copy2(ROOT / "resources" / "wh950nb.svg", icon)
    DESKTOP.parent.mkdir(parents=True, exist_ok=True)
    text = (ROOT / "packaging/wh950nb.desktop").read_text()
    text = text.replace(
        "Exec=/usr/bin/wh950nb", f'Exec=/usr/bin/python3 "{APP / "app.py"}"'
    )
    audio.atomic(DESKTOP, text.replace("Icon=wh950nb", "Icon=" + str(icon)))
    if shutil.which("desktop-file-validate"):
        subprocess.run(["desktop-file-validate", str(DESKTOP)], check=True)
    print("Панель установлена", DESKTOP)


if __name__ == "__main__":
    install()
