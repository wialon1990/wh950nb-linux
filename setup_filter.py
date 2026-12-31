"""Устанавливаем персональный стереофильтр без root и без правок /etc."""

import shutil
import time
from pathlib import Path

import audio

UNIT = Path.home() / ".config/systemd/user/wh950nb-eq.service"
SERVICE = """[Unit]
Description=WH950NB stereo equalizer
After=pipewire.service wireplumber.service
PartOf=pipewire.service

[Service]
Type=simple
ExecStart=/usr/bin/wpexec %h/.config/wh950nb-eq/rock-blues.lua
Restart=on-failure
RestartSec=4
Slice=session.slice

[Install]
WantedBy=pipewire.service
"""


def ensure(settings):
    """При первом запуске создаём службу. Повторное открытие окна не прерывает звук."""
    root = audio.CONF
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    old = audio.LUA.read_text() if audio.LUA.exists() else ""
    if old and (audio.SINK not in old or "fastLookaheadLimiter" not in old):
        raise RuntimeError("Обнаружен другой фильтр в каталоге WH950NB")
    if UNIT.exists() and "wh950nb-eq/rock-blues.lua" not in UNIT.read_text():
        raise RuntimeError("Имя wh950nb-eq.service занято другой службой")
    if not shutil.which("wpexec"):
        raise RuntimeError("Требуется WirePlumber 0.4 с wpexec")
    desired = audio.graph(settings)
    fresh = not UNIT.exists()
    changed = old != desired
    if fresh:
        UNIT.parent.mkdir(parents=True, exist_ok=True)
        audio.atomic(UNIT, SERVICE)
    # При обновлении сохраняем пользовательские полосы и прежний маршрут.
    info = audio.snapshot() if changed or fresh else None
    if changed:
        if old and not (root / "before-controller.lua").exists():
            shutil.copy2(audio.LUA, root / "before-controller.lua")
        audio.persist(settings)
    # В уже работающей цепочке с теми же регуляторами перезапуск
    # оборвал бы музыку. Обновлённый шаблон подхватится со службой.
    if changed and not fresh and info.matches(settings):
        return
    try:
        if fresh:
            audio.run("systemctl", "--user", "daemon-reload")
            audio.run("systemctl", "--user", "enable", UNIT.name)
        audio.run("systemctl", "--user", "restart" if changed else "start", UNIT.name)
        if info and info.raw:
            for _ in range(24):
                time.sleep(0.25)
                status = audio.snapshot()
                if status.ready:
                    if info.default == info.eq or (fresh and info.default == info.raw):
                        audio.run("wpctl", "set-default", str(status.eq))
                    break
            else:
                raise RuntimeError("Стереофильтр не появился в PipeWire")
    except Exception:
        # При ошибке обновления возвращаем прежний рабочий граф.
        if old and changed:
            audio.atomic(audio.LUA, old)
            audio.run("systemctl", "--user", "restart", UNIT.name)
        raise
