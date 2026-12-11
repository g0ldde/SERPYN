"""Тесты WhatsApp работают на временной БД и папках: настоящие data/ и .env не трогаются."""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="serpin_wa_test_"))
os.environ.update({
    "LOCAL_DATABASE_URL": f"sqlite:///{(TMP / 'tg.db').as_posix()}", "DATABASE_URL": "", "SYNC_TO_SERVER": "false",
    "ARCHIVE_DIR": str(TMP / "archive"), "RESULTS_DIR": str(TMP / "results"),
    "BATCH_DIR": str(TMP / "batch"), "TG_SESSION": str(TMP / "session"), "TG_API_ID": "1", "TG_API_HASH": "x",
    "AI_PROVIDER": "manual", "WA_SESSION": str(TMP / "wa.sqlite3"), "ANTHROPIC_API_KEY": "", "PAUSE_BETWEEN_CHATS": "0", "WRITE_BATCH": "2",
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "tg"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from serpin_tg.db import Base, engine, init_db  # noqa: E402


@pytest.fixture()
def fresh():
    from serpin_tg import models  # noqa: F401
    Base.metadata.drop_all(engine)
    init_db()
    yield TMP
