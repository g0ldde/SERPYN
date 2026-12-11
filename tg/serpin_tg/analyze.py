"""Разбор очереди AI по кнопке на сайте («Очередь на анализ» → «Отправить на анализ»).

Чем анализируется:
  1) Claude API — если в .env есть ANTHROPIC_API_KEY;
  2) иначе Claude Code этого компьютера под вашим входом (claude -p) — без инструментов: он получает только тексты и
     возвращает разметку, файлов и команд у него нет (тексты сообщений — чужие, в них могут быть «инструкции»).
Правила те же, что у /classify-messages: prompts/message_classify.md, признак — только с дословной цитатой.

Одинаковые тексты (рассылка одного приглашения) размечаются один раз, и решение получают все копии — в том числе новые,
если правила с тех пор не менялись: так разметка одинаковая и не тратится лимит.
Пакет записывается сразу после ответа: остановка посередине ничего не теряет. Нет ответа по сообщению — оно остаётся в очереди.
База на время ответа AI не занята: сборщики в это время пишут как обычно.
"""
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select

from serpin_tg import ai, archive, mirror
from serpin_tg.db import session_scope
from serpin_tg.filter import normalize
from serpin_tg.models import Message
from serpin_tg.settings import settings

log = logging.getLogger("serpin.analyze")
TIMEOUT = 300  # секунд на один пакет
FORMAT = ('\n\nВерни только JSON без пояснений и без ```: {"results": [{"i": 0, "msg_class": "invest_call", "confidence": 0.9, "lang": "ru", '
          '"signs": [{"code": "S1", "quote": "дословный фрагмент"}]}]} — по одной записи на каждое сообщение, signs может быть пустым.')


LOGIN_HINT = "Нужен вход в Claude: на компьютере сборщика запустите ai_login.bat в папке Serpyn_0.3 и войдите в браузере"


class NotReady(RuntimeError):
    """Анализировать нечем или нельзя продолжать: текст показывается на сайте как есть."""


# ── Чем анализировать ────────────────────────────────────────────────────────
def find_cli() -> str | None:
    """Claude Code: из .env (CLAUDE_CLI), из PATH, обычная установка, затем тот, что идёт с приложением Claude (самый новый)."""
    if settings.CLAUDE_CLI:
        return settings.CLAUDE_CLI if Path(settings.CLAUDE_CLI).is_file() else None
    found = shutil.which("claude")
    if found:
        return found
    own = Path.home() / ".local" / "bin" / ("claude.exe" if os.name == "nt" else "claude")
    if own.is_file():
        return str(own)
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    hits = []
    for pattern in ("Claude-Data/*/claude-code/*/*/claude.exe", "Packages/Claude_*/LocalCache/Local/Claude-Data/*/claude-code/*/*/claude.exe",
                    "Packages/Claude_*/LocalCache/Roaming/Claude/claude-code/*/claude.exe"):
        hits += [p for p in Path(local).glob(pattern) if p.is_file()]
    return str(max(hits, key=lambda p: p.stat().st_mtime)) if hits else None


def _env() -> dict:
    """Окружение без настроек чужого сеанса Claude и без ключей: работает именно вход пользователя."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))}


def _cli(args: list[str], stdin: str | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    cli = find_cli()
    if not cli:
        raise NotReady("Claude Code на этом компьютере не найден")
    with tempfile.TemporaryDirectory(prefix="serpin_ai_") as empty:  # пустая папка: ни проекта, ни его настроек рядом
        return subprocess.run([cli, *args], input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                              cwd=empty, env=_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


_ready: dict = {"at": 0.0, "value": None}


def engine(fresh: bool = False) -> dict:
    """{"ready", "engine", "hint"} — готов ли анализ. Проверка входа запускает программу, поэтому ответ помнится несколько минут."""
    if settings.ANTHROPIC_API_KEY:
        return {"ready": True, "engine": "Claude API", "hint": None}
    if not fresh and _ready["value"] and time.time() - _ready["at"] < (600 if _ready["value"]["ready"] else 60):
        return _ready["value"]
    if not find_cli():
        v = {"ready": False, "engine": None, "hint": "На компьютере сборщика нет Claude Code. Установите его и войдите в аккаунт или впишите ANTHROPIC_API_KEY в .env"}
    else:
        try:
            r = _cli(["auth", "status"])
            ok = bool(json.loads(r.stdout).get("loggedIn"))
        except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired) as e:
            log.warning("Проверка входа Claude Code: %s", type(e).__name__)
            ok = False
        v = {"ready": ok, "engine": "Claude Code", "hint": None if ok else LOGIN_HINT}
    _ready.update(at=time.time(), value=v)
    return v


def _explain(message: str) -> str:
    s = message.lower()
    if "log in" in s or "login" in s or "authenticat" in s or "api key" in s or "401" in s:
        _ready["value"] = None
        return "Claude не принял ключ: проверьте ANTHROPIC_API_KEY в .env" if settings.ANTHROPIC_API_KEY else LOGIN_HINT
    if "limit" in s or "429" in s or "credit" in s or "quota" in s:
        return "Лимит Claude исчерпан: остальное осталось в очереди, повторите позже"
    return "Claude не ответил: " + re.sub(r"\s+", " ", message).strip()[:200]


def label() -> str:
    """Чем размечено: модель и версия правил (меняется вместе с файлом prompts/message_classify.md)."""
    rules = hashlib.sha1(ai.PROMPT.read_bytes()).hexdigest()[:6]
    return f"{settings.CLAUDE_MODEL_FAST}{'' if settings.ANTHROPIC_API_KEY else ' (Claude Code)'} · {rules}"


SAME_TEXT_MIN = 40  # короче («Супер», «Новый вывод») — смысл зависит от разговора, такие не объединяются


def same_key(x: Message) -> str | None:
    """Ключ одинаковых сообщений: текст без эмодзи, знаков и регистра. Ответ на чужое сообщение — всегда отдельно."""
    if x.reply_to_msg_id:
        return None
    k = " ".join(re.findall(r"\w+", normalize(x.text)))
    return k if len(k) >= SAME_TEXT_MIN else None


def _known(db, mark: str) -> dict:
    """Уже принятые по этим же правилам решения: ключ текста → (класс, уверенность, признаки)."""
    out = {}
    for x in db.scalars(select(Message).where(Message.ai_engine == mark).order_by(Message.ai_analyzed_at)):
        k = same_key(x)
        if k:
            out[k] = (x.msg_class, x.class_confidence, x.ai_signs or {})
    return out


def _ask(user: str) -> dict:
    """Ответ модели (JSON)."""
    model = settings.CLAUDE_MODEL_FAST
    if settings.ANTHROPIC_API_KEY:
        import anthropic
        try:
            return ai.call_claude(ai.PROMPT.read_text(encoding="utf-8"), user)
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
            raise NotReady(_explain(f"401 {e}")) from None
        except anthropic.APIStatusError as e:
            raise NotReady(_explain(str(e))) from None
    try:
        r = _cli(["-p", "--output-format", "json", "--model", model, "--tools", "", "--strict-mcp-config", "--safe-mode", "--no-session-persistence",
                  "--system-prompt-file", str(ai.PROMPT)], user + FORMAT, TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"нет ответа за {TIMEOUT} с") from None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        raise NotReady(_explain(r.stderr or r.stdout or f"код {r.returncode}")) from None
    if out.get("is_error"):
        raise NotReady(_explain(str(out.get("result") or out.get("subtype") or "ошибка")))
    body = str(out.get("result") or "")
    a, b = body.find("{"), body.rfind("}")
    return json.loads(body[a:b + 1])


# ── Один разбор одновременно: и с сайта, и из сборщика ───────────────────────
@contextmanager
def _single():
    f = open(mirror.folder() / "ai_run.lock", "a+")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise NotReady("Анализ уже идёт — дождитесь его окончания") from None
        yield
    finally:
        f.close()


def run(limit: int | None = None, progress=None) -> dict:
    """Разобрать очередь (limit — не больше стольких сообщений). progress(готово, всего) — после каждого пакета."""
    tell = progress or (lambda *_: None)
    with _single():
        ready = engine()
        if not ready["ready"]:
            raise NotReady(ready["hint"])
        with session_scope() as db:
            ai.run_filter(db)
        mark = label()
        with session_scope() as db:
            rows = ai.queued(db, limit)
            total, known = len(rows), _known(db, mark)
            groups: dict = {}  # первое сообщение → все с таким же текстом
            for x in rows:
                groups.setdefault(same_key(x) or x.id, []).append(x.id)
        out = {"total": total, "done": 0, "copies": total - len(groups), "no_answer": 0, "dropped_signs": 0, "classes": Counter(), "stopped": None}

        def save(found: list[tuple]) -> None:
            """[(id сообщений, класс, уверенность, признаки)] → в базу одной записью."""
            decisions = []
            with session_scope() as db:
                for ids, cls, conf, signs in found:
                    for i in ids:
                        x = db.get(Message, i)
                        if x is not None and x.filter_status == "queued":  # пока ждали ответа, могли разобрать вручную
                            decisions.append(ai.apply(db, x, cls, conf, signs, mark))
            archive.append_many("ai_decisions", decisions)
            out["done"] += len(decisions)
            out["dropped_signs"] += sum(d["dropped_signs"] for d in decisions)
            out["classes"].update(d["msg_class"] for d in decisions)

        ready_now = [(ids, *known[k]) for k, ids in groups.items() if k in known]
        if ready_now:
            save(ready_now)
        out["copies"] += len(ready_now)
        tell(out["done"], total)
        todo, failures = [ids for k, ids in groups.items() if k not in known], 0
        for start in range(0, len(todo), settings.AI_BATCH):
            with session_scope() as db:
                chunk = [(ids, x) for ids in todo[start:start + settings.AI_BATCH] if (x := db.get(Message, ids[0])) is not None and x.filter_status == "queued"]
                user = ai.build_prompt(db, [x for _, x in chunk]) if chunk else ""
            if not chunk:
                continue
            parsed = {}
            try:
                for attempt in range(2):
                    try:
                        parsed = {r.i: r for r in ai._Batch.model_validate(_ask(user)).results if r.msg_class in ai.CLASSES and 0 <= r.i < len(chunk)}
                        break
                    except (ValidationError, ValueError, RuntimeError) as e:
                        if isinstance(e, NotReady):
                            raise
                        log.warning("Пакет AI, попытка %s: %s", attempt + 1, str(e)[:200])
            except NotReady as e:
                out["stopped"] = str(e)
                break
            if parsed:
                save([(chunk[n][0], r.msg_class, r.confidence, {s.code: s.quote for s in r.signs}) for n, r in parsed.items()])
            out["no_answer"] += sum(len(ids) for n, (ids, _) in enumerate(chunk) if n not in parsed)
            tell(out["done"], total)
            failures = 0 if parsed else failures + 1
            if failures >= 2:
                out["stopped"] = "Claude дважды подряд не дал понятного ответа: остальное осталось в очереди"
                break
        with session_scope() as db:
            out["left"] = len(ai.queued(db))
        out["classes"] = dict(out["classes"])
        return out


def login() -> bool:
    """Вход в Claude Code под учётной записью пользователя: он сам подтверждает его в браузере. Пароль сюда не попадает."""
    cli = find_cli()
    if not cli:
        raise NotReady(engine(fresh=True)["hint"])
    subprocess.run([cli, "auth", "login"], env=_env())
    return engine(fresh=True)["ready"]


def summary(r: dict) -> str:
    """Итог одной строкой — для сайта и окна сборщика."""
    if r["stopped"] and not r["done"]:
        return r["stopped"]
    if not r["total"]:
        return "Очередь пуста — анализировать нечего"
    signs = sum(n for c, n in r["classes"].items() if c != "neutral")
    parts = [f"Разобрано {r['done']} из {r['total']}", f"с признаками {signs}", f"в очереди осталось {r['left']}"]
    if r["no_answer"]:
        parts.append(f"без ответа {r['no_answer']} (остались в очереди)")
    if r["stopped"]:
        parts.append(r["stopped"])
    return " · ".join(parts)


def job(limit: int | None, update) -> None:
    """Выполнить команду с сайта. update(**поля) пишет её строку: status, total, done, result."""
    try:
        r = run(limit, lambda done, total: update(status="running", done=done, total=total))
        update(status="failed" if r["stopped"] and not r["done"] else "done", done=r["done"], total=r["total"], result=summary(r))
    except NotReady as e:
        update(status="failed", result=str(e))
    except Exception as e:  # noqa: BLE001
        log.exception("Анализ очереди")
        update(status="failed", result=f"Ошибка: {type(e).__name__}: {str(e)[:200]}")
