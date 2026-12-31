"""Тесты протокола и обработки звука без подключённого оборудования."""

import unittest
from unittest.mock import patch
import audio, edifier


class FakeSocket:
    """Фрагментируем ответ и запоминаем последний запрос без реальной радиосвязи."""

    def __init__(self, *chunks):
        """Каждый элемент имитирует один вызов recv."""
        self.chunks = iter(chunks)

    def settimeout(self, timeout):
        """Искусственные ответы приходят без задержки."""
        pass

    def recv(self, n):
        """Пустые данные означают закрытие соединения."""
        return next(self.chunks, b"")

    def sendall(self, data):
        """Сохраняем точный кадр для проверки."""
        self.last = data


class HeadsetTest(unittest.TestCase):
    """Чтение и переключение аппаратных режимов."""

    def test_status(self):
        """Раздробленный ответ с ANC корректно разбирается даже после лишнего байта."""
        response = bytes.fromhex("bb ec cc 00 03 8e a4 ad 55")
        sock = FakeSocket(b"\x00" + response[:2], response[2:5], response[5:])
        self.assertEqual(edifier.Reader(sock).get(), 1)
        self.assertEqual(sock.last, bytes.fromhex("aa ec cc 00 00 62"))

    def test_bad_response(self):
        """Отвергаем повреждённый ответ."""
        sock = FakeSocket(bytes.fromhex("bb ec cc 00 03 8e a4 ad 00"))
        with self.assertRaises(edifier.ModeError):
            edifier.Reader(sock).get()

    def test_modes(self):
        """Проверяем список разрешённых команд и четырёх режимов."""
        for i in edifier.MODES:
            packet = edifier.packet(0xC1, bytes([43, i]))
            self.assertEqual(packet[5:7], bytes([142, i ^ 165]))
        for cmd, data in [
            (0xC1, b""),
            (0xC1, bytes([43, 5])),
            (0xC1, bytes([2, 1])),
            (0xFF, b""),
        ]:
            with self.assertRaises(ValueError):
                edifier.packet(cmd, data)

    def test_invalid_version(self):
        """Незнакомой прошивке нельзя отправлять команду записи."""
        frame = bytes.fromhex("bb ec cc 00 03 a5 a4 ad")
        sock = FakeSocket(frame + bytes([sum(frame) & 255]))
        with self.assertRaises(edifier.ModeError):
            edifier.Reader(sock).select(1)
        self.assertEqual(sock.last[2], 0xCC)


class AudioTest(unittest.TestCase):
    """Проверки аудиотракта без изменения звука компьютера."""

    def test_detect_stale_stereo_after_reconnect(self):
        """Обновление после переподключения должно учитывать обе стороны и общий уровень."""
        s = audio.Settings()
        current = audio.Sound(ready=True, controls=audio.parameters(s))
        self.assertTrue(current.matches(s))
        current.controls["midR:Gain"] = -0.5
        self.assertFalse(current.matches(s))
        s.edit(4, -0.5)
        self.assertFalse(current.matches(s))
        current.controls["midL:Gain"] = -0.5
        self.assertTrue(current.matches(s))
        s.gain = 2
        self.assertFalse(current.matches(s))

    def test_stereo(self):
        """Каждый профиль содержит два идентичных набора фильтров."""
        for name in audio.NAMES:
            s = audio.Settings(dict(profile=name))
            self.assertEqual(len(s.levels), 9)
            self.assertEqual(len(audio.parameters(s)), 19)
            for band, *rest in audio.BANDS:
                params = audio.parameters(s)
                self.assertEqual(params[band + "L:Gain"], params[band + "R:Gain"])
        self.assertEqual(audio.parameters(audio.Settings())["edgeR:Gain"], -2.2)

    def test_persistence(self):
        """Смена пресета не стирает ручную настройку."""
        s = audio.Settings()
        s.edit(0, -5.3)
        s.profile = "Джаз"
        r = audio.Settings(s.snapshot())
        r.profile = audio.CUSTOM
        self.assertEqual(r.levels[0], -5.3)
        self.assertEqual(audio.Settings().levels[0], 0)

    def test_limits(self):
        """Чрезмерные уровни ограничиваются перед записью."""
        s = audio.Settings(dict(gain=42))
        s.edit(5, -30)
        self.assertEqual(s.gain, 6)
        self.assertEqual(s.levels[5], -6)

    @patch("audio.run")
    def test_other_output_untouched(self, run):
        """Не изменяем громкость другого активного устройства."""
        audio.set_volume(audio.Sound(raw=6, eq=7, default=5, ready=True), 90)
        run.assert_not_called()

    @patch("audio.set_level")
    def test_volume(self, level):
        """Если достаточно ослабления программного выхода, аппаратная громкость сохраняется."""
        audio.set_volume(
            audio.Sound(raw=6, eq=7, default=7, ready=True, raw_level=0.8), 40
        )
        level.assert_called_once_with(7, 0.5)
