"""Сборка СЕРПІН для передачи другому человеку: py -3.11 pack.py → папка peredacha, два архива (без данных и с данными).

В архив не попадают: .env (ключи), сессии Telegram и WhatsApp (вход в аккаунты), архивы и резервные копии, токен бота.
Из копии базы убираются служебные записи аккаунтов (например, список всех групп WhatsApp). В конце — поиск секретов в готовом архиве.
"""
import re
import sqlite3
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "peredacha"
SKIP_DIRS = {"data", "__pycache__", ".pytest_cache", "peredacha", ".git", ".venv", "venv", "node_modules", ".vscode", ".idea"}
SKIP_FILES = {"pack.py", "launch.json", "settings.local.json"}
TOKEN = re.compile(rb"\b\d{8,10}:[A-Za-z0-9_-]{33,}|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}|sk-ant-[\w-]{20,}|sb_secret_\w+")
SECRET_KEY = re.compile(r"(KEY|TOKEN|HASH|PASSWORD|DATABASE_URL|API_ID|SERVER_URL|SUPABASE_URL|CHAT_ID)$")


def code() -> dict[str, bytes]:
    out = {}
    for p in sorted(ROOT.rglob("*")):
        rel = p.relative_to(ROOT)
        if p.is_dir() or SKIP_DIRS & set(rel.parts[:-1]) or p.name in SKIP_FILES or p.suffix in (".log", ".session", ".sqlite3", ".db", ".pyc"):
            continue
        if p.name.startswith(".env") and p.name != ".env.example" or p.name.startswith("~$"):
            continue
        out[rel.as_posix()] = p.read_bytes()
    s = out["tg/serpin_tg/settings.py"].decode("utf-8")
    s, n = re.subn(r'(NOTIFY_(?:BOT_TOKEN|CHAT_ID): str = )"[^"]*"', r'\1""', s)
    assert n == 2, "settings.py изменился: проверьте, где теперь токен бота"
    out["tg/serpin_tg/settings.py"] = s.encode("utf-8")
    s = out["web/config.js"].decode("utf-8")
    s, n = re.subn(r'((?:supabaseUrl|anonKey): )"[^"]*"', r'\1""', s)
    assert n == 2, "web/config.js изменился: проверьте адрес и ключ"
    out["web/config.js"] = s.encode("utf-8")
    return out


def clean_db(name: str, tmp: Path, *sql: str) -> bytes:
    """Копия базы средствами SQLite (с тем, что ещё не перенесено из журнала), без служебных записей и без следов удалённого."""
    f = tmp / name
    src = sqlite3.connect(f"file:{(ROOT / 'tg/data' / name).as_posix()}?mode=ro", uri=True)
    dst = sqlite3.connect(f)
    src.backup(dst)
    src.close()
    dst.execute("PRAGMA journal_mode=DELETE")
    for q in sql:
        dst.execute(q)
    dst.commit()
    dst.execute("VACUUM")
    assert dst.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    dst.close()
    return f.read_bytes()


def data() -> dict[str, bytes]:
    with tempfile.TemporaryDirectory() as t:
        out = {"tg/data/tg.db": clean_db("tg.db", Path(t), "DELETE FROM sync_state"),
               "tg/data/local_site.db": clean_db("local_site.db", Path(t)),
               # от служебной базы нужны только состояние списков и уже разобранные проекты
               "tg/data/server_copy.db": clean_db("server_copy.db", Path(t), "DELETE FROM kv WHERE key NOT IN ('registry_sources', 'auto_project_seen')")}
    media = ROOT / "tg/data/media"
    for p in media.rglob("*"):
        if p.is_file():
            out["tg/data/media/" + p.relative_to(media).as_posix()] = p.read_bytes()
    return out


def secrets() -> dict[str, bytes]:
    out = {}
    for f in (ROOT / ".env", ROOT / "tg/.env", ROOT / "whatsapp/.env"):
        for line in f.read_text("utf-8").splitlines() if f.is_file() else []:
            k, _, v = line.partition("=")
            v = v.strip().strip("\"'")
            if not line.startswith("#") and SECRET_KEY.search(k.strip()) and len(v) >= 6 and not v.startswith("sqlite"):
                out[k.strip()] = v.encode()
    m = re.search(r'NOTIFY_BOT_TOKEN: str = "([^"]+)"', (ROOT / "tg/serpin_tg/settings.py").read_text("utf-8"))
    if m:
        out["токен бота из settings.py"] = m.group(1).encode()
    return out


def build(name: str, files: dict[str, bytes]) -> Path:
    OUT.mkdir(exist_ok=True)
    z = OUT / f"{name}_{date.today():%Y%m%d}.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as a:
        for k, v in files.items():
            a.writestr(zipfile.ZipInfo(f"SERPIN/{k}", (*date.today().timetuple()[:3], 0, 0, 0)), v, zipfile.ZIP_DEFLATED)
    bad, known = [], secrets()
    with zipfile.ZipFile(z) as a:
        for n in a.namelist():
            b = a.read(n)
            bad += [f"{n}: {k}" for k, v in known.items() if v in b] + ([f"{n}: похоже на ключ"] if TOKEN.search(b) else [])
            if re.search(r"(^|/)\.env$|\.session|whatsapp\.sqlite3", n):
                bad.append(f"{n}: личный файл")
    if bad:
        z.unlink()
        raise SystemExit("Архив не создан, в нём нашлись секреты:\n" + "\n".join(bad))
    print(f"{z.name}: файлов {len(files)}, {z.stat().st_size / 1e6:.1f} МБ, секретов нет (искали {len(known)})")
    return z


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    c = code()
    build("SERPIN_bez_dannyh", c)
    build("SERPIN_s_dannymi", {**c, **data()})
