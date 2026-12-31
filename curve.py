"""График уровней эквалайзера для мыши, колеса и клавиатуры."""

import math
import cairo
from gi.repository import Gtk, Gdk, Pango, PangoCairo
from audio import BANDS, bounded


def color(ctx, rgb, alpha=1):
    """Преобразуем шестнадцатеричный цвет в нормированные компоненты Cairo."""
    ctx.set_source_rgba(*[int(rgb[i : i + 2], 16) / 255 for i in (0, 2, 4)], alpha)


def db(x):
    """Показываем знак усиления и десятичную запятую в русской подписи."""
    return f"{x:+.1f}".replace(".", ",").replace("-", "−") if x else "0"


class Curve(Gtk.DrawingArea):
    """Точки показывают настройки полос. Соединяющая линия служит ориентиром."""

    def __init__(self, settings, changed):
        """Подписываем область рисования на события мыши и клавиатуры."""
        super().__init__()
        self.settings, self.changed = settings, changed
        self.drag = False
        self.active = None
        self.focus = 4
        self.set_size_request(540, 214)
        self.set_can_focus(True)
        self.set_hexpand(True)
        self.get_accessible().set_name(
            "Эквалайзер. Стрелки влево и вправо выбирают частоту, вверх и вниз изменяют усиление."
        )
        self.set_tooltip_text(
            "Тяните точку вверх или вниз. Двойной щелчок сбрасывает полосу. Стрелки и колесо меняют уровень."
        )
        self.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
            | Gdk.EventMask.LEAVE_NOTIFY_MASK
            | Gdk.EventMask.SCROLL_MASK
            | Gdk.EventMask.SMOOTH_SCROLL_MASK
        )
        for name, cb in [
            ("draw", self.paint),
            ("button-press-event", self.press),
            ("button-release-event", self.release),
            ("motion-notify-event", self.move),
            ("leave-notify-event", self.leave),
            ("scroll-event", self.scroll),
            ("key-press-event", self.key),
        ]:
            self.connect(name, cb)
        self.connect("focus-out-event", lambda *_: self.queue_draw())

    def geometry(self):
        """Отступы оставляют место для подписей у крайних значений."""
        w, h = self.get_allocated_width(), self.get_allocated_height()
        return 51, (w - 78) / 8, 31, (h - 66) / 12

    def hit(self, x):
        """Выбираем ближайшую полосу по горизонтальной координате."""
        x0, dx, _, _ = self.geometry()
        return max(0, min(8, round((x - x0) / dx)))

    def setlevel(self, i, value):
        """Не создаём лишнюю запись профиля при совпадении округлённых значений."""
        v = bounded(value, -6, 6)
        if self.settings.levels[i] != v:
            self.settings.edit(i, v)
            self.changed()
            self.queue_draw()

    def point(self, event):
        """Переводим вертикальное положение указателя из пикселей в децибелы."""
        _, _, y0, dy = self.geometry()
        if dy > 0:
            self.setlevel(self.focus, 6 - (event.y - y0) / dy)

    def press(self, widget, event):
        """Фиксируем полосу на всё перетаскивание или обнуляем её правой кнопкой."""
        if event.button not in (1, 3):
            return False
        self.grab_focus()
        self.focus = self.active = self.hit(event.x)
        if event.button == 3 or event.type == Gdk.EventType._2BUTTON_PRESS:
            self.drag = False
            self.setlevel(self.focus, 0)
        else:
            _, _, y0, dy = self.geometry()
            if y0 - 8 <= event.y <= y0 + 12 * dy + 8:
                self.drag = True
                self.point(event)
        self.queue_draw()
        return True

    def release(self, *_):
        """Завершаем редактирование при отпускании кнопки."""
        self.drag = False
        return True

    def move(self, widget, event):
        """При перетаскивании полоса остаётся выбранной даже при смещении вбок."""
        self.active = self.focus if self.drag else self.hit(event.x)
        if self.drag:
            self.point(event)
        if self.get_window():
            self.get_window().set_cursor(
                Gdk.Cursor.new_from_name(self.get_display(), "ns-resize")
            )
        self.queue_draw()

    def leave(self, *_):
        """Убираем подсветку, когда указатель выходит за границы графика."""
        if not self.drag:
            self.active = None
        self.queue_draw()

    def scroll(self, widget, event):
        """Поддерживаем дискретное колесо и плавную прокрутку тачпада."""
        self.active = self.focus = self.hit(event.x)
        amount = {Gdk.ScrollDirection.UP: 0.5, Gdk.ScrollDirection.DOWN: -0.5}.get(
            event.direction
        )
        if amount is None:
            amount = -event.get_scroll_deltas()[2] * 0.5
        self.setlevel(self.focus, self.settings.levels[self.focus] + amount)
        return True

    def key(self, widget, ev):
        """Стрелками выбираем частоту и уровень. Клавиша 0 обнуляет полосу."""
        k = ev.keyval
        if k in (Gdk.KEY_Left, Gdk.KEY_Right):
            self.focus = max(0, min(8, self.focus + (1 if k == Gdk.KEY_Right else -1)))
        elif k in (Gdk.KEY_Up, Gdk.KEY_Down):
            self.setlevel(
                self.focus,
                self.settings.levels[self.focus] + (0.5 if k == Gdk.KEY_Up else -0.5),
            )
        elif k in (Gdk.KEY_Delete, Gdk.KEY_BackSpace, Gdk.KEY_0):
            self.setlevel(self.focus, 0)
        else:
            return False
        self.active = None
        self.queue_draw()
        return True

    def paint(self, widget, c):
        """Рисуем сетку, подписи, плавную линию и точки редактирования."""
        x0, dx, y0, dy = self.geometry()
        w, h = self.get_allocated_width(), self.get_allocated_height()
        chosen = (
            self.active
            if self.active is not None
            else (self.focus if self.has_focus() else None)
        )

        def text(x, y, string, rgb, weight="Medium", size=12):
            """Выравниваем надписи по центру с учётом их размера в Pango."""
            layout = self.create_pango_layout(string)
            layout.set_font_description(
                Pango.FontDescription.from_string(f"Ubuntu Sans {weight} {size}px")
            )
            a, b = layout.get_pixel_size()
            color(c, rgb)
            c.move_to(round(x - a / 2), round(y - b / 2))
            PangoCairo.show_layout(c, layout)

        for value in (6, 3, 0, -3, -6):
            y = y0 + (6 - value) * dy
            color(c, "485759" if value == 0 else "303a3e")
            c.set_line_width(1)
            c.move_to(32, round(y) + 0.5)
            c.line_to(w - 8, round(y) + 0.5)
            c.stroke()
            text(
                11,
                y,
                f"{value:+d}".replace("-", "−") if value else "0",
                "9caeaf",
                size=11,
            )
        points = []
        for i, value in enumerate(self.settings.levels):
            x = x0 + i * dx
            y = y0 + (6 - value) * dy
            points.append((x, y))
            color(
                c, "76e4c1" if i == chosen else "303a3e", 0.53 if i == chosen else 0.78
            )
            c.move_to(round(x) + 0.5, y0)
            c.line_to(round(x) + 0.5, y0 + 12 * dy)
            c.stroke()
            f = BANDS[i][1]
            label = str(f) if f < 1000 else f"{f / 1000:g}к".replace(".", ",")
            text(x, h - 13, label, "95f2d0" if i == chosen else "c2cacc", size=13)
            text(
                x,
                10,
                db(value),
                "a1f6d7" if i == chosen or value else "95a4a9",
                "SemiBold",
                13,
            )
        c.move_to(*points[0])
        for (x, y), (x2, y2) in zip(points, points[1:]):
            c.curve_to(x + dx * 0.46, y, x2 - dx * 0.46, y2, x2, y2)
        path = c.copy_path()
        c.line_to(points[-1][0], y0 + 12 * dy)
        c.line_to(x0, y0 + 12 * dy)
        c.close_path()
        g = cairo.LinearGradient(0, y0, 0, y0 + 12 * dy)
        g.add_color_stop_rgba(0, 0.27, 0.86, 0.67, 0.30)
        g.add_color_stop_rgba(1, 0.27, 0.86, 0.67, 0.008)
        c.set_source(g)
        c.fill()
        c.append_path(path)
        color(c, "81e5c2")
        c.set_line_width(2.4)
        c.stroke()
        for i, (x, y) in enumerate(points):
            if i == chosen:
                color(c, "88efcc", 0.20)
                c.arc(x, y, 14, 0, 2 * math.pi)
                c.fill()
            color(c, "162729")
            c.arc(x, y, 6, 0, 2 * math.pi)
            c.fill_preserve()
            color(c, "a2ffdf" if i == chosen else "7ae3bc")
            c.set_line_width(3)
            c.stroke()
        return True
