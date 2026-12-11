"""СЕРПІН · сборщик Telegram. Запуск: py -3.11 tg.py --help (из папки tg) или py -3.11 tg\\tg.py … (из Serpyn_0.3)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == "__main__":
    from serpin_tg.settings import ConfigError

    try:
        from serpin_tg.cli import main
        main()
    except ConfigError as e:
        sys.stdout.reconfigure(encoding="utf-8")
        print(f"Ошибка настройки: {e}")
        raise SystemExit(2)
