"""Запуск сборщиков с локального сайта: кнопка открывает окно run.bat — так же, как двойной щелчок по нему.

Работает ли сборщик, видно по файлу-замку: окно сборщика держит его открытым, второй запуск с той же сессией
отключил бы первый, поэтому повторное нажатие ничего не запускает. Сайт в интернете окна на компьютере не открывает.
"""
import os
import time
from pathlib import Path

from serpin_tg.settings import PROJECT, ROOT

NAMES = {"telegram": "Telegram", "whatsapp": "WhatsApp"}
BATS = {"telegram": ROOT / "run.bat", "whatsapp": PROJECT / "whatsapp" / "run.bat"}
LOCKS = {"telegram": ROOT / "data" / "tg.lock", "whatsapp": PROJECT / "whatsapp" / "data" / "wa.lock"}
STARTING = 90  # секунд после нажатия окно считается запускающимся: Python и вход в аккаунт занимают время
_started: dict[str, float] = {}


class Lock:
    """Замок «один сборщик на сессию». Держится, пока открыт файл; закрылось окно — замок снят сам."""

    def __init__(self, path: Path, name: str = "Сборщик"):
        self.path, self.name, self.f = Path(path), name, None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.f.close()
            raise RuntimeError(f"{self.name} уже запущен в другом окне — закройте лишнее окно") from None
        return self

    def __exit__(self, *exc):
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self.f.close()


def running(name: str) -> bool:
    if not LOCKS[name].exists():
        return False
    try:
        with Lock(LOCKS[name]):
            return False
    except RuntimeError:
        return True


def status() -> list[dict]:
    out = []
    for n, title in NAMES.items():
        on = running(n)
        out.append({"key": n, "title": title, "running": on, "starting": not on and time.time() - _started.get(n, 0) < STARTING,
                    "can_start": os.name == "nt" and BATS[n].is_file()})
    return out


def start(names: list[str]) -> list[dict]:
    """Открывает окна выбранных сборщиков; уже работающие и только что запущенные пропускает."""
    if os.name != "nt":
        raise RuntimeError("запуск окон с сайта работает только в Windows")
    for n in names:
        if n not in NAMES:
            raise ValueError(f"нет сборщика {n}")
    for s in status():
        if s["key"] in names and s["can_start"] and not s["running"] and not s["starting"]:
            os.startfile(str(BATS[s["key"]]))  # noqa: S606 — свой файл проекта, путь не из запроса
            _started[s["key"]] = time.time()
    return status()
