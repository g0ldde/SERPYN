"""Категории и теги сообщений по справочникам БД (public.categories, public.tags) — скриптом, без AI.

Теги — по словам в тексте (ru/kk, с нормализацией из filter.py) и найденным реквизитам.
Категория — по классу и признакам S1–S10 от AI плюс теги; ставится только сообщениям с признаками.
Это категория признаков, а не вывод о том, что перед нами пирамида.
"""
import re

from serpin_tg.filter import normalize

CATEGORIES = {
    "PYRAMID": "Финансовая пирамида", "PONZI": "Схема Понци", "MLM_SCAM": "Сетевой маркетинг (скам)",
    "CRYPTO_PYRAMID": "Крипто-пирамида", "INVESTMENT_SCAM": "Инвестиционное мошенничество",
    "HIGH_YIELD": "Обещание высокой доходности", "REFERRAL_SCHEME": "Реферальная схема",
}


def _rx(*parts: str) -> re.Pattern:
    return re.compile("|".join(parts), re.I)


# Слова — по нормализованному тексту (нижний регистр, ё→е, латиница-двойник → кириллица)
TAGS: dict[str, re.Pattern] = {
    "guaranteed_return": _rx(r"гарант\w*\s+(?:\w+\s+){0,2}(?:доход|возврат|выплат|прибыл)", r"кепіл\w*\s+(?:\w+\s+){0,2}(?:табыс|қайтар)",
                             r"(?:вернем|вернут|возврат)\w*\s+(?:\w+\s+){0,2}(?:100|все|полностью)"),
    "passive_income": _rx(r"пассивн\w*\s+доход", r"пассивті\s+табыс", r"деньги\s+работают", r"ақша\s+жұмыс\s+істейді", r"доход\s+без\s+(?:усилий|труда)"),
    "referral_bonus": _rx(r"бонус\w*\s+(?:\w+\s+){0,2}(?:за\s+)?(?:приглаш|друз|реферал|каждого)", r"(?:за\s+каждого|с\s+каждого)\s+(?:приглаш|друг|нов)",
                          r"шақыр\w*\s+(?:\w+\s+){0,2}бонус", r"реферальн\w*\s+(?:бонус|вознагр|процент)"),
    "pressure_tactics": _rx(r"успей\w*", r"осталось\s+\d+\s+мест", r"места\s+ограничен", r"только\s+сегодня", r"до\s+конца\s+(?:дня|недели)",
                            r"последн\w+\s+шанс", r"асығ\w*", r"тек\s+бүгін", r"срочно\s+(?:вклад|вход|заход|регистр)"),
    "no_license": _rx(r"лицензи\w*\s+(?:не\s+нужн|нет|отсутств)", r"без\s+лицензи", r"лицензиясыз", r"не\s+регулиру"),
    "crypto_payment": _rx(r"\busdt\b", r"\btrc-?20\b", r"\berc-?20\b", r"\bbtc\b", r"биткоин|bitcoin", r"\bton\b", r"крипт\w*", r"\bbinance\b|бинанс",
                          r"\bbybit\b", r"кошел[её]к"),
    "fake_state_benefit": _rx(r"(?:гос\w*|государствен\w*|мемлекет\w*)\s+(?:\w+\s+){0,2}(?:выплат|пособи|компенсац|төлем|жәрдемақы)",
                              r"(?:выплат|компенсац)\w*\s+от\s+государств", r"egov\s+выплат"),
    "downline": _rx(r"даун-?лайн", r"downline", r"нижн\w+\s+лини", r"төменгі\s+желі"),
    "upline": _rx(r"ап-?лайн", r"upline", r"верхн\w+\s+лини", r"жоғарғы\s+желі"),
    "first_line": _rx(r"перв\w+\s+лини", r"бірінші\s+желі", r"\b1\s*-?\s*(?:я|ой|ую)?\s+лини"),
    "structure": _rx(r"матриц\w*", r"структур\w*\s+(?:команд|партн|сет)", r"\bmatrix\b", r"құрылым"),
    "binary_tree": _rx(r"бинар\w*", r"\bbinary\b", r"лев\w+\s+(?:и|/)\s+прав\w+\s+(?:ног|ветк|плеч)"),
    "team_building": _rx(r"(?:в\s+(?:мою\s+|нашу\s+)?команду)", r"строи\w*\s+команд", r"командообраз", r"команда\w*\s+(?:құр|жина)", r"ищу\s+партн[её]р"),
    "personal_volume": _rx(r"\bpv\b", r"личн\w+\s+(?:объ[её]м|товарооборот)"),
    "group_volume": _rx(r"\bgv\b", r"группов\w+\s+(?:объ[её]м|товарооборот)"),
    "early_investor": _rx(r"ранн\w+\s+(?:инвестор|вход|старт|участник)", r"на\s+старте\s+проекта", r"первым\w*\s+(?:зайти|войти|вкладчик)",
                          r"ерте\s+(?:кір|инвестор)"),
    "entry_fee": _rx(r"(?:вступительн|входн)\w*\s+(?:взнос|платеж|сумм)", r"взнос\w*\s+(?:за|от)\s+(?:вход|участ|\d)", r"кіру\s+жарна",
                     r"(?:вход|старт)\s+от\s+\d+"),
}
STRUCTURE = {"downline", "upline", "first_line", "structure", "binary_tree", "personal_volume", "group_volume", "team_building"}
REFERRAL = {"referral_bonus", "ref_link", "invite_link"}
KEY_SIGNS = {"S1", "S3", "S4"}
_NO_PAYOUT = re.compile(r"не\s+(?:выводят|выплачива|отдают|вернули|могу\s+вывести)|вывод\s+(?:заблок|закрыт)|ақша\w*\s+(?:шығара\s+алмай|қайтармай)", re.I)


# ── Города Казахстана: по названию (ru/kk/лат., падежи) и коду городского телефона ──
CITIES: dict[str, tuple[str, str]] = {  # код → (название, корень для поиска в нормализованном тексте)
    "Almaty": ("Алматы", r"алмат\w*|алма-ат\w*|almaty"), "Astana": ("Астана", r"астан\w*|нур-султан\w*|astana"),
    "Shymkent": ("Шымкент", r"шымкент\w*|чимкент\w*|shymkent"), "Karaganda": ("Караганда", r"караганд\w*|қарағанд\w*|karaganda"),
    "Aktobe": ("Актобе", r"актобе\w*|ақтөбе\w*|aktobe"), "Taraz": ("Тараз", r"тараз\w*|taraz"),
    "Pavlodar": ("Павлодар", r"павлодар\w*|pavlodar"), "Ust-Kamenogorsk": ("Усть-Каменогорск", r"усть-каменогорск\w*|өскемен\w*|оскемен\w*"),
    "Semey": ("Семей", r"(?:г\.\s*|город\w*\s+|в\s+|из\s+)семе[йе]\b|семипалатинск\w*|semey"),  # «семей» без контекста — «семья» "Atyrau": ("Атырау", r"атырау\w*|atyrau"),
    "Kostanay": ("Костанай", r"костанай\w*|қостанай\w*|kostanay"), "Kyzylorda": ("Кызылорда", r"кызылорд\w*|қызылорд\w*|kyzylorda"),
    "Uralsk": ("Уральск", r"уральск\w*|uralsk"),  # «Орал» не ищем: совпадает с глаголом «орал» "Petropavl": ("Петропавловск", r"петропавл\w*"),
    "Aktau": ("Актау", r"актау\w*|ақтау\w*|aktau"), "Turkistan": ("Туркестан", r"туркестан\w*|түркістан\w*|turkistan"),
    "Taldykorgan": ("Талдыкорган", r"талдыкорган\w*|талдықорған\w*"), "Kokshetau": ("Кокшетау", r"кокшетау\w*|көкшетау\w*"),
    "Ekibastuz": ("Экибастуз", r"экибастуз\w*|екібастұз\w*"), "Balkhash": ("Балхаш", r"балхаш\w*|балқаш\w*"),
    "Zhezkazgan": ("Жезказган", r"жезказган\w*|жезқазған\w*"), "Konaev": ("Конаев", r"конаев\w*|қонаев\w*|капчага\w*"),
}
_CITY_RX = {code: re.compile(r"(?<![\w-])(?:" + rx + r")", re.I) for code, (_, rx) in CITIES.items()}
PHONE_CODES = {"727": "Almaty", "7172": "Astana", "7252": "Shymkent", "7212": "Karaganda", "7132": "Aktobe", "7262": "Taraz",
               "7182": "Pavlodar", "7232": "Ust-Kamenogorsk", "7222": "Semey", "7122": "Atyrau", "7142": "Kostanay", "7242": "Kyzylorda",
               "7112": "Uralsk", "7152": "Petropavl", "7292": "Aktau", "72533": "Turkistan", "7282": "Taldykorgan", "7162": "Kokshetau"}


def city_for(text: str | None, phones: list[str] = ()) -> str | None:
    """Первый упомянутый город Казахстана; если в тексте нет — по коду городского телефона. Иначе None."""
    t = normalize(text)
    best = None
    for code, rx in _CITY_RX.items():
        m = rx.search(t)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), code)
    if best:
        return best[1]
    for p in phones:
        digits = re.sub(r"\D", "", p)
        local = digits[1:] if digits.startswith(("7", "8")) and len(digits) == 11 else digits
        for code in sorted(PHONE_CODES, key=len, reverse=True):
            if local.startswith(code):
                return PHONE_CODES[code]
    return None


def tags_for(text: str | None, identifier_kinds: set[str] = frozenset()) -> list[str]:
    t = normalize(text)
    out = [name for name, rx in TAGS.items() if rx.search(t)]
    if "referral_link" in identifier_kinds or "referral_code" in identifier_kinds:
        out.append("ref_link")
    if "invite" in identifier_kinds:  # приглашение в закрытый чат (t.me/+…)
        out.append("invite_link")
    if "wallet" in identifier_kinds and "crypto_payment" not in out:
        out.append("crypto_payment")
    return out


def category_for(msg_class: str | None, signs: dict | None, tags: list[str], text: str | None = None) -> str | None:
    """Только для сообщений с признаками (класс AI не neutral)."""
    if not msg_class or msg_class == "neutral":
        return None
    codes, tags_set = set(signs or {}), set(tags)
    crypto = "crypto_payment" in tags_set
    if msg_class == "victim_complaint":
        return "PONZI" if _NO_PAYOUT.search(normalize(text)) else "INVESTMENT_SCAM"
    if len(codes) >= 3 and codes & KEY_SIGNS:
        return "CRYPTO_PYRAMID" if crypto else "PYRAMID"
    if tags_set & STRUCTURE or "S4" in codes:
        return "MLM_SCAM"
    if "S3" in codes or tags_set & REFERRAL or msg_class in ("referral", "reward_claim", "recruit_call"):
        return "REFERRAL_SCHEME"
    if crypto:
        return "CRYPTO_PYRAMID" if codes & {"S1", "S2"} else "INVESTMENT_SCAM"
    if codes & {"S1", "S2", "S6"} or tags_set & {"guaranteed_return", "passive_income"}:
        return "HIGH_YIELD"
    return "INVESTMENT_SCAM"
