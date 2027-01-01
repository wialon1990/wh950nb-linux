"""Управление режимами шума через служебный канал Bluetooth Edifier Connect."""

import socket
import time
from contextlib import closing
import subprocess
import re

from device import current, SERVICE

# Сопоставление проверено на WH950NB, сообщающих группу 43.
GROUP = 43
MODES = {1: "Шумоподавление", 2: "Прозрачность", 3: "Защита от ветра", 4: "Выкл."}
QUERY, SET = 0xCC, 0xC1


class ModeError(Exception):
    """Неподдерживаемая версия, повреждённый ответ или отказ подтверждения."""

    pass


def packet(cmd, payload=b""):
    # В Edifier Connect v2 полезная нагрузка преобразуется побайтно, сумма замыкает кадр.
    """Собираем кадр только после проверки команды и длины поля данных."""
    # Даже при ошибке интерфейса нельзя передать команду сброса или обновления.
    read = cmd in (QUERY, 0xC6, 0xD8, 0xD5, 0x08, 0xD3, 0x7C) and not payload
    mode = (
        cmd == SET and len(payload) == 2 and payload[0] == GROUP and payload[1] in MODES
    )
    gain = (
        cmd == SET
        and len(payload) == 3
        and payload[:2] == bytes([GROUP, 1])
        and 1 <= payload[2] <= 8
    )
    choices = {0xC4: range(5), 0x09: range(3), 0x7D: range(2)}
    choice = cmd in choices and len(payload) == 1 and payload[0] in choices[cmd]
    timer = (
        cmd == 0xD1
        and len(payload) == 2
        and int.from_bytes(payload, "big") in (5, 10, 15, 20, 30, 60, 90, 120, 180)
    )
    if not (read or mode or gain or choice or timer or (cmd == 0xD2 and not payload)):
        raise ValueError("Неизвестная команда")
    buf = bytes((0xAA, 0xEC, cmd, 0, len(payload))) + bytes(x ^ 0xA5 for x in payload)
    return buf + bytes([sum(buf) & 255])


class Reader:
    """Накапливаем фрагменты RFCOMM до получения полного ответа нужной команды."""

    def __init__(self, sock):
        """Буфер принадлежит конкретному соединению."""
        self.buf = bytearray()
        self.sock = sock

    def reply(self, cmd, wait=1.4):
        """Учитываем длину полезной нагрузки, контрольную сумму и общий срок ожидания."""
        deadline = time.monotonic() + wait
        while True:
            while len(self.buf) >= 5:
                if self.buf[0] not in (0xBB, 0xCC) or self.buf[1] != 0xEC:
                    del self.buf[0]
                    continue
                n = 6 + int.from_bytes(self.buf[3:5], "big")
                if n > 4096:
                    raise ModeError("Некорректная длина ответа")
                if len(self.buf) < n:
                    break
                row = self.buf[:n]
                del self.buf[:n]
                if row[-1] != sum(row[:-1]) & 255:
                    raise ModeError("Ошибка проверки ответа")
                if row[2] == cmd:
                    return bytes(x ^ 0xA5 for x in row[5:-1])
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            self.sock.settimeout(remaining)
            part = self.sock.recv(4096)
            if not part:
                raise ModeError("Соединение с наушниками закрыто")
            self.buf.extend(part)

    def get(self):
        """Проверяем группу прошивки до любой команды изменения."""
        self.sock.sendall(packet(QUERY))
        answer = self.reply(QUERY)
        if len(answer) < 2 or answer[0] != GROUP or answer[1] not in MODES:
            raise ModeError("Неизвестная версия режима ANC")
        return answer[1]

    def select(self, mode):
        """Пропускаем повторную установку уже активного режима."""
        previous = self.get()
        if mode is None or mode == previous:
            return previous
        self.sock.sendall(packet(SET, bytes([GROUP, mode])))
        try:
            self.reply(SET, 0.5)
        except TimeoutError:
            pass  # Некоторые прошивки отвечают только на чтение статуса.
        # При смене режима прошивка иногда приостанавливает служебный канал.
        # Закрываем соединение и проверяем состояние отдельным запросом.
        return None


def get_channel():
    # Номер записи найден на проверенной паре. У других ревизий UUID может отличаться.
    """Ищем канал SDP и сверяем UUID служебного интерфейса перед открытием."""
    record = subprocess.run(
        ["sdptool", "get", "--bdaddr", current().address, "0x1000b"],
        capture_output=True,
        text=True,
        timeout=3,
        env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
    )
    channel = re.search(r"Channel:\s*(\d+)", record.stdout)
    if not channel or SERVICE not in record.stdout.lower():
        raise ModeError("Канал управления Edifier недоступен")
    return int(channel[1])


def noise(mode=None):
    """Подтверждаем переключение независимым чтением после паузы прошивки."""
    if mode is not None and mode not in MODES:
        raise ValueError("Неизвестный режим")
    channel = get_channel()
    with closing(
        socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    ) as sock:
        sock.settimeout(2.5)
        sock.connect((current().address, channel))
        value = Reader(sock).select(mode)
    if value is not None:
        return value
    for delay in (0.55, 1.0, 1.4):
        time.sleep(delay)
        try:
            if noise() == mode:
                return mode
        except (OSError, ModeError, subprocess.TimeoutExpired):
            continue
    raise ModeError("Наушники не подтвердили смену режима")
