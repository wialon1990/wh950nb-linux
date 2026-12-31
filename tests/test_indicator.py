"""Проверки геометрии значка, состояний батареи и выбора устройства без Bluetooth."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import device
import indicator


class ChargeTest(unittest.TestCase):
    """Контракт значка проверяется по разметке SVG без графического сервера."""

    def test_fill(self):
        """Полоса растёт монотонно и заканчивается на нижней кромке диска."""
        for percent in range(101):
            svg = ElementTree.fromstring(indicator.render(True, percent))
            rect = svg.find("./{*}rect")
            self.assertAlmostEqual(float(rect.get("height")), 0.94 * percent)
            self.assertAlmostEqual(float(rect.get("y")) + float(rect.get("height")), 97)

    def test_thresholds(self):
        """Янтарная и красная заливка включаются именно на граничных значениях."""
        for low, high in [(10, 11), (25, 26)]:
            self.assertNotEqual(indicator.palette(low), indicator.palette(high))

    def test_missing(self):
        """Отключение исключает показ последнего заряда, неизвестный заряд отличим от нуля."""
        self.assertEqual(indicator.render(False, 99), indicator.render(False, None))
        self.assertNotEqual(indicator.render(False, None), indicator.render(True, None))
        self.assertNotEqual(indicator.render(True, None), indicator.render(True, 0))

    def test_cache(self):
        """GNOME должен увидеть новое имя значка при смене процента."""
        with (
            tempfile.TemporaryDirectory() as folder,
            patch("indicator.CACHE", Path(folder)),
        ):
            path = indicator.icon_path(True, 80)
            self.assertEqual(path, indicator.icon_path(True, 80))
            self.assertNotEqual(path, indicator.icon_path(True, 79))
            self.assertEqual(Path(path).read_text(), indicator.render(True, 80))


class DeviceTest(unittest.TestCase):
    """Идентификаторы в фикстурах синтетические, наушники для тестов не нужны."""

    def test_paired_only(self):
        """Не используем BLE-копии, другие модели и несопряжённые устройства."""
        devices = {}
        for i, changes in enumerate(
            [
                {},
                {"Name": "W820NB"},
                {"Paired": False},
                {"AddressType": "random"},
                {"Connected": True},
            ]
        ):
            item = dict(
                Name="EDIFIER WH950NB", Address=f"00:00:00:00:00:{i:02d}", Paired=True
            )
            item.update(changes)
            devices[f"/org/bluez/hci2/dev_{i}"] = {"org.bluez.Device1": item}
        items = device.candidates(devices)
        self.assertEqual([item.address[-2:] for item in items], ["04", "00"])
        self.assertEqual(items[0].path, "/org/bluez/hci2/dev_00_00_00_00_00_04")

    def test_invalid_device(self):
        """Конфигурация не допускает произвольных выражений вместо имени узла."""
        with self.assertRaises(ValueError):
            device.Headset("*", "hci0")
        with self.assertRaises(ValueError):
            device.Headset("00:00:00:00:00:00", "hci0/dev")

    def test_save(self):
        """Адрес хранится только в закрытом конфигурационном файле пользователя."""
        with tempfile.TemporaryDirectory() as tmp, patch("device._selected", None):
            path = Path(tmp) / "device.json"
            with patch("device.CONF", Path(tmp)), patch("device.DEVICE", path):
                chosen = device.Headset("00:00:00:00:00:01", "hci1")
                device.choose(chosen)
                self.assertEqual(device.saved(), chosen)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
