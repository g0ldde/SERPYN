"""Извлечение реквизитов из текста, описаний и инлайн-кнопок. Чистые функции без обращения к БД."""
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

TG_HOSTS = ("t.me", "telegram.me")

_TG = re.compile(r"(?:https?://)?(?:t\.me|telegram\.me)/(\+[\w-]+|joinchat/[\w-]+|[A-Za-z0-9_]{4,32})(/\d+)?(\?[^\s<>\"')\]]*)?", re.I)
_URL = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
_DOMAIN = re.compile(r"(?<![\w@./-])((?:[a-z0-9-]+\.)+(?:kz|com|net|org|ru|io|app|site|online|pro|club|info|biz|me|xyz|top|cc))(?![\w-])", re.I)
_MENTION = re.compile(r"(?<![\w.@/])@([A-Za-z][A-Za-z0-9_]{3,31})")
_PHONE = re.compile(r"(?<![\d+])(?:\+7|8)[\s(-]*(7\d{2})[\s)-]*(\d{3})[\s-]*(\d{2})[\s-]*(\d{2})(?!\d)")
_TRC20 = re.compile(r"(?<![A-Za-z0-9])T[1-9A-HJ-NP-Za-km-z]{33}(?![A-Za-z0-9])")
_ERC20 = re.compile(r"(?<![A-Za-z0-9])0x[0-9a-fA-F]{40}(?![0-9a-fA-F])")
_BTC = re.compile(r"(?<![A-Za-z0-9])(?:bc1[ac-hj-np-z02-9]{25,59}|[13][1-9A-HJ-NP-Za-km-z]{25,34})(?![A-Za-z0-9])")
_CARD = re.compile(r"(?<![\d+])\d(?:[ -]?\d){12,18}(?!\d)")
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.I)
_CODE = re.compile(r"(?:промокод|promo(?:\s?code)?|реф(?:еральный)?\.?\s*код|инвайт[\s-]?код|код приглашения|шақыру коды|менің кодым)(?:\s+(?:на|для)\s+[а-яё]+)?\s*[:=-]?\s*([A-Za-z0-9_-]{4,20})", re.I)
_REF_PATH = re.compile(r"(?:[?&](?:ref|start|invite|promo)=|/r/|/ref/|/invite/|/promo/)", re.I)


@dataclass
class Found:
    identifiers: list[tuple[str, str]] = field(default_factory=list)  # (kind, значение)
    targets: list[str] = field(default_factory=list)  # цели для очереди вступлений: @username или +hash

    def add(self, kind: str, value: str) -> None:
        if (kind, value) not in self.identifiers:
            self.identifiers.append((kind, value))

    def target(self, value: str) -> None:
        if value not in self.targets:
            self.targets.append(value)


def luhn_ok(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def mask_card(value: str) -> str:
    return f"{value[:4]} •••• •••• {value[-4:]}" if len(value) >= 8 else "••••"


def display_value(kind: str, value: str) -> str:
    """Значение для интерфейса: номера карт всегда маскируются."""
    return mask_card(value) if kind == "card" else value


def _parse_url(url: str, found: Found) -> None:
    url = url.rstrip(".,;:!?")
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    if not host or host in TG_HOSTS:
        return
    found.add("domain", host)
    found.add("referral_link" if _REF_PATH.search(url) else "url", url)


def _parse_tg(match: re.Match, found: Found) -> None:
    name, _post, query = match.group(1), match.group(2), match.group(3)
    if name.startswith("+") or name.lower().startswith("joinchat/"):
        invite = "+" + name.split("/")[-1].lstrip("+")
        found.add("url", f"https://t.me/{invite}")
        found.target(invite)
        return
    handle = "@" + name.lower()
    if name.lower().endswith("bot"):
        found.add("bot", handle)  # ботов не парсим как каналы
    else:
        found.add("tg_username", handle)
        found.target(handle)
    if query and re.search(r"[?&](start|ref|invite)=", query, re.I):
        found.add("referral_link", match.group(0).rstrip(".,;:!?"))


def extract(text: str | None, buttons: list[dict] | None = None) -> Found:
    """buttons: [{"text": ..., "url": ...}] из инлайн-кнопок."""
    found = Found()
    text = text or ""
    for b in buttons or []:
        if b.get("url"):
            text += "\n" + b["url"]

    for m in _TG.finditer(text):
        _parse_tg(m, found)
    clean = _TG.sub(" ", text)
    for m in _URL.finditer(clean):
        _parse_url(m.group(0), found)
    no_urls = _URL.sub(" ", clean)
    for m in _EMAIL.finditer(no_urls):
        found.add("email", m.group(0).lower())
    no_mail = _EMAIL.sub(" ", no_urls)
    for m in _DOMAIN.finditer(no_mail):
        found.add("domain", m.group(1).lower().removeprefix("www."))
    for m in _MENTION.finditer(no_mail):
        name = m.group(1).lower()
        found.add("bot" if name.endswith("bot") else "tg_username", "@" + name)
    for m in _PHONE.finditer(no_mail):
        found.add("phone", f"+7 {m.group(1)} {m.group(2)} {m.group(3)} {m.group(4)}")
    no_phone = _PHONE.sub(" ", no_mail)
    for rx in (_TRC20, _ERC20, _BTC):
        for m in rx.finditer(no_phone):
            found.add("wallet", m.group(0))
    for m in _CARD.finditer(no_phone):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and luhn_ok(digits):
            found.add("card", digits)
    for m in _CODE.finditer(no_phone):
        found.add("referral_code", m.group(1))
    return found
