"""СЕРПІН · сборщик WhatsApp. Запуск: py -3.11 wa.py --help (из папки whatsapp) или py -3.11 whatsapp\\wa.py … (из Serpyn_0.3).

Общая часть (локальная база, фильтр, AI, риск, отправка на сервер) — из соседней папки tg.
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tg"))
sys.path.insert(0, str(HERE))

if __name__ == "__main__":
    from serpin_tg.settings import ConfigError

    try:
        from serpin_wa.cli import main
        main()
    except ConfigError as e:
        sys.stdout.reconfigure(encoding="utf-8")
        print(f"Ошибка настройки: {e}")
        raise SystemExit(2)
