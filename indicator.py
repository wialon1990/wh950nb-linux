"""Векторный значок с уровнем заряда для Ayatana и предпросмотра в документации.

SVG масштабируется под размер панели и DPI. Каждому состоянию соответствует
стабильный путь, чтобы кэш GNOME корректно замечал смену изображения.
"""

from pathlib import Path

CACHE = Path.home() / ".cache" / "wh950nb" / "icons-v1"

# Толстая дуга и два скошенных амбушюра остаются различимы на 16 пикселях.
HEADSET = """
<g fill="#10171e" stroke="#10171e">
  <path d="M22 60V48a28 28 0 0 1 56 0v12" fill="none" stroke-width="9" stroke-linecap="round"/>
  <rect x="16" y="48" width="22" height="32" rx="9" transform="rotate(-12 27 64)"/>
  <rect x="62" y="48" width="22" height="32" rx="9" transform="rotate(12 73 64)"/>
</g>"""


def palette(percent):
    """Цвет даёт дополнительную подсказку при 25 и 10 процентах."""
    if percent <= 10:
        return "#ff9790", "#ff6257"
    if percent <= 25:
        return "#ffe29d", "#ffad42"
    return "#87ffdc", "#35dca8"


def render(connected, percent, prefix="tray"):
    """Заполняем диск снизу вверх. Нет связи, нет показаний и 0% различаются."""
    level = None if not connected or percent is None else max(0, min(100, int(percent)))
    top, bottom = palette(level if level is not None else 100)
    base = "#9aabb9" if connected else "#a6afb9"
    stroke = top if level is not None else "#e0e6ee"
    fill = ""
    mark = ""
    if level is not None:
        height = 94 * level / 100
        fill = f'<rect x="0" y="{97 - height:.2f}" width="100" height="{height:.2f}" fill="url(#{prefix}-fill)" clip-path="url(#{prefix}-clip)"/>'
        # У нижнего края круга очень мало пикселей. Точка видна даже при 0%.
        if level <= 10:
            mark = '<circle cx="50" cy="64" r="8" fill="#ff5346" stroke="#371513" stroke-width="3"/>'
    elif connected:
        mark = '<path d="M43 45a7 7 0 1 1 10 6q-3 2-3 6m0 10v1" fill="none" stroke="#10171e" stroke-width="6" stroke-linecap="round"/>'
    else:
        mark = '<path d="M23 78L77 22" stroke="#a6afb9" stroke-width="17" stroke-linecap="round"/><path d="M23 78L77 22" stroke="#263345" stroke-width="8" stroke-linecap="round"/>'
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="128" height="128">
<defs>
  <linearGradient id="{prefix}-fill" x1="0" y1="0" x2="0" y2="1">
    <stop stop-color="{top}"/><stop offset="1" stop-color="{bottom}"/>
  </linearGradient>
  <clipPath id="{prefix}-clip"><circle cx="50" cy="50" r="47"/></clipPath>
</defs>
<circle cx="50" cy="50" r="48" fill="{base}" stroke="#17212a" stroke-width="3"/>
{fill}
<circle cx="50" cy="50" r="46" fill="none" stroke="{stroke}" stroke-width="4"/>
{HEADSET}
{mark}
</svg>"""


def icon_path(connected, percent):
    """Сохраняем только встреченные значения, без адресов или истории устройства."""
    from audio import atomic

    state = (
        "offline"
        if not connected
        else "unknown"
        if percent is None
        else str(int(percent))
    )
    path = CACHE / f"wh950nb-{state}.svg"
    text = render(connected, percent)
    CACHE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_file() or path.read_text() != text:
        atomic(path, text)
    return str(path)


def previews():
    """Создаём штатный значок приложения и линейку уровней для README."""
    root = Path(__file__).resolve().parent
    (root / "resources" / "wh950nb.svg").write_text(render(True, 100) + "\n")
    examples = [
        (True, 100, "100%"),
        (True, 65, "65%"),
        (True, 25, "25%"),
        (True, 8, "8%"),
        (True, None, "Нет данных"),
        (False, None, "Нет связи"),
    ]
    pieces = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 780 156" width="780" height="156">',
        '<rect width="780" height="156" rx="22" fill="#11191e"/>',
    ]
    for index, (connected, level, label) in enumerate(examples):
        x = index * 128 + 70
        inner = (
            render(connected, level, f"icon{index}")
            .split(">", 1)[1]
            .rsplit("</svg>", 1)[0]
        )
        pieces.append(f'<g transform="translate({x - 37} 20) scale(.74)">{inner}</g>')
        pieces.append(
            f'<text x="{x}" y="127" font-family="DejaVu Sans, sans-serif" font-size="16" fill="#dbede8" text-anchor="middle">{label}</text>'
        )
    (root / "docs" / "charge.svg").write_text("\n".join(pieces + ["</svg>\n"]))


if __name__ == "__main__":
    previews()
