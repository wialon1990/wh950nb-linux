"""Девять полос стереоэквалайзера и управление маршрутом PipeWire для WH950NB."""

import os
import json
import math
import subprocess
import tempfile
from pathlib import Path
from dataclasses import dataclass, field
import bundle
from device import current, CONF

STATE = CONF / "profiles.json"
LUA = CONF / "rock-blues.lua"
SINK = "eq.wh950nb.rock_blues"
OUT = "eq.wh950nb.to_headphones"
# Полка на 125 Гц и два колокольных фильтра на 230 и 4800 Гц задают базовый профиль.
BANDS = (
    ("sub", 55, 0.93, "peaking"),
    ("low", 125, 0.707, "lowshelf"),
    ("body", 230, 0.95, "peaking"),
    ("warm", 500, 1.05, "peaking"),
    ("mid", 1000, 1.10, "peaking"),
    ("voice", 2400, 1.15, "peaking"),
    ("edge", 4800, 1.30, "peaking"),
    ("air", 8000, 1.15, "peaking"),
    ("top", 13000, 0.707, "highshelf"),
)
MAIN = "Рок и блюз"
CUSTOM = "Мой звук"
PRESETS = {
    MAIN: [0, -1.5, -0.7, 0, 0, 0, -2.2, 0, 0],
    "Рок": [0.4, -0.8, -0.9, 0, 0.5, 0.7, -1.9, 0.3, 0.4],
    "Блюз": [-0.5, -1.6, -0.5, 0.4, 0.8, 0.3, -2.4, -0.4, 0.3],
    "Метал": [0, -1.1, -1.2, -0.4, 0.3, 0.6, -2.5, -0.6, 0.5],
    "Джаз": [-0.3, -1.2, -0.3, 0.2, 0.5, 0, -1.7, 0.5, 0.9],
    "Ровный": [0.0] * 9,
}
NAMES = [*PRESETS, CUSTOM]


def bounded(x, lo, hi):
    """Отбрасываем NaN и бесконечность перед записью чисел в граф."""
    x = float(x)
    if not math.isfinite(x):
        raise ValueError("Неверный уровень")
    return round(max(lo, min(hi, x)), 1)


class Settings:
    """Храним пользовательские полосы отдельно от неизменяемых предустановок."""

    def __init__(self, data=None):
        """Проверяем число полос, имена профилей и пределы регуляторов."""
        data = data or {}
        self.alerts = data.get("alerts", True) is True
        self.separate = data.get("separate", True) is True
        self.bank = "anc" if data.get("bank") == "anc" else "plain"
        self.restore(data)
        # При миграции с 1.0 оба режима наследуют последнюю кривую пользователя.
        self.banks = {}
        for key in ("anc", "plain"):
            self.restore(data.get("banks", {}).get(key, data))
            self.banks[key] = self.tuning()
        self.restore(data)

    def restore(self, data):
        """Загружаем только кривую и усиление, не меняя общие предпочтения."""
        self.profile = data.get("profile", MAIN)
        if self.profile not in NAMES:
            self.profile = MAIN
        self.custom = [bounded(x, -6, 6) for x in data.get("custom", PRESETS[MAIN])]
        if len(self.custom) != len(BANDS):
            raise ValueError("Неверное число полос")
        self.gain = bounded(data.get("gain", 3.5), -6, 6)

    @classmethod
    def load(cls):
        """При первом запуске или ошибке чтения используем базовый профиль."""
        try:
            return cls(json.loads(STATE.read_text()))
        except (OSError, ValueError, TypeError, AttributeError):
            return cls()

    @property
    def levels(self):
        """Возвращаем уровни выбранной предустановки либо ручного профиля."""
        return PRESETS.get(self.profile, self.custom)

    def edit(self, band, value):
        """Копируем текущую кривую в «Мой звук», не изменяя саму предустановку."""
        self.custom = self.levels.copy()
        self.custom[band] = bounded(value, -6, 6)
        self.profile = CUSTOM

    def tuning(self):
        """Фиксируем независимую копию регуляторов активного режима."""
        return dict(profile=self.profile, custom=self.custom.copy(), gain=self.gain)

    def switch(self, mode):
        """Обычный режим и прозрачность используют одну кривую, ANC и ветер другую."""
        key = "anc" if mode in (1, 3) else "plain"
        if not self.separate or mode not in (1, 2, 3, 4) or self.bank == key:
            return False
        self.banks[self.bank] = self.tuning()
        self.bank = key
        self.restore(self.banks[key])
        return True

    def snapshot(self):
        """Запоминаем и неактивный профиль для следующего подключения."""
        banks = {k: dict(v, custom=v["custom"].copy()) for k, v in self.banks.items()}
        banks[self.bank] = self.tuning()
        return dict(
            **self.tuning(),
            bank=self.bank,
            banks=banks,
            alerts=self.alerts,
            separate=self.separate,
        )


def atomic(path, content):
    """Переименование в пределах каталога исключает чтение недописанного файла."""
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as target:
            target.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def parameters(settings):
    """Передаём одинаковое усиление в оба канала и один общий стереолимитер."""
    data = {
        f"{b[0]}{ch}:Gain": v for ch in "LR" for b, v in zip(BANDS, settings.levels)
    }
    data["peak:Input gain (dB)"] = settings.gain
    return data


def graph(settings):
    """Собираем цепочки бикуадратных фильтров в порядке частот для каналов L и R."""
    nodes, links = [], []
    for channel, port in [("L", 1), ("R", 2)]:
        for i, ((band, hz, q, kind), v) in enumerate(zip(BANDS, settings.levels)):
            name = band + channel
            nodes.append(
                f"      {{ type = builtin name = {name} label = bq_{kind}\n"
                f'        control = {{ "Freq" = {hz}.0 "Q" = {q} "Gain" = {v:.1f} }} }}'
            )
            dest = (
                BANDS[i + 1][0] + channel + ":In"
                if i + 1 < len(BANDS)
                else f"peak:Input {port}"
            )
            links.append(f'      {{ output = "{name}:Out" input = "{dest}" }}')
    # Сохраняем совместимость с локальным фильтром первой версии.
    plugin = CONF / "fast_lookahead_limiter_1913.so"
    if not plugin.is_file():
        plugin = Path("/usr/lib/ladspa/fast_lookahead_limiter_1913.so")
    if not plugin.is_file():
        raise FileNotFoundError("Отсутствует стереолимитер")
    nodes.append(f"""      {{ type = ladspa name = peak label = fastLookaheadLimiter
        plugin = {json.dumps(str(plugin), ensure_ascii=False)}
        control = {{ "Input gain (dB)" = {settings.gain:.1f} "Limit (dB)" = -1.0 "Release time (s)" = 0.16 }}
      }}""")
    body = "\n".join(
        ["    nodes = [", *nodes, "    ]", "    links = [", *links, "    ]"]
    )
    return (
        bundle.read("filter.lua.in")
        .replace("@PREFIX@", current().prefix)
        .replace("@FILTERS@", body)
    )


def persist(settings):
    """Обновляем граф следующего запуска и редактируемый JSON профиля."""
    atomic(LUA, graph(settings))
    atomic(STATE, json.dumps(settings.snapshot(), ensure_ascii=False, indent=2) + "\n")


def run(*args, timeout=4):
    """Запускаем утилиту без оболочки и ограничиваем время ожидания."""
    return subprocess.run(
        args, capture_output=True, check=True, timeout=timeout, text=True
    ).stdout


@dataclass
class Sound:
    """Снимок идентификаторов, громкости и активных параметров аудиовыходов."""

    raw: int = 0
    eq: int = 0
    default: int = 0
    codec: str = ""
    quality: str = ""
    rate: int = 0
    volume: int = 0
    mute: bool = False
    ready: bool = False
    serial: int = 0
    raw_level: float = 0
    eq_level: float = 1
    controls: dict = field(default_factory=dict, repr=False)

    def matches(self, settings):
        """Сравниваем все 18 регуляторов и усиление с сохранённым профилем."""
        return self.ready and all(
            self.controls.get(name) == value
            for name, value in parameters(settings).items()
        )


def snapshot():
    """Получаем выход, кодек и параметры из одного снимка pw-dump."""
    nodes = json.loads(run("pw-dump"))
    info = Sound()
    names = {}
    controls = {}
    default = ""
    target = ""
    for obj in nodes:
        if (
            obj["type"].endswith(":Metadata")
            and obj.get("props", {}).get("metadata.name") == "default"
        ):
            for item in obj.get("metadata", []):
                if item.get("key") == "default.audio.sink":
                    data = item.get("value", {})
                    if isinstance(data, str):
                        data = json.loads(data)
                    default = data.get("name", "")
        if obj["type"].endswith(":Device"):
            prop = obj["info"]["props"]
            if prop.get("device.name") == "bluez_card." + current().address.replace(
                ":", "_"
            ):
                info.quality = prop.get("bluez5.a2dp.ldac.quality", "")
        if not obj["type"].endswith(":Node"):
            continue
        node = obj["info"]
        prop = node["props"]
        name = prop.get("node.name", "")
        if name == OUT:
            target = prop.get("target.object")
        if prop.get("media.class") != "Audio/Sink":
            continue
        idx = obj["id"]
        names[name] = idx
        values = node["params"].get("Props") or [{}]
        controls[idx] = dict(
            values[0], params=[v for p in values for v in p.get("params", [])]
        )
        if (
            name.startswith(current().prefix)
            and prop.get("api.bluez5.profile") == "a2dp-sink"
        ):
            info.raw = idx
            info.codec = prop.get("api.bluez5.codec", "").upper().replace("_", " ")
            formats = (
                node["params"].get("Format") or node["params"].get("EnumFormat") or [{}]
            )
            rate = formats[0].get("rate")
            if isinstance(rate, int):
                info.rate = rate
        if name == SINK:
            info.eq = idx
            info.serial = prop.get("object.serial", 0)
    info.default = names.get(default, 0)
    info.ready = bool(
        info.raw
        and info.eq
        and names.get(target) == info.raw
        and "topR:Gain" in controls[info.eq].get("params", [])
    )
    if info.ready:
        params = controls[info.eq]["params"]
        info.controls = dict(zip(params[::2], params[1::2]))

    def level(idx):
        """Переводим линейный коэффициент PipeWire в кубическую шкалу wpctl."""
        return min(
            1.0, max(controls.get(idx, {}).get("channelVolumes", [1])) ** (1 / 3)
        )

    info.raw_level = level(info.raw)
    info.eq_level = level(info.eq)
    filtered = info.default == info.eq and info.ready
    info.volume = round(100 * info.raw_level * (info.eq_level if filtered else 1))
    info.mute = bool(
        controls.get(info.raw, {}).get("mute", False)
        or filtered
        and controls.get(info.eq, {}).get("mute", False)
    )
    return info


def set_level(idx, value):
    """Ограничиваем системный уровень диапазоном от тишины до 100 процентов."""
    run("wpctl", "set-volume", str(idx), f"{max(0, min(1, value)):.5f}")


def set_volume(info, percent):
    """Делим общую громкость между аппаратным и виртуальным выходом."""
    if not info.raw or info.default not in (info.raw, info.eq):
        return
    target = max(0, min(100, percent)) / 100
    if info.default == info.raw:
        set_level(info.raw, target)
    elif info.ready:
        # Сохраняем аппаратный уровень, пока хватает регулировки виртуального выхода.
        if target <= info.raw_level and info.raw_level > 0:
            set_level(info.eq, target / info.raw_level)
        else:
            set_level(info.raw, target)
            set_level(info.eq, 1)
    if info.mute and percent > 0:
        if info.default == info.eq:
            run("wpctl", "set-mute", str(info.eq), "0")
        run("wpctl", "set-mute", str(info.raw), "0")


def live(info, settings):
    """Применяем только регуляторы, не пересоздавая звуковой граф."""
    if not info.ready:
        return
    # При переподключении ID может перейти другому узлу. Сверяем имя и серийный номер.
    details = run("wpctl", "inspect", str(info.eq))
    if (
        f'node.name = "{SINK}"' not in details
        or f'object.serial = "{info.serial}"' not in details
    ):
        raise RuntimeError("Аудиовыход изменился")
    command = " ".join(f'"{k}" {v:.1f}' for k, v in parameters(settings).items())
    run(
        "pw-cli", "set-param", str(info.eq), "Props", "{ params = [ " + command + " ] }"
    )


def select(enable):
    """Переключаем системный выход, сохраняя уровень и режим без звука."""
    info = snapshot()
    if not info.raw or enable and not info.ready:
        raise RuntimeError("Стереовыход пока не готов")
    device = info.eq if enable else info.raw
    # При переходе на прямой выход сохраняем произведение обоих уровней.
    # Возвращаем виртуальную громкость к 100% после изменения маршрута.
    if not enable and info.default == info.eq:
        if info.mute:
            run("wpctl", "set-mute", str(info.raw), "1")
        if info.eq_level < 1:
            set_level(info.raw, info.raw_level * info.eq_level)
    run("wpctl", "set-default", str(device))
    if not enable and info.default == info.eq:
        if info.eq_level < 1:
            set_level(info.eq, 1)
        if info.mute:
            run("wpctl", "set-mute", str(info.eq), "0")
