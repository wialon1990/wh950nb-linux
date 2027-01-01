#!/usr/bin/python3
"""Окно WH950NB, системный индикатор и диспетчер фоновых операций GTK."""

import os
from dataclasses import replace
import sys
import time
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import audio
import bundle
import device
import indicator
import features
import ldac
import setup_filter
from edifier import MODES, noise

# Рабочий стол использует статический значок. Трей получает динамический SVG.
ICON = indicator.icon_path(True, 100)
PHOTO = audio.CONF / "headphones.svg"
HIDE_PERCENT = audio.CONF / "hide-percent"
AUTO = Path.home() / ".config/autostart/wh950nb.desktop"
ID = "local.wh950nb.Control"
# При обновлении с ранней локальной сборки typelib может уже быть в профиле.
LEGACY = Path.home() / ".local/share/wh950nb/resources"
if (LEGACY / "AyatanaAppIndicator3-0.1.typelib").is_file() and os.geteuid() != 0:
    os.environ["GI_TYPELIB_PATH"] = os.pathsep.join(
        filter(None, (os.environ.get("GI_TYPELIB_PATH"), str(LEGACY)))
    )
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("PangoCairo", "1.0")
gi.require_version("AyatanaAppIndicator3", "0.1")
from gi.repository import Gtk, Gdk, GdkPixbuf, Gio, GLib, AyatanaAppIndicator3 as Ind
import dbus
import dbus.mainloop.glib
from curve import Curve, db
import onboarding

V = Gtk.Orientation.VERTICAL
H = Gtk.Orientation.HORIZONTAL
CENTER = Gtk.Align.CENTER


def style(w, cls, active=True):
    """Включаем или снимаем CSS-класс без пересоздания виджета."""
    if active:
        w.get_style_context().add_class(cls)
    else:
        w.get_style_context().remove_class(cls)
    return w


def label(s, cls=None):
    """Создаём подпись с выравниванием по левому краю."""
    l = Gtk.Label(label=s, xalign=0)
    return style(l, cls) if cls else l


def pack(parent, w, expand=False):
    """Добавляем элемент в контейнер и возвращаем его для дальнейшей настройки."""
    parent.pack_start(w, expand, expand, 0)
    return w


def row(box, spacing=10):
    """Располагаем элементы горизонтально в порядке добавления."""
    return pack(box, Gtk.Box(orientation=H, spacing=spacing))


def card(box, spacing=12):
    """Объединяем связанные регуляторы в вертикальную секцию."""
    return style(pack(box, Gtk.Box(orientation=V, spacing=spacing)), "card")


def action(text, callback, icon=None, cls=None, tip=None):
    """Кнопка вызывает обработчик без передачи служебного аргумента GTK."""
    w = Gtk.Button()
    if text:
        w.set_label(text)
    if icon:
        w.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON))
        w.set_always_show_image(True)
    if cls:
        style(w, cls)
    if tip:
        w.set_tooltip_text(tip)
    w.connect("clicked", lambda *_: callback())
    w.set_valign(CENTER)
    return w


def slider(parent, title, lo, hi, step, cb, icon):
    """Числовая подпись вынесена за пределы шкалы, чтобы ползунок не менял ширину."""
    line = row(parent, 12)
    pack(line, Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
    caption = pack(line, label(title))
    caption.set_size_request(96, -1)
    s = pack(line, Gtk.Scale.new_with_range(H, lo, hi, step), True)
    s.set_draw_value(False)
    s.get_accessible().set_name(title)
    s.connect("value-changed", lambda w: cb(w.get_value()))
    out = pack(line, label("", "level"))
    out.set_xalign(1)
    out.set_size_request(74, -1)
    return s, out


def make_auto(active):
    """Настраиваем запуск в трее только для текущего пользователя."""
    if active:
        AUTO.parent.mkdir(exist_ok=True, parents=True)
        audio.atomic(
            AUTO,
            f"""[Desktop Entry]
Type=Application
Name=WH950NB
Comment=Управление наушниками в системном трее
Exec={bundle.desktop_exec()} --tray
Icon={ICON}
X-GNOME-Autostart-enabled=true
X-GNOME-Autostart-Delay=4
""",
        )
    else:
        AUTO.unlink(missing_ok=True)


class DevicePane(Gtk.Box):
    """Отдельная вкладка настроек электроники наушников и качества передачи."""

    def __init__(self, ctrl):
        """Карточки разделяют фильтры наушников, параметры Bluetooth и автоматизацию."""
        super().__init__(orientation=V, spacing=12)
        self.ctrl = ctrl
        self.groups = {}
        self.block = False
        hardware = card(self, 12)
        title = row(hardware)
        pack(title, label("Звук наушников", "heading"), True)
        self.version = pack(title, label("Прошивка —", "secondary"))
        self.sync = pack(
            title,
            action(
                "",
                ctrl.details,
                "view-refresh-symbolic",
                "slim",
                "Прочитать настройки с наушников",
            ),
        )
        self.buttons(hardware, "scene", "Режим", features.SCENES)
        self.buttons(hardware, "preset", "Встроенный EQ", features.PRESETS)
        self.buttons(hardware, "level", "Сила ANC", {n: str(n) for n in range(1, 9)})
        self.groups["preset"][4].set_tooltip_text(
            "Выбрать пользовательский пресет, сохранённый в наушниках через приложение Edifier."
        )
        self.groups["scene"][2].set_tooltip_text(
            "В зависимости от ревизии это режим кино или пространственного звука."
        )
        self.hint = pack(hardware, label("", "secondary"))
        self.hint.set_line_wrap(True)
        wireless = card(self, 10)
        title = row(wireless)
        pack(title, label("Bluetooth", "heading"), True)
        self.quality = pack(title, label("", "level"))
        self.buttons(wireless, "quality", "LDAC, кбит/с", ldac.QUALITIES)
        for b in self.groups["quality"].values():
            b.set_tooltip_text(
                "Перезапустит WirePlumber. Звук может ненадолго прерваться."
            )
        line = row(wireless)
        pack(line, label("Подключение к двум устройствам"), True)
        self.dual = pack(line, self.toggle("dual", "Два устройства"))
        self.dual.set_tooltip_text(
            "Изменение Multipoint может прервать связь. Переподключите WH950NB, если потребуется."
        )
        schedule = card(self, 11)
        top = row(schedule)
        pack(top, label("Автоматизация", "heading"), True)
        self.left = pack(top, label("", "secondary"))
        self.timer_row = row(schedule, 7)
        self.timer_key = None
        self.timer_options(1)
        for key, text in [
            ("separate", "Раздельные профили эквалайзера с ANC и без него"),
            ("alerts", "Предупреждать о заряде на 20% и 10%"),
        ]:
            line = row(schedule)
            pack(line, label(text), True)
            setattr(self, key, pack(line, self.toggle(key, text)))

    def buttons(self, parent, key, title, values, line=None):
        """Проставляем индексы явно, чтобы перевод надписей не влиял на протокол."""
        line = line if line is not None else row(parent, 7)
        caption = pack(line, label(title))
        caption.set_size_request(118, -1)
        group = pack(line, Gtk.Box(orientation=H, spacing=5), True)
        group.set_homogeneous(True)
        self.groups[key] = {}
        for value, text in values.items():
            button = action(text, lambda v=value: self.select(key, v), cls="option")
            button.get_accessible().set_name(title + " " + text)
            self.groups[key][value] = pack(group, button, True)

    def timer_options(self, group):
        """Список интервалов приходит из профиля прошивки конкретного экземпляра."""
        if self.timer_key == group:
            return
        self.timer_key = group
        for child in self.timer_row.get_children():
            child.destroy()
        values = {0: "Выкл.", **{m: str(m) for m in features.MINUTES.get(group, ())}}
        self.buttons(None, "timer", "Таймер, мин", values, self.timer_row)
        self.timer_row.show_all()

    def toggle(self, key, title):
        """Переключатель подтверждает фактический результат вместо догадки по нажатию."""
        w = Gtk.Switch()
        w.set_valign(CENTER)
        w.get_accessible().set_name(title)
        w.connect("state-set", lambda _, v: self.select(key, int(v)))
        return w

    def select(self, key, value):
        """Локальные изменения и команды устройства идут по независимым каналам."""
        if self.block:
            return False
        c = self.ctrl
        if key in ("alerts", "separate"):
            setattr(c.settings, key, bool(value))
            if key == "separate":
                c.settings.switch(c.mode)
            c.change()
            c.status()
        elif key == "quality":
            c.set_quality(value)
        else:
            c.details(key, value)
        return True

    def show_state(self):
        """Режимы с отсутствующим или устаревшим ответом недоступны для записи."""
        c = self.ctrl
        s = c.hardware
        self.block = True
        self.timer_options(s.timer_group or 1)
        cached = c.last_firmware + " · ранее" if c.last_firmware else "—"
        self.version.set_text("Прошивка  " + (s.firmware or cached))
        self.sync.set_sensitive(c.connected and not c.busy and not c.reloading)
        active = (
            c.connected
            and not c.busy
            and not c.connecting
            and not c.writing
            and not c.reloading
        )
        for key, buttons in self.groups.items():
            value = c.quality if key == "quality" else getattr(s, key)
            enabled = (
                not c.reloading and not c.busy
                if key == "quality"
                else active and value is not None
            )
            if key == "level":
                enabled = enabled and c.mode == 1
            if key == "timer":
                enabled = enabled and s.timer_group in features.MINUTES
            for num, b in buttons.items():
                b.set_sensitive(enabled)
                style(b, "chosen", value == num and (key != "level" or c.mode == 1))
        self.dual.set_sensitive(active and s.dual is not None)
        for w, v in [
            (self.dual, s.dual),
            (self.alerts, c.settings.alerts),
            (self.separate, c.settings.separate),
        ]:
            w.set_active(bool(v))
            w.set_state(bool(v))
        self.hint.set_text(
            "Нет подключения. Включите WH950NB рядом с компьютером."
            if not c.connected
            else "Читаю настройки…"
            if c.busy
            else "Включите шумоподавление на вкладке «Звук», чтобы менять его силу."
            if c.mode != 1
            else "Наушники не сообщили уровень ANC. Нажмите обновление."
            if s.level is None
            else "Встроенный EQ действует вместе с эквалайзером на компьютере."
        )
        self.quality.set_text(
            "Применяю настройку…"
            if c.reloading
            else ldac.caption(c.sound, c.quality)
            if c.sound.codec
            else "После подключения A2DP"
        )
        self.left.set_text(
            ("До выключения · " + str(s.timer) + " мин")
            if s.timer
            else "Таймер выключен"
            if s.timer == 0
            else "Таймер недоступен"
        )
        self.block = False


class Panel(Gtk.ApplicationWindow):
    """Окно редактирует параметры, а доступ к наушникам поручает контроллеру."""

    def __init__(self, app):
        """Создаём шапку, выбор режима, график и независимый регулятор громкости."""
        super().__init__(application=app, title="WH950NB")
        self.ctrl = app
        self.block = False
        self.set_default_size(774, -1)
        self.set_position(Gtk.WindowPosition.CENTER)
        self.set_icon_from_file(ICON)
        style(self, "deck")
        self.connect("delete-event", lambda *_: self.hide_on_delete())
        self.connect("key-press-event", self.key)
        bar = style(Gtk.HeaderBar(show_close_button=True, title=""), "bar")
        bar.set_decoration_layout(":minimize,close")
        self.set_titlebar(bar)
        bar.pack_start(
            action("", app.preferences, "open-menu-symbolic", "slim", "Меню приложения")
        )
        self.menu_anchor = bar.get_children()[0]
        layout = Gtk.Box(orientation=V, spacing=13)
        # На небольшом экране регуляторы доступны прокруткой.
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_propagate_natural_height(True)
        monitor = (
            Gdk.Display.get_default().get_primary_monitor()
            or Gdk.Display.get_default().get_monitor(0)
        )
        scroll.set_max_content_height(max(420, monitor.get_workarea().height - 108))
        scroll.set_min_content_height(min(720, scroll.get_max_content_height()))
        scroll.add(layout)
        self.add(scroll)
        layout.set_margin_start(22)
        layout.set_margin_end(22)
        layout.set_margin_bottom(16)
        head = row(layout, 17)
        head.set_margin_start(4)
        head.set_margin_end(5)
        head.set_margin_bottom(4)
        pack(
            head,
            Gtk.Image.new_from_pixbuf(
                GdkPixbuf.Pixbuf.new_from_file_at_scale(
                    str(PHOTO) if PHOTO.is_file() else ICON, 85, 85, True
                )
            ),
        )
        title = pack(head, Gtk.Box(orientation=V, spacing=0), True)
        title.set_valign(CENTER)
        pack(title, label("EDIFIER", "brand"))
        pack(title, label("WH950NB", "model"))
        self.subtitle = pack(title, label("Проверяю подключение…", "status"))
        battery = pack(head, Gtk.Box(orientation=V, spacing=3))
        battery.set_valign(CENTER)
        bline = row(battery, 6)
        bline.set_halign(CENTER)
        self.batt = style(pack(bline, Gtk.Image()), "charge")
        self.percent = pack(bline, label("—", "heading"))
        caption = pack(battery, label("Заряд", "secondary"))
        caption.set_xalign(0.5)
        self.connection = pack(
            head, action("Подключить", app.connect_device, "bluetooth-active-symbolic")
        )
        self.notice = pack(layout, label("", "error"))
        self.notice.set_line_wrap(True)
        self.notice.set_no_show_all(True)
        self.stack = pack(layout, Gtk.Stack(), True)
        self.tabs = {}
        nav = Gtk.Box(orientation=H, spacing=5)
        bar.set_custom_title(nav)
        for name, text in [("sound", "Звук"), ("device", "Наушники")]:
            self.tabs[name] = pack(
                nav, action(text, lambda n=name: self.switch_page(n), cls="tab")
            )
        style(self.tabs["sound"], "chosen")
        sound = Gtk.Box(orientation=V, spacing=13)
        self.stack.add_named(sound, "sound")
        self.extra = DevicePane(app)
        self.stack.add_named(self.extra, "device")
        modes = card(sound, 10)
        top = row(modes)
        pack(top, label("Управление шумом", "heading"), True)
        self.mode_status = pack(top, label("", "secondary"))
        self.sync = pack(
            top,
            action(
                "",
                lambda: app.refresh_mode(force=True),
                "view-refresh-symbolic",
                "slim",
                "Считать режим с наушников",
            ),
        )
        choices = row(modes, 8)
        choices.set_homogeneous(True)
        self.modes = {}
        for mode, text in MODES.items():
            b = action(text, lambda m=mode: app.refresh_mode(m), "", "choice")
            self.modes[mode] = pack(choices, b, True)
        eq = card(sound, 12)
        top = row(eq)
        pack(top, label("Эквалайзер", "heading"))
        self.eqstate = pack(top, label("", "secondary"), True)
        pack(
            top,
            action(
                "",
                app.reset,
                "edit-undo-symbolic",
                "slim",
                "Вернуть профиль «Рок и блюз» и усиление +3,5 дБ",
            ),
        )
        self.eq = pack(top, Gtk.Switch())
        self.eq.get_accessible().set_name("Использовать эквалайзер на компьютере")
        self.eq.set_valign(CENTER)
        self.eq.set_tooltip_text(
            "Переключить между эквалайзером и прямым выходом WH950NB"
        )
        self.eq.connect("state-set", self.enable)
        pr = row(eq, 4)
        self.presets = {}
        for name in audio.NAMES:
            b = action(name, lambda n=name: app.preset(n), cls="preset")
            self.presets[name] = pack(pr, b, True)
        self.curve = pack(eq, Curve(app.settings, app.change), True)
        pack(eq, Gtk.Separator(orientation=H))
        self.gain, self.gain_text = slider(
            eq, "Усиление", -6, 6, 0.1, self.on_gain, "multimedia-equalizer-symbolic"
        )
        self.gain.set_tooltip_text(
            "Усиление перед стереолимитером. Предел пиков −1 дБ."
        )

        volume = card(sound, 4)
        self.volume, self.volume_text = slider(
            volume, "Громкость", 0, 100, 1, self.on_volume, "audio-volume-high-symbolic"
        )
        self.profile()
        scroll.show_all()
        bar.show_all()
        self.hide()

    def switch_page(self, page):
        """Сохраняем общую шапку и обновляем настройки при открытии второй вкладки."""
        self.stack.set_visible_child_name(page)
        for name, w in self.tabs.items():
            style(w, "chosen", name == page)
        if page == "device":
            self.ctrl.details()

    def key(self, _, event):
        """Escape скрывает окно. Индикатор и обработка звука остаются активны."""
        if event.keyval == Gdk.KEY_Escape:
            self.hide()
            return True

    def on_gain(self, x):
        """Ограничиваем усиление перед лимитером с точностью до десятой доли дБ."""
        if self.block:
            return
        self.ctrl.settings.gain = audio.bounded(x, -6, 6)
        self.ctrl.change()

    def on_volume(self, x):
        """Сразу показываем положение ползунка, пока PipeWire применяет громкость."""
        if self.block:
            return
        self.volume_text.set_text(f"{round(x)}%")
        self.ctrl.adjust_volume(round(x))

    def enable(self, _, state):
        """Отложим подтверждение переключателя до получения нового аудиомаршрута."""
        if self.block:
            return False
        self.ctrl.route(state)
        return True

    def profile(self):
        """Флаг block предотвращает повторную запись при программном обновлении."""
        s = self.ctrl.settings
        self.block = True
        for name, b in self.presets.items():
            style(b, "chosen", s.profile == name)
        self.gain.set_value(s.gain)
        self.gain_text.set_text(db(s.gain) + " дБ")
        self.curve.queue_draw()
        self.block = False

    def show_mode(self):
        """Во время отправки команды запрещаем повторную смену режима."""
        c = self.ctrl
        for key, w in self.modes.items():
            style(w, "chosen", c.mode == key and c.connected)
            w.set_sensitive(
                c.connected and not c.writing and not c.busy and not c.reloading
            )
        self.sync.set_sensitive(
            c.connected and not c.querying and not c.busy and not c.reloading
        )
        info = c.mode_msg
        if not info and c.mode == 1 and c.hardware.level:
            info = f"Сила ANC  ·  {c.hardware.level} / 8"
        self.mode_status.set_text(info if c.connected else "Нет связи")
        self.extra.show_state()

    def status(self):
        """Согласуем виджеты с последним снимком, не мешая движению ползунка."""
        c = self.ctrl
        inf = c.sound
        self.block = True
        details = []
        if c.connected:
            details = ["Подключено"]
            if inf.codec:
                details.append(ldac.caption(inf, c.quality))
            if inf.rate:
                details.append(f"{inf.rate / 1000:g} кГц".replace(".", ","))
        self.subtitle.set_text("  ·  ".join(details) if details else "Нет подключения")
        style(self.subtitle, "secondary", not c.connected)
        self.percent.set_text(f"{c.power}%" if c.power is not None else "—")
        self.batt.set_from_icon_name(
            f"battery-level-{int(c.power // 10 * 10)}-symbolic"
            if c.power is not None
            else "battery-missing-symbolic",
            Gtk.IconSize.LARGE_TOOLBAR,
        )
        style(self.batt, "low", c.power is not None and c.power <= 20)
        self.connection.set_label(
            "Подождите…"
            if c.connecting
            else "Отключить"
            if c.connected
            else "Подключить"
        )
        self.connection.set_sensitive(not c.connecting and not c.reloading)
        self.show_mode()
        active = bool(inf.ready and inf.eq == inf.default)
        self.eq.set_sensitive(inf.ready and not c.routing and not c.reloading)
        self.eq.set_active(active)
        self.eq.set_state(active)
        current = inf.default != 0 and inf.default in (inf.raw, inf.eq)
        self.eqstate.set_text(
            ("С ANC" if c.settings.bank == "anc" else "Без ANC") + "  ·  Гц / дБ"
            if active and c.settings.separate
            else "Гц  /  дБ"
            if active
            else "Прямой звук"
            if inf.raw and current
            else "Сохранено для WH950NB"
            if not c.connected
            else "Выберите стереовыход WH950NB"
        )
        self.volume.set_sensitive(bool(current))
        if time.monotonic() > c.volume_until:
            self.volume.set_value(inf.volume if current else 0)
            self.volume_text.set_text(
                ("Выкл." if inf.mute else str(inf.volume) + "%") if current else "—"
            )
        self.block = False


def item(menu, text, callback=None):
    """Добавляем пункт меню с необязательным действием."""
    obj = Gtk.MenuItem.new_with_label(text)
    if callback:
        obj.connect("activate", lambda _: callback())
    menu.append(obj)
    return obj


class Tray:
    """Системное меню дублирует ключевые команды окна и показывает заряд."""

    def __init__(self, c):
        """Ayatana экспортирует меню и путь к значку через StatusNotifierItem."""
        self.c = c
        self.tray = Ind.Indicator.new(
            "wh950nb-control", ICON, Ind.IndicatorCategory.HARDWARE
        )
        self.tray.set_title("EDIFIER WH950NB")
        self.tray.set_icon_full(ICON, "WH950NB")
        self.menu = menu = Gtk.Menu()
        self.title = item(menu, "WH950NB", c.open_window)
        menu.connect("show", lambda *_: c.refresh_mode())
        item(menu, "Открыть эквалайзер", lambda: c.open_window("sound"))
        item(menu, "Настройки наушников", lambda: c.open_window("device"))
        self.connect = item(menu, "Подключить", c.connect_device)
        menu.append(Gtk.SeparatorMenuItem())
        self.mode_items = {}
        for m, name in MODES.items():
            self.mode_items[m] = item(menu, name, lambda k=m: c.refresh_mode(k))
        menu.append(Gtk.SeparatorMenuItem())
        self.profile = item(menu, "Профиль")
        self.presets = {}
        submenu = Gtk.Menu()
        for name in audio.NAMES:
            self.presets[name] = item(submenu, name, lambda n=name: c.preset(n))
        self.profile.set_submenu(submenu)
        submenu.show_all()
        self.bypass = item(
            menu, "Эквалайзер", lambda: c.route(c.sound.default != c.sound.eq)
        )
        menu.append(Gtk.SeparatorMenuItem())
        self.show_percent = Gtk.CheckMenuItem.new_with_label("Процент рядом со значком")
        self.show_percent.set_active(not HIDE_PERCENT.is_file())
        self.show_percent.connect("toggled", self.label_changed)
        menu.append(self.show_percent)
        self.autostart = Gtk.CheckMenuItem.new_with_label("Запускать при входе")
        self.autostart.set_active(AUTO.is_file())
        self.autostart.connect("toggled", lambda w: make_auto(w.get_active()))
        menu.append(self.autostart)
        item(menu, "Выйти из приложения", c.exit_app)
        menu.show_all()
        self.tray.set_menu(menu)
        self.tray.set_secondary_activate_target(self.title)
        self.tray.set_status(Ind.IndicatorStatus.ACTIVE)
        self.cache = None
        self.update()

    def label_changed(self, check):
        """Текст процента можно скрыть независимо от заливки и показаний в меню."""
        if check.get_active():
            HIDE_PERCENT.unlink(missing_ok=True)
        else:
            audio.atomic(HIDE_PERCENT, "")
        self.update()

    def update(self):
        """Меняем состояние меню по необходимости, а SVG только при смене заряда или связи."""
        c = self.c
        key = (
            c.connected,
            c.power,
            c.mode,
            c.settings.profile,
            c.sound.codec,
            c.sound.rate,
            c.quality,
            c.sound.quality,
            c.busy,
            c.reloading,
            c.sound.ready,
            c.sound.default,
            c.writing,
            c.connecting,
            c.routing,
            self.show_percent.get_active(),
        )
        if key == self.cache:
            return
        changed = self.cache is None or key[:2] != self.cache[:2]
        self.cache = key
        charge = f"{c.power}%" if c.power is not None else ""
        if changed:
            path = indicator.icon_path(c.connected, c.power)
            self.tray.set_icon_full(path, "WH950NB " + (charge or "· нет данных"))
        caption = charge if self.show_percent.get_active() else ""
        self.tray.set_label(caption, "100%" if caption else "")
        self.title.set_label(
            "  ·  ".join(
                x
                for x in [
                    "WH950NB",
                    charge,
                    ldac.caption(c.sound, c.quality) if c.connected else "Нет связи",
                ]
                if x
            )
        )
        self.connect.set_label("Отключить" if c.connected else "Подключить")
        self.connect.set_sensitive(not c.connecting and not c.reloading)
        for m, w in self.mode_items.items():
            w.set_label(
                ("✓  " if m == c.mode and c.connected else "     ")
                + (MODES[m] if m != 4 else "Обычный режим")
            )
            w.set_sensitive(
                c.connected and not c.writing and not c.busy and not c.reloading
            )
        for n, w in self.presets.items():
            w.set_label(("✓  " if n == c.settings.profile else "     ") + n)
        self.profile.set_label("Профиль · " + c.settings.profile)
        self.bypass.set_label(
            "Выключить эквалайзер"
            if c.sound.default == c.sound.eq and c.sound.eq
            else "Включить эквалайзер"
        )
        self.bypass.set_sensitive(c.sound.ready and not c.routing and not c.reloading)


class Controller(Gtk.Application):
    """Один экземпляр приложения обслуживает и окно, и меню панели."""

    def __init__(self):
        """Сериализуем запись в PipeWire, чтобы быстрые изменения не поменялись местами."""
        super().__init__(
            application_id=ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        )
        self.settings = audio.Settings.load()
        self.pool = ThreadPoolExecutor(max_workers=4)
        self.audioq = ThreadPoolExecutor(max_workers=1)
        self.sound = audio.Sound()
        self.connected = False
        self.power = self.mode = None
        self.mode_msg = ""
        self.checking = self.querying = self.writing = self.connecting = (
            self.routing
        ) = False
        self.volume_until = 0
        self.saved = 0
        self.last_mode = 0
        self.pending = None
        self.generation = 0
        self.last_volume = None
        self.volume_timer = 0
        self.warning_timer = 0
        self.session = 0
        self.seen_filter = None
        self.last_firmware = ""
        self.alarm = features.LowBattery()
        self.hardware = features.Status()
        self.busy = self.reloading = False
        self.quality = "auto"
        self.last_details = 0
        self.tried_ldac = False
        self.bluetoothq = ThreadPoolExecutor(max_workers=1)

    def do_startup(self):
        """Проверяем устройство и службу, затем подписываемся на сигналы BlueZ."""
        Gtk.Application.do_startup(self)
        self.hold()
        self.started = False
        Gtk.Window.set_default_icon_from_file(ICON)
        # do_startup выполняется только в основном экземпляре GTK.
        if "--quit" in sys.argv:
            return
        try:
            if not onboarding.select("--choose-device" in sys.argv):
                return
            self.last_firmware = device.firmware()
            setup_filter.ensure(self.settings)
            self.quality = ldac.preference()
        except Exception as exc:
            logging.exception("Ошибка запуска")
            onboarding.problem(exc)
            return
        self.started = True
        provider = Gtk.CssProvider()
        provider.load_from_data(bundle.read("style.css").encode())
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self.window = Panel(self)
        self.indicator = Tray(self)
        self.bus = dbus.SystemBus()
        self.bus.add_signal_receiver(
            self.property_changed,
            signal_name="PropertiesChanged",
            dbus_interface="org.freedesktop.DBus.Properties",
            path=device.current().path,
            bus_name="org.bluez",
        )
        self.update_bluetooth()
        self.poll()
        GLib.timeout_add_seconds(3, self.tick)
        GLib.timeout_add_seconds(22, self.update_bluetooth)

    def do_command_line(self, cmd):
        """Передаём аргументы второго запуска уже работающему экземпляру."""
        if not self.started:
            self.quit()
            return 0 if "--quit" in sys.argv else 1
        argv = cmd.get_arguments()[1:]
        if "--quit" in argv:
            self.exit_app()
        elif "--toggle" in argv and self.window.get_visible():
            self.window.hide()
        elif "--device" in argv:
            self.open_window("device")
        elif "--tray" not in argv:
            self.open_window()
        return 0

    def open_window(self, page=None):
        """При показе окна обновляем параметры, которые могли измениться на самих наушниках."""
        if page:
            self.window.switch_page(page)
        self.window.show()
        self.window.present()
        self.poll()
        if self.connected and time.monotonic() - self.last_mode > 2:
            self.refresh_mode()

    def preferences(self):
        """Повторно используем меню индикатора в заголовке окна."""
        self.refresh_mode()
        self.indicator.menu.popup_at_widget(
            self.window.menu_anchor,
            Gdk.Gravity.SOUTH_WEST,
            Gdk.Gravity.NORTH_WEST,
            None,
        )

    def perform(self, command, done, error=None, queue=None):
        """Запускаем блокирующую работу в потоке и возвращаем результат в цикл GTK."""

        def finish(future):
            """Вызываем обработчики через idle_add, поскольку GTK работает в главном потоке."""
            try:
                result = future.result()
            except Exception as exc:
                logging.warning("%s: %s", type(exc).__name__, exc)
                if error:
                    GLib.idle_add(error, exc)
                else:
                    GLib.idle_add(
                        self.warn, "Не удалось применить настройку. Повторите попытку."
                    )
            else:
                GLib.idle_add(done, result)

        (queue or self.pool).submit(command).add_done_callback(finish)

    def warn(self, msg=""):
        """Показываем временную ошибку, заменяя ещё не исчезнувшее предупреждение."""
        self.window.notice.set_text(msg)
        self.window.notice.set_visible(bool(msg))
        if self.warning_timer:
            GLib.source_remove(self.warning_timer)
            self.warning_timer = 0
        if msg:

            def clear():
                """Одноразовый таймер скрывает сообщение и освобождает свой идентификатор."""
                self.warning_timer = 0
                self.window.notice.hide()
                return False

            self.warning_timer = GLib.timeout_add_seconds(7, clear)
        return False

    def status(self):
        """Передаём один и тот же снимок окну и трею."""
        self.window.status()
        self.indicator.update()

    def property_changed(self, interface, values, invalidated):
        """Обрабатываем только сигналы BlueZ, способные изменить связь или заряд."""
        if interface in ("org.bluez.Battery1", "org.bluez.Device1"):
            if (
                "Percentage" in values
                or "Connected" in values
                or "ServicesResolved" in values
                or "Percentage" in invalidated
            ):
                self.update_bluetooth()
                self.poll()

    def details(self, key=None, value=None):
        """Чтение и подтверждённая запись через один последовательный канал RFCOMM."""
        if not self.connected or self.busy or self.reloading:
            return
        self.busy = True
        self.last_details = time.monotonic()
        session = self.session
        self.status()

        def execute():
            """Ни один запрос из предыдущего подключения не должен изменить новую пару."""
            if session != self.session or not self.connected:
                return None
            if key is None:
                return features.inspect()
            return features.change(key, value)

        def finish(result):
            """Публикуем значения только после ответа устройства."""
            self.busy = False
            if session == self.session and self.connected:
                if isinstance(result, features.Status):
                    if key and not result.firmware:
                        # При выборе уже активного значения возвращается сокращённый ответ.
                        updates = dict(mode=result.mode, level=result.level)
                        updates[key] = getattr(result, key)
                        result = replace(self.hardware, **updates)
                    if result.firmware and result.firmware != self.last_firmware:
                        self.last_firmware = device.firmware(result.firmware)
                    self.hardware = result
                    self.last_mode = time.monotonic()
                    self.accept_mode(result.mode)
                    self.mode_msg = ""
                else:
                    # После сбоя старые параметры могут расходиться с состоянием пары.
                    self.hardware = features.Status()
                    self.warn(
                        "Нет подтверждения от WH950NB. Закройте Edifier ConneX и обновите настройки."
                    )
                    if key:
                        GLib.timeout_add(1400, self.details)
            self.status()

        self.perform(execute, finish, finish, self.bluetoothq)

    def accept_mode(self, value):
        """Меняем профиль только по подтверждению от наушников, включая физическую кнопку."""
        self.mode = value
        if self.settings.switch(value):
            self.change()

    def set_quality(self, value):
        """При смене параметров кодера кратковременно перезапускается WirePlumber."""
        if self.reloading or value == self.quality:
            return
        self.reloading = True
        self.status()

        def finish(result):
            """При восстановлении связи вновь читаем параметры аудиовыхода."""
            self.reloading = False
            self.quality = ldac.preference()
            self.tried_ldac = False
            if isinstance(result, Exception):
                self.warn("Не удалось изменить LDAC. Проверьте службу WirePlumber 0.4.")
            else:
                self.sound = result
            self.update_bluetooth()
            self.poll()

        self.perform(lambda: ldac.configure(value), finish, finish, self.audioq)

    def battery_alert(self):
        """Не повторяем системное уведомление на каждом обновлении индикатора."""
        if self.alarm.check(self.power) and self.settings.alerts:
            notice = Gio.Notification.new(f"WH950NB · заряд {self.power}%")
            notice.set_body("Пора зарядить наушники.")
            notice.set_icon(Gio.ThemedIcon.new("battery-low-symbolic"))
            self.send_notification("wh950nb-low", notice)

    def update_bluetooth(self):
        """При потере связи забываем старый заряд, текущий режим и номер сеанса."""

        def prop(interface, key):
            """Отсутствие Battery1 допустимо сразу после подключения."""
            try:
                return dbus.Interface(
                    self.bus.get_object(
                        "org.bluez", device.current().path, introspect=False
                    ),
                    "org.freedesktop.DBus.Properties",
                ).Get("org.bluez." + interface, key, timeout=1)
            except dbus.DBusException:
                return None

        connected = bool(prop("Device1", "Connected"))
        batt = prop("Battery1", "Percentage") if connected else None
        self.power = int(batt) if batt is not None and 0 <= batt <= 100 else None
        self.battery_alert()
        if self.connected != connected:
            self.session += 1
            self.tried_ldac = False
            if not connected:
                self.sound = audio.Sound()
            self.hardware = features.Status()
            self.last_details = 0
            self.connected = connected
            self.mode = None
            self.mode_msg = ""
            self.last_mode = 0
            if connected:
                GLib.timeout_add(950, self.details)
                GLib.timeout_add(1400, self.poll)
                GLib.timeout_add(4700, self.poll)
        self.status()
        return True

    def tick(self):
        """В фоне опрашиваем PipeWire реже, чем при открытом окне."""
        if (
            self.window.get_visible()
            or time.monotonic() - getattr(self, "last_poll", 0) > 24
        ):
            self.poll()
        if self.connected and not self.busy and not self.querying:
            now = time.monotonic()
            if (
                self.window.get_visible()
                and self.window.stack.get_visible_child_name() == "device"
                and now - self.last_details > 24
            ):
                self.details()
            elif self.settings.separate and now - self.last_mode > 21:
                self.refresh_mode()
        return True

    def poll(self):
        """Не запускаем два чтения звукового графа одновременно."""
        self.last_poll = time.monotonic()
        if not self.checking:
            self.checking = True

            def finish(result):
                """Обнаруживаем заново созданный фильтр и возвращаем сохранённые настройки."""
                self.checking = False
                self.sound = result
                # Одна попытка на подключение, чтобы не спорить с выбором
                # пользователя в системном меню и не мешать голосовым звонкам.
                if (
                    self.connected
                    and not self.tried_ldac
                    and not self.reloading
                    and self.quality != "auto"
                    and result.raw
                ):
                    self.tried_ldac = bool(result.codec)
                    if result.codec and result.codec != "LDAC":
                        self.perform(
                            ldac.prefer_ldac,
                            lambda _: self.poll(),
                            lambda _: self.warn("Профиль LDAC недоступен."),
                            self.audioq,
                        )
                # После переподключения wpexec может загрузить граф начала сеанса.
                # Восстанавливаем правки один раз на каждый новый выход.
                if not result.ready:
                    self.seen_filter = None
                elif self.seen_filter != result.serial:
                    self.seen_filter = result.serial
                    if not result.matches(self.settings):
                        self.change()
                self.status()

            self.perform(audio.snapshot, finish, lambda e: finish(audio.Sound()))
        if (
            self.connected
            and self.window.get_visible()
            and time.monotonic() - self.last_mode > 14
        ):
            self.refresh_mode()
        return False

    def refresh_mode(self, mode=None, force=False):
        """Читаем режим или запускаем его смену с последующей проверкой ответа."""
        if not self.connected:
            return False
        if self.busy or self.reloading:
            return False
        if self.querying:
            if mode:
                self.pending = mode
            return False
        if not mode and not force and time.monotonic() - self.last_mode < 3:
            return False
        self.querying = True
        self.writing = bool(mode)
        self.mode_msg = "Переключаю…" if mode else ("" if self.mode else "Проверяю…")
        self.last_mode = time.monotonic()
        self.window.show_mode()
        self.indicator.update()
        gen = self.session

        def finish(value):
            """Игнорируем запоздалый ответ предыдущего сеанса подключения."""
            self.querying = self.writing = False
            if self.session == gen and self.connected:
                previous = self.mode
                if value:
                    self.accept_mode(value)
                    if value != previous:
                        self.hardware = replace(self.hardware, mode=value, level=None)
                        if value == 1:
                            GLib.timeout_add(450, self.details)
                self.mode_msg = "" if value else "Нет ответа · повторите"
                if not value and (mode or force):
                    self.warn(
                        "Проверьте связь с WH950NB и закройте приложение Edifier на телефоне, если оно открыто."
                    )
            self.window.show_mode()
            self.indicator.update()
            pending, self.pending = self.pending, None
            if pending and self.session == gen:
                self.refresh_mode(pending)

        self.perform(
            lambda: noise(mode) if self.session == gen else None,
            finish,
            lambda e: finish(None),
            self.bluetoothq,
        )
        return False

    def connect_device(self):
        """Переключаем соединение только с выбранной сопряжённой парой."""
        if self.connecting:
            return
        self.connecting = True
        want = not self.connected
        self.status()

        def execute():
            """Ограничиваем время ожидания выключенных наушников."""
            return audio.run(
                "bluetoothctl",
                "--timeout",
                "12",
                "connect" if want else "disconnect",
                device.current().address,
                timeout=15,
            )

        def finish(_):
            """Считаем результатом фактическое состояние BlueZ после команды."""
            self.connecting = False
            self.update_bluetooth()
            self.poll()
            if want and not self.connected:
                self.warn(
                    "Включите наушники рядом с компьютером и повторите подключение."
                )
            elif not want and self.connected:
                self.warn("Не удалось отключить WH950NB.")

        self.perform(execute, finish, finish)

    def route(self, enabled):
        """Переключаем вывод между прямым стереосигналом и фильтром."""
        if self.routing:
            return
        self.routing = True

        def finish(result):
            """При отказе возвращаем переключатель в подтверждённое состояние."""
            self.routing = False
            if isinstance(result, Exception):
                self.warn("Стереовыход WH950NB пока недоступен.")
            else:
                self.sound = result
            self.status()

        def execute():
            """Даём менеджеру сеанса время переместить активные потоки."""
            audio.select(enabled)
            time.sleep(0.13)
            return audio.snapshot()

        self.perform(execute, finish, finish, self.audioq)

    def preset(self, name):
        """Смена предустановки сохраняет пользовательские полосы и общее усиление."""
        self.settings.profile = name
        self.change()

    def reset(self):
        """Возвращаем исходное усиление и профиль рок-музыки и блюза."""
        self.settings.gain = 3.5
        self.preset(audio.MAIN)

    def change(self):
        """Объединяем серию событий движения мыши в одну запись настроек."""
        self.window.profile()
        self.indicator.update()
        if self.saved:
            GLib.source_remove(self.saved)
        self.generation += 1
        self.saved = GLib.timeout_add(75, self.flush)

    def flush(self):
        """Фиксируем копию настроек до передачи в рабочий поток."""
        self.saved = 0
        snap = audio.Settings(self.settings.snapshot())
        gen = self.generation

        def apply():
            """Пропускаем устаревшую запись, если пользователь уже передвинул точку дальше."""
            if gen != self.generation:
                return
            audio.persist(snap)
            info = audio.snapshot()
            if info.ready:
                audio.live(info, snap)
            elif info.raw:
                raise RuntimeError("Нет фильтра")

        self.perform(
            apply,
            lambda _: None,
            lambda e: self.warn("Профиль не применён. Проверьте службу эквалайзера."),
            self.audioq,
        )
        return False

    def adjust_volume(self, x):
        """Ограничиваем частоту команд громкости во время перетаскивания."""
        self.last_volume = x
        self.volume_until = time.monotonic() + 0.75
        if self.volume_timer:
            GLib.source_remove(self.volume_timer)
        self.volume_timer = GLib.timeout_add(45, self.set_volume)

    def set_volume(self):
        """Перед записью проверяем, что активным остался выход WH950NB."""
        self.volume_timer = 0
        x = self.last_volume

        def execute():
            """Не применяем промежуточные значения из очереди к другому выходу."""
            info = audio.snapshot()
            if (
                x != self.last_volume
                or not info.default
                or info.default not in (info.raw, info.eq)
            ):
                return
            audio.set_volume(info, x)

        self.perform(execute, lambda _: None, None, self.audioq)
        return False

    def exit_app(self):
        """Сохраняем незавершённое редактирование перед удалением значка."""
        if self.saved:
            GLib.source_remove(self.saved)
            self.flush()
        self.indicator.tray.set_status(Ind.IndicatorStatus.PASSIVE)
        self.quit()


def main():
    """Встраиваем системные сигналы BlueZ в главный цикл GTK."""
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    GLib.set_prgname(ID)
    GLib.set_application_name("WH950NB")
    return Controller().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
