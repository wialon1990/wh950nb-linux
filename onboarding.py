"""Первый запуск и выбор наушников без сохранения чужих устройств."""

import dbus
from gi.repository import Gtk
import device


def select(force=False):
    """Для единственной пары выбор автоматический. Несколько пар различаем по адресу."""
    selected = device.saved()
    if selected and not force:
        device.choose(selected)
        return True
    while True:
        try:
            devices = device.paired()
        except dbus.DBusException:
            devices = []
        if len(devices) == 1:
            device.choose(devices[0])
            return True
        dialog = Gtk.Dialog(title="WH950NB", modal=True)
        dialog.add_button("Отмена", Gtk.ResponseType.CANCEL)
        dialog.add_button("Выбрать" if devices else "Обновить", Gtk.ResponseType.OK)
        box = dialog.get_content_area()
        box.set_border_width(20)
        box.set_spacing(12)
        if devices:
            box.add(Gtk.Label(label="Какие наушники использовать?"))
            combo = Gtk.ComboBoxText()
            for item in devices:
                combo.append_text(f"WH950NB  ·  {item.address[-5:]}  ·  {item.adapter}")
            combo.set_active(0)
            box.add(combo)
        else:
            box.add(
                Gtk.Label(
                    label="Сопрягите Edifier WH950NB в настройках Bluetooth\n"
                    "и нажмите «Обновить»."
                )
            )
        dialog.show_all()
        response = dialog.run()
        index = combo.get_active() if devices else -1
        dialog.destroy()
        if response != Gtk.ResponseType.OK:
            return False
        if index >= 0:
            device.choose(devices[index])
            return True


def problem(detail):
    """Ошибки фонового запуска также должны быть понятны без терминала."""
    message = Gtk.MessageDialog(
        message_type=Gtk.MessageType.ERROR,
        buttons=Gtk.ButtonsType.CLOSE,
        text="Не удалось запустить WH950NB",
    )
    message.format_secondary_text(str(detail))
    message.run()
    message.destroy()
