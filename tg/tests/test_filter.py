"""Фильтр и извлечение реквизитов — чистые функции."""
from serpin_tg.extract import extract
from serpin_tg.filter import normalize, passes_prefilter, rules_classify
from serpin_tg.keywords import DEFAULT_KEYWORDS

KW = [{"id": i, "term": t, "sign_code": c, "weight": w, "rx": None} for i, (t, _l, c, w) in enumerate(DEFAULT_KEYWORDS)]


def test_normalize():
    assert "пассивный доход" in normalize("Пaссивный дoxoд 5% в день")
    assert "гарантированный" in normalize("Г А Р А Н Т И Р О В А Н Н Ы Й доход")


def test_prefilter_real_examples():
    for text in ["С контракта хорошо но ждать целый год, мне больше нравится 3й план за месяц 2х", "Деньги работают мы наслаждаемся жизнью",
                 "Друзья если вам нужна консультация пишите мне в ЛС", "Адрес токена для покупки 0x00000000000000000000000000000000000000a1",
                 "Могу вам предложить помощь в приглашения", "Реально зарабатываете так денюжки? Есть те которые уже вывели деньги?",
                 "Ақша қайтпады, сайт жабылып қалды", "Получаем прибыль от 1% в день"]:
        assert passes_prefilter(text, KW), text
    for text in ["Доброе утро Всем и удачи!", "Хорошего настроения друзья!", "Қайырлы таң, достар!", "Подскажите, где запись эфира?"]:
        assert not passes_prefilter(text, KW), text


def test_word_boundaries_survive():
    """Регрессия: \\b в регулярках однажды превратился в символ backspace и тихо ломал фильтр."""
    import serpin_tg.filter as f
    assert chr(8) not in open(f.__file__, encoding="utf-8").read()
    assert passes_prefilter("за 100 тг", KW) and passes_prefilter("купить eth сегодня", KW)


def test_rules_classify():
    assert rules_classify("Гарантированный доход 12% в месяц, успей вложить", KW)["msg_class"] == "invest_call"
    assert rules_classify("Третью неделю не выводят деньги", KW)["msg_class"] == "victim_complaint"


def test_extract():
    f = extract("Пиши t.me/altyn_news, бот https://t.me/altyn_bot?start=AB12, сайт gold-plus.kz, кошелёк TQx7aBcDeFgHjKmNpQrStUvWxYz12345ab, "
                "+7 (700) 000-12-34, Промокод на старт: START2026")
    kinds = {k for k, _ in f.identifiers}
    assert {"tg_username", "bot", "referral_link", "domain", "wallet", "phone", "referral_code"} <= kinds
    assert f.targets == ["@altyn_news"]
