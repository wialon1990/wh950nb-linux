"""Выбор уже сопряжённых WH950NB через BlueZ. Сканирование и сопряжение не запускаются."""

import json
import re
from dataclasses import dataclass
from pathlib import Path

CONF = Path.home() / ".config" / "wh950nb-eq"
DEVICE = CONF / "device.json"
SERVICE = "edf00000-edfe-dfed-fedf-edfedfedfedf"
_selected = None


@dataclass(frozen=True)
class Headset:
    """Проверяем формат идентификаторов до подстановки в D-Bus и WirePlumber."""

    address: str
    adapter: str

    def __post_init__(self):
        """Отклоняем неподходящий адаптер и некорректный Bluetooth-адрес."""
        if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", self.address):
            raise ValueError("Неверный адрес Bluetooth")
        if not re.fullmatch(r"hci[0-9]+", self.adapter):
            raise ValueError("Неверное имя адаптера Bluetooth")

    @property
    def path(self):
        """BlueZ кодирует двоеточия адреса подчёркиваниями в пути объекта."""
        return "/org/bluez/" + self.adapter + "/dev_" + self.address.replace(":", "_")

    @property
    def prefix(self):
        """Суффикс имени аудиовыхода меняется при повторном соединении."""
        return "bluez_output." + self.address.replace(":", "_") + "."


def candidates(objects):
    """Учитываем только сопряжённые устройства этой модели и исключаем BLE-дубликаты."""
    found = []
    for path, props in objects.items():
        p = props.get("org.bluez.Device1", {})
        name = str(p.get("Name", "")).strip().upper()
        if not p.get("Paired") or not re.fullmatch(r"(EDIFIER[ _-]+)?WH950NB", name):
            continue
        if p.get("AddressType") == "random":
            continue
        try:
            item = Headset(str(p["Address"]).upper(), str(path).split("/")[3])
        except (ValueError, IndexError, KeyError):
            continue
        found.append((not p.get("Connected"), item))
    return [item for _, item in sorted(found, key=lambda row: row[0])]


def paired():
    """Запрашиваем список у системной службы Bluetooth один раз при настройке."""
    import dbus

    root = dbus.SystemBus().get_object("org.bluez", "/")
    objects = dbus.Interface(
        root, "org.freedesktop.DBus.ObjectManager"
    ).GetManagedObjects(timeout=3)
    return candidates(objects)


def saved():
    """Отсутствующий или повреждённый файл возвращает пользователя к выбору."""
    try:
        data = json.loads(DEVICE.read_text())
        return Headset(data["address"], data["adapter"])
    except (OSError, KeyError, ValueError, TypeError):
        return None


def choose(dev):
    """Кэшируем выбор на время работы процесса. Адрес остаётся в домашнем каталоге."""
    from audio import atomic

    global _selected
    CONF.mkdir(parents=True, exist_ok=True, mode=0o700)
    if saved() != dev:
        atomic(DEVICE, json.dumps(vars(dev)) + "\n")
    _selected = dev


def current():
    """Не допускаем обращения к произвольному устройству до явного выбора."""
    if _selected is None:
        raise RuntimeError("Сначала выберите WH950NB")
    return _selected


def firmware(version=None):
    """Храним последнее реальное показание только в файле текущей пары."""
    from audio import atomic

    try:
        data = json.loads(DEVICE.read_text())
        if data["address"] != current().address:
            return ""
        if (
            version
            and version != data.get("firmware")
            and re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", version)
        ):
            data["firmware"] = version
            atomic(DEVICE, json.dumps(data) + "\n")
        saved_version = data.get("firmware", "")
        return (
            saved_version
            if re.fullmatch(r"\d{1,3}\.\d{1,3}\.\d{1,3}", saved_version)
            else ""
        )
    except (OSError, ValueError, KeyError, TypeError):
        return ""
