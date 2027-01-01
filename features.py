"""Расширенные настройки WH950NB. Команды записи требуют подтверждённой возможности."""

from dataclasses import dataclass, replace
import socket
import time
from contextlib import contextmanager, closing
import edifier
from device import current

# Группа 52 идентифицируется отдельно от группы ANC 43. Индексы между ними не связаны.
PRESETS = {0: "EDIFIER", 1: "Джаз", 2: "Рок", 3: "Бас", 4: "Свой"}
SCENES = {0: "Музыка", 1: "Игра", 2: "Кино / 3D"}
MINUTES = {
    1: (10, 20, 30, 60, 90),
    2: (5, 15, 30, 60, 180),
    3: (10, 20, 30, 60, 120, 180),
}
READS = {
    "firmware": 0xC6,
    "caps": 0xD8,
    "preset": 0xD5,
    "scene": 0x08,
    "timer": 0xD3,
    "dual": 0x7C,
    "level": 0xCC,
}


@dataclass(frozen=True)
class Status:
    """None означает, что подтверждения нет. Ноль остаётся допустимым значением."""

    firmware: str = ""
    eq_group: int = 0
    timer_group: int = 0
    preset: int | None = None
    scene: int | None = None
    scene_group: int | None = None
    timer: int | None = None
    dual: int | None = None
    dual_group: int | None = None
    mode: int | None = None
    level: int | None = None


def parse(state, name, data):
    """Незнакомые форматы не активируют регуляторы. Сохраняем сведения других команд."""
    if name == "firmware" and len(data) == 3 and data not in (bytes(3), b"\xff" * 3):
        return replace(state, firmware=".".join(map(str, data)))
    if name == "caps" and len(data) >= 14:
        return replace(state, eq_group=data[13], timer_group=data[9])
    if (
        name == "level"
        and len(data) >= 2
        and data[0] == edifier.GROUP
        and data[1] in edifier.MODES
    ):
        level = (
            data[2] if len(data) == 3 and data[1] == 1 and 1 <= data[2] <= 8 else None
        )
        return replace(state, mode=data[1], level=level)
    if name == "timer" and data == b"\x00":
        return replace(state, timer=0)
    if name == "timer" and len(data) == 2:
        value = int.from_bytes(data, "big")
        if value <= 1440:
            return replace(state, timer=value)
    if name == "preset" and data and data[0] in PRESETS and state.eq_group == 52:
        return replace(state, preset=data[0])
    # Для двухбайтового ответа подтверждён только формат группы 6.
    if (
        name == "scene"
        and (len(data) == 1 or (len(data) == 2 and data[1] == 6))
        and data[0] in SCENES
    ):
        return replace(
            state, scene=data[0], scene_group=data[1] if len(data) == 2 else 0
        )
    if name == "dual" and len(data) in (1, 2) and data[-1] in (0, 1):
        if len(data) == 1 or data[0] == 2:
            return replace(
                state, dual=data[-1], dual_group=data[0] if len(data) == 2 else 0
            )
    return state


def request(state, name, value):
    """Строим только разрешённые изменения, не передаём произвольные команды."""
    if state.mode is None or type(value) is not int:
        raise ValueError("Нет подтверждения режима наушников")
    if name == "timer" and state.timer is not None:
        if value == 0:
            return 0xD2, b""
        if value in MINUTES.get(state.timer_group, ()):
            return 0xD1, value.to_bytes(2, "big")
    if (
        name == "preset"
        and state.eq_group == 52
        and state.preset is not None
        and value in PRESETS
    ):
        return 0xC4, bytes([value])
    if name == "scene" and state.scene is not None and value in SCENES:
        return 0x09, bytes([value])
    if name == "dual" and state.dual is not None and value in (0, 1):
        return 0x7D, bytes([value])
    if (
        name == "level"
        and state.mode == 1
        and state.level is not None
        and 1 <= value <= 8
    ):
        return edifier.SET, bytes([edifier.GROUP, 1, value])
    raise ValueError("Наушники не подтвердили поддержку настройки")


@contextmanager
def link():
    """Один сеанс для группы чтений. Проверяем группу ANC до любой записи."""
    channel = edifier.get_channel()
    with closing(
        socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    ) as sock:
        sock.settimeout(2.5)
        sock.connect((current().address, channel))
        reader = edifier.Reader(sock)
        state = read_one(reader, Status(), "level", 1.5)
        if state.mode is None:
            raise edifier.ModeError("Неизвестная версия WH950NB")
        yield reader, state


def read_one(reader, state, name, timeout=0.65):
    """Сопоставляем кадр с конкретным запросом по его коду."""
    cmd = READS[name]
    reader.sock.sendall(edifier.packet(cmd))
    return parse(state, name, reader.reply(cmd, timeout))


def inspect():
    """Устройство может не поддерживать часть запросов. Остальные остаются доступны."""
    with link() as (reader, state):
        for name in ("firmware", "caps", "preset", "scene", "timer", "dual"):
            try:
                state = read_one(reader, state, name)
            except TimeoutError:
                continue
        return state


def change(name, value):
    """Перед записью читаем актуальные возможности, а результат проверяем заново."""
    with link() as (reader, state):
        if name in ("preset", "timer"):
            state = read_one(reader, state, "caps")
        if name != "level":
            state = read_one(reader, state, name)
        cmd, data = request(state, name, value)
        if name != "timer" and getattr(state, name) == value:
            return state
        reader.sock.sendall(edifier.packet(cmd, data))
        try:
            reader.reply(cmd, 0.5)
        except TimeoutError:
            pass
    for delay in (0.45, 0.90, 1.2):
        time.sleep(delay)
        try:
            actual = inspect()
            if getattr(actual, name) == value:
                return actual
        except (OSError, edifier.ModeError):
            continue
    raise edifier.ModeError("Изменение не подтверждено наушниками")


class LowBattery:
    """Уведомляем по одному разу при падении до 20% и до 10%."""

    def __init__(self):
        """До первого показания тревоги нет."""
        self.last = 0

    def check(self, percent):
        """Сброс после зарядки исключает повторы при каждом переподключении."""
        if percent is None:
            return False
        level = 2 if percent <= 10 else 1 if percent <= 20 else 0
        notify = level > self.last
        self.last = level
        return notify
