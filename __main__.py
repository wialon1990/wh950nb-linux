"""Точка входа ELF. Проверку версии можно выполнить даже без графического сеанса."""

import sys
import bundle


def run():
    """Для теста установки проверяем наличие модулей и встроенных данных без Bluetooth."""
    if "--version" in sys.argv:
        print("WH950NB Linux", bundle.VERSION)
        return 0
    if "--help" in sys.argv:
        print(
            "wh950nb [--tray | --device | --toggle | --quit | --choose-device | --version | --check]"
        )
        return 0
    if "--check" in sys.argv:
        import audio
        import indicator
        import edifier
        import features
        import ldac

        if not all(
            (
                bundle.read("style.css"),
                bundle.read("filter.lua.in"),
                audio.BANDS,
                edifier.MODES,
                features.SCENES,
                ldac.QUALITIES,
                indicator.render(True, 50),
            )
        ):
            raise RuntimeError("Ошибка сборки")
        print("WH950NB Linux", bundle.VERSION, "· модули и ресурсы в порядке")
        return 0
    import app

    return app.main()


if __name__ == "__main__":
    sys.exit(run())
