"""Регрессии для расширенных функций, без радиосвязи или перезапуска аудиосервера."""

import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from contextlib import contextmanager
import audio
import device
import edifier
import features
import ldac


def sample():
    """Ответы в формате WH950NB группы 43, без адресов и индивидуальных данных."""
    s = features.Status()
    for name, payload in (
        ("caps", "0e 01 01 04 01 01 01 01 00 01 01 01 0f 34"),
        ("firmware", "01 00 06"),
        ("scene", "00 06"),
        ("level", "2b 01 08"),
        ("preset", "03"),
        ("timer", "00 00"),
        ("dual", "02 01"),
    ):
        s = features.parse(s, name, bytes.fromhex(payload))
    return s


class FeatureTest(unittest.TestCase):
    """Управление настройками требует ответа нужной группы и допустимого значения."""

    def test_read(self):
        """Первая пара байтов режима сцены и Multipoint имеет разную структуру."""
        s = sample()
        self.assertEqual(s.firmware, "1.0.6")
        self.assertEqual(
            (s.mode, s.level, s.preset, s.timer_group, s.timer, s.scene, s.dual),
            (1, 8, 3, 1, 0, 0, 1),
        )

    def test_level_limits(self):
        """Никаких расширенных уровней в прозрачности и неизвестных режимах."""
        for value in range(1, 9):
            cmd, payload = features.request(sample(), "level", value)
            self.assertEqual(payload, bytes([43, 1, value]))
            self.assertEqual(edifier.packet(cmd, payload)[2], 0xC1)
        for raw in ("2b 02 08", "2b 01 00", "2b 01 09", "2b 01", "18 01 04"):
            s = features.parse(features.Status(), "level", bytes.fromhex(raw))
            with self.assertRaises(ValueError):
                features.request(s, "level", 6)

    def test_rejected(self):
        """Чужое устройство или неизвестная настройка не дают права на запись."""
        for key, bad in (
            ("level", 9),
            ("timer", 5),
            ("scene", 3),
            ("dual", 2),
            ("preset", 5),
            ("firmware", 1),
        ):
            with self.assertRaises(ValueError):
                features.request(sample(), key, bad)
            with self.assertRaises(ValueError):
                features.request(features.Status(), key, 1)
        for cmd, data in [
            (0x07, b""),
            (0xC6, b"\x01"),
            (0xD1, b"\x00\x00"),
            (0xCE, b""),
            (0xC1, bytes([43, 1, 9])),
        ]:
            with self.assertRaises(ValueError):
                edifier.packet(cmd, data)

    def test_timer(self):
        """Отмена идёт отдельной командой, никогда не посылаем нулевое время."""
        self.assertEqual(features.request(sample(), "timer", 0), (0xD2, b""))
        self.assertEqual(
            features.request(sample(), "timer", 60), (0xD1, bytes([0, 60]))
        )
        self.assertEqual(features.parse(sample(), "timer", bytes([0, 83])).timer, 83)

    def test_allowed(self):
        """Все кнопки формируют только команды из списка разрешённых."""
        for name, values in (
            ("level", range(1, 9)),
            ("scene", features.SCENES),
            ("preset", features.PRESETS),
            ("dual", (0, 1)),
            ("timer", (0, 10, 20, 30, 60, 90)),
        ):
            for v in values:
                packet = edifier.packet(*features.request(sample(), name, v))
                self.assertEqual(packet[-1], sum(packet[:-1]) & 255)

    def test_verify(self):
        """Подтверждение доставки недостаточно, пока уровень не изменился."""

        @contextmanager
        def fake():
            """Макет выдаёт корректный ответ, состояние остаётся прежним."""
            from unittest.mock import Mock

            yield Mock(), sample()

        with (
            patch("features.link", fake),
            patch("features.inspect", return_value=sample()),
            patch("features.time.sleep"),
        ):
            with self.assertRaises(edifier.ModeError):
                features.change("level", 6)

    def test_low_charge(self):
        """После переподключения повторное предупреждение не требуется."""
        alert = features.LowBattery()
        levels = (40, 20, 20, None, 20, 10, 5, 0, 60, 10)
        self.assertEqual([p for p in levels if alert.check(p)], [20, 10, 10])


class TuningTest(unittest.TestCase):
    """Проверяем обновление формата профиля и настройку качества на одной карте."""

    def test_restore(self):
        """Вторая кривая наследует старую, потом изменения независимы."""
        old = dict(profile=audio.CUSTOM, custom=[0.7] * 9, gain=4.5)
        s = audio.Settings(old)
        self.assertTrue(s.switch(1))
        self.assertEqual(s.tuning(), old)
        s.edit(0, -2)
        s.gain = 2
        s = audio.Settings(s.snapshot())
        self.assertTrue(s.switch(4))
        self.assertEqual(s.tuning(), old)
        self.assertTrue(s.switch(3))
        self.assertEqual((s.custom[0], s.gain), (-2, 2))
        s.separate = False
        self.assertFalse(s.switch(4))

    def test_bitrate(self):
        """Фактическая конфигурация имеет приоритет над запрошенным режимом."""
        state = audio.Sound(codec="LDAC", rate=48000, quality="hq")
        self.assertIn("990", ldac.caption(state, "sq"))
        state.rate = 44100
        self.assertIn("909", ldac.caption(state, "hq"))
        state.codec = "SBC"
        self.assertEqual(ldac.caption(state, "hq"), "SBC")
        state.codec = "LDAC"
        state.quality = ""
        self.assertIn("цель 909", ldac.caption(state, "hq"))
        state.rate = 0
        self.assertIn("цель HQ", ldac.caption(state, "hq"))
        state.quality = "auto"
        self.assertEqual("LDAC · Авто", ldac.caption(state, "hq"))

    def test_rule(self):
        """Область действия не затрагивает другую Bluetooth-карту."""
        with patch("device._selected", device.Headset("00:11:22:33:44:55", "hci1")):
            for key in ldac.QUALITIES:
                t = ldac.rule(key)
                self.assertIn("bluez_card.00_11_22_33_44_55", t)
                self.assertNotIn("*", t)
            with self.assertRaises(ValueError):
                ldac.rule("other")

    def test_rollback(self):
        """Неудачный перезапуск WirePlumber возвращает файл из предыдущего состояния."""
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("device._selected", device.Headset("00:11:22:33:44:55", "hci0")),
            patch("ldac.CONFIG", Path(tmp) / "config.lua"),
            patch("audio.snapshot", return_value=audio.Sound()),
            patch("audio.run", side_effect=["0.4.17", RuntimeError("test"), ""]),
        ):
            ldac.CONFIG.write_text(ldac.rule("sq"))
            with self.assertRaises(RuntimeError):
                ldac.configure("hq")
            self.assertEqual(ldac.preference(), "sq")


class CodecTest(unittest.TestCase):
    """Макет профилей PipeWire исключает вмешательство в другие карты и HFP."""

    def test_switch(self):
        """При наличии подтверждённого профиля LDAC выбираем его по индексу карты."""
        import json
        from unittest.mock import call

        headset = device.Headset("00:11:22:33:44:55", "hci0")
        with (
            patch("device._selected", headset),
            patch("audio.snapshot", return_value=audio.Sound(codec="SBC")),
            patch("audio.run") as run,
        ):
            profile = dict(
                name="a2dp-sink", description="A2DP Sink, codec LDAC", index=2
            )
            params = dict(Profile=[dict(name="a2dp-sink-sbc")], EnumProfile=[profile])
            nodes = [
                dict(
                    type="PipeWire:Interface:Device",
                    id=37,
                    info=dict(props={"device.name": ldac.card()}, params=params),
                )
            ]
            run.side_effect = [json.dumps(nodes), f'device.name = "{ldac.card()}"', ""]
            self.assertTrue(ldac.prefer_ldac())
            self.assertIn(call("wpctl", "set-profile", "37", "2"), run.call_args_list)
            params["Profile"] = [dict(name="headset-head-unit")]
            run.side_effect = [json.dumps(nodes)]
            self.assertFalse(ldac.prefer_ldac())

    @patch("audio.run")
    def test_handsfree(self, run):
        """Для телефонных звонков ничего не переключаем."""
        with patch("audio.snapshot", return_value=audio.Sound()):
            self.assertFalse(ldac.prefer_ldac())
        run.assert_not_called()


class DeviceReplyTest(unittest.TestCase):
    """Ответы, отличающиеся от формата проверенной модели, не включают кнопки."""

    def test_unknown_format(self):
        """Индексы без известного формата и повреждённые ответы игнорируются."""
        blank = features.Status()
        for name, data in (
            ("scene", "00 ff"),
            ("dual", "03 01"),
            ("dual", "02 02"),
            ("firmware", "ff ff ff"),
            ("timer", "ff ff"),
            ("preset", "01"),
        ):
            with self.subTest(name=name, data=data):
                self.assertEqual(
                    features.parse(blank, name, bytes.fromhex(data)), blank
                )

    def test_confirm_change(self):
        """Получение подтверждения в другом сеансе завершает запрос без повторной записи."""
        from dataclasses import replace
        from unittest.mock import Mock

        reader = Mock()

        @contextmanager
        def fake():
            """Читаем начальный режим до передачи команды."""
            yield reader, sample()

        expected = replace(sample(), level=7)
        with (
            patch("features.link", fake),
            patch("features.inspect", side_effect=[TimeoutError(), expected]),
            patch("features.time.sleep"),
        ):
            self.assertEqual(features.change("level", 7), expected)
        reader.sock.sendall.assert_called_once_with(
            edifier.packet(0xC1, bytes([43, 1, 7]))
        )

    def test_no_change(self):
        """Повторный выбор текущей силы ANC не отправляет пакет изменения."""
        from unittest.mock import Mock

        reader = Mock()

        @contextmanager
        def fake():
            """Все необходимые данные уже получены при подключении."""
            yield reader, sample()

        with patch("features.link", fake):
            self.assertEqual(features.change("level", 8), sample())
        reader.sock.sendall.assert_not_called()
