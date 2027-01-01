"""Качество кодирования LDAC в WirePlumber 0.4, отдельно для выбранной пары."""

from pathlib import Path
import re
import time
import audio
import device

CONFIG = Path.home() / ".config/wireplumber/bluetooth.lua.d/85-wh950nb-ldac.lua"
MARKER = "-- WH950NB Linux / LDAC v1"
QUALITIES = {"auto": "Авто", "mq": "330", "sq": "660", "hq": "990"}
PROPERTY = "bluez5.a2dp.ldac.quality"


def card():
    """Точное имя из BlueZ без подстановочных знаков."""
    return "bluez_card." + device.current().address.replace(":", "_")


def rule(quality):
    """Подставляем только проверенное имя карты и одно из четырёх значений."""
    if quality not in QUALITIES:
        raise ValueError("Неизвестный режим LDAC")
    return (
        MARKER
        + """
-- Свойство передаётся кодеку при создании карты, до подключения A2DP.
table.insert(bluez_monitor.rules, {
  matches = { { { "device.name", "matches", "%s" } } },
  apply_properties = { ["bluez5.a2dp.ldac.quality"] = "%s" },
})
"""
        % (card(), quality)
    )


def preference():
    """Показываем свой выбор для данного адреса, даже если наушники выключены."""
    if CONFIG.exists():
        text = CONFIG.read_text()
        for quality in QUALITIES:
            if text == rule(quality):
                return quality
    return "auto"


def configure(quality):
    """Меняем только собственный файл и откатываем его при отказе службы."""
    if not re.search(r"\b0\.4\.\d+", audio.run("wireplumber", "--version")):
        raise RuntimeError("Нужен WirePlumber 0.4")
    previous = CONFIG.read_text() if CONFIG.is_file() else None
    if previous is not None and not previous.startswith(MARKER + "\n"):
        raise RuntimeError("Файл LDAC уже используется")
    content = rule(quality)
    before = audio.snapshot()
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    audio.atomic(CONFIG, content)
    try:
        audio.run("systemctl", "--user", "restart", "wireplumber.service", timeout=15)
        time.sleep(0.7)
        audio.run("systemctl", "--user", "is-active", "wireplumber.service")
    except Exception:
        if previous is None:
            CONFIG.unlink(missing_ok=True)
        else:
            audio.atomic(CONFIG, previous)
        audio.run("systemctl", "--user", "restart", "wireplumber.service", timeout=15)
        raise
    # Не меняем выбранный системный выход, если до переключения он был другим.
    if before.raw:
        for _ in range(30):
            after = audio.snapshot()
            if after.ready:
                if before.default in (before.eq, before.raw):
                    desired = after.eq if before.default == before.eq else after.raw
                    if after.default != desired:
                        audio.run("wpctl", "set-default", str(desired))
                break
            time.sleep(0.35)
    return audio.snapshot()


def caption(sound, preference):
    """Уровень кодера не равен измерению битрейта. При 44,1 кГц числа другие."""
    if sound.codec != "LDAC":
        return sound.codec
    active = sound.quality
    if active == "auto":
        return "LDAC · Авто"
    # Если свойство устройства скрыто, можем показать только выбранную цель.
    target = active not in QUALITIES
    quality = preference if target else active
    if quality not in ("mq", "sq", "hq"):
        return "LDAC"
    prefix = "LDAC · цель " if target else "LDAC "
    if sound.rate not in (48000, 96000, 44100, 88200):
        return prefix + quality.upper()
    rates = (
        {"hq": "909", "sq": "606", "mq": "303"}
        if sound.rate in (44100, 88200)
        else QUALITIES
    )
    return f"{prefix}{rates[quality]} кбит/с"


def prefer_ldac():
    """При подключении меняем только стереопрофиль этой пары и только при наличии LDAC."""
    import json

    # Во время разговора HFP не трогаем. У LDAC может быть и имя a2dp-sink
    # без суффикса, поэтому сверяем описание профиля и доступность.
    if audio.snapshot().codec not in ("SBC", "SBC XQ", "AAC"):
        return False
    for obj in json.loads(audio.run("pw-dump")):
        if not obj["type"].endswith(":Device"):
            continue
        info = obj["info"]
        props = info["props"]
        if props.get("device.name") != card():
            continue
        params = info["params"]
        if not any(
            p.get("name", "").startswith("a2dp-sink") for p in params.get("Profile", [])
        ):
            return False
        for p in params.get("EnumProfile", []):
            name = p.get("name", "")
            if not name.startswith("a2dp-sink") or p.get("available") == "no":
                continue
            if "ldac" not in (name + " " + p.get("description", "")).lower():
                continue
            idx = str(obj["id"])
            if f'device.name = "{card()}"' not in audio.run("wpctl", "inspect", idx):
                return False
            audio.run("wpctl", "set-profile", idx, str(int(p["index"])))
            return True
    return False
