"""Общий доступ к файлам и команде запуска из каталога проекта и из ELF."""

import sys
from pathlib import Path
from zipimport import zipimporter

VERSION = "1.1.0"
ROOT = Path(__file__).resolve().parent
BUNDLED = isinstance(__loader__, zipimporter)


def read(name):
    """Для собранного приложения zipimport читает текст прямо из бинарника."""
    path = ROOT / name
    if BUNDLED:
        return __loader__.get_data(str(path)).decode("utf-8")
    return path.read_text(encoding="utf-8")


def desktop_exec():
    """Экранируем путь по правилам поля Exec в desktop-файле."""
    target = Path(sys.argv[0]).resolve() if BUNDLED else ROOT / "app.py"
    value = str(target).replace("%", "%%")
    for char in ("\\", '"', "$", chr(96)):
        value = value.replace(char, "\\" + char)
    command = '"' + value.replace("\\", "\\\\") + '"'
    return command if BUNDLED else "/usr/bin/python3 " + command
