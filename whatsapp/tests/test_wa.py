"""WhatsApp: разбор сообщений, истории и состава групп, запись в общие таблицы — без сети и без neonize.

Объекты WhatsApp подменены простыми (SimpleNamespace): разбор обращается к полям по именам, как у protobuf.
"""
from datetime import datetime
from types import SimpleNamespace as NS

from sqlalchemy import select

from serpin_tg import ai
from serpin_wa import collector as wa
from serpin_tg.db import session_scope
from serpin_tg.models import Channel, Identifier, Membership, Message, Person

GROUP = "120363025555555555@g.us"
TS = 1_763_500_000  # 18.11.2025


def jid(user, server="s.whatsapp.net"):
    return NS(User=user, Server=server)


def wmi(wa_id, text=None, who="77010000001@s.whatsapp.net", ts=TS, stub=0, params=(), message=None, name="Айгерим"):
    return NS(key=NS(ID=wa_id, fromMe=False, participant=who, remoteJID=GROUP), messageTimestamp=ts, pushName=name,
              participant="", messageStubType=stub, messageStubParameters=list(params),
              message=message if message is not None else (NS(conversation=text) if text else None))


def test_ids_do_not_clash_with_telegram():
    assert wa.chat_key(GROUP) < 0 and wa.chat_key(GROUP) == wa.chat_key(GROUP)
    assert wa.person_key("77010000001", "s.whatsapp.net") == -77010000001
    hidden = wa.person_key("123456789012345", "lid")
    assert hidden < 0 and -hidden > 2 ** 61 > 10 ** 15  # скрытые id не совпадут с номерами телефонов
    assert wa.msg_key("3EB0ABC") > 0 and wa.msg_key("3EB0ABC") != wa.msg_key("3EB0ABD")
    assert wa.split_jid("77010000001:12@s.whatsapp.net") == ("77010000001", "s.whatsapp.net")
    assert wa.to_dt(TS * 1000) == wa.to_dt(TS)  # миллисекунды тоже понимаются


def test_content_text_media_links_and_forward():
    m = NS(extendedTextMessage=NS(text="Пассивный доход 30% в месяц! Пиши в ЛС", matchedText="https://altyn-kapital.example/reg?ref=A1",
                                  title="Altyn", description="Регистрация", contextInfo=NS(isForwarded=True, forwardingScore=7,
                                                                                            stanzaID="PREV1", mentionedJID=["77010000002@s.whatsapp.net"])))
    c = wa.content(m)
    assert c["text"].startswith("Пассивный доход") and c["fwd_from"] == "переслано много раз" and c["reply_to"] == "PREV1"
    assert c["extra"]["hidden_urls"] == ["https://altyn-kapital.example/reg?ref=A1"] and c["extra"]["webpage"]["title"] == "Altyn"
    assert c["extra"]["mentions"] == ["77010000002@s.whatsapp.net"]

    photo = wa.content(NS(ephemeralMessage=NS(message=NS(imageMessage=NS(caption="Выплата пришла 🔥", mimetype="image/jpeg", fileLength=120_000)))))
    assert photo["text"] == "Выплата пришла 🔥" and photo["extra"]["media"] == "photo" and photo["extra"]["file"]["mime"] == "image/jpeg"

    card = wa.content(NS(contactMessage=NS(displayName="Куратор", vcard="BEGIN:VCARD\nTEL;type=CELL;waid=77010000099:+7 701 000 00 99\nEND:VCARD")))
    assert card["extra"]["contact"]["phone"] == "+77010000099"

    invite = wa.content(NS(groupInviteMessage=NS(groupName="Команда 2.0", inviteCode="AbCdEf123", caption="Заходи")))
    assert "https://chat.whatsapp.com/AbCdEf123" in invite["extra"]["hidden_urls"]

    poll = wa.content(NS(pollCreationMessageV3=NS(name="Какой пакет берёте?", options=[NS(optionName="Старт 50$"), NS(optionName="VIP 500$")])))
    assert poll["extra"]["poll"]["answers"] == ["Старт 50$", "VIP 500$"] and "VIP 500$" in poll["text"]


def test_content_edit_revoke_and_skip():
    assert wa.content(NS(protocolMessage=NS(type=0, key=NS(ID="M1")))) == {"revoke": "M1"}
    e = wa.content(NS(protocolMessage=NS(type=14, key=NS(ID="M2"), editedMessage=NS(conversation="новый текст"))))
    assert e["edit"] == "M2" and e["text"] == "новый текст"
    assert wa.content(NS(reactionMessage=NS(text="👍"))) is None
    assert wa.content(NS(senderKeyDistributionMessage=NS(groupID=GROUP))) is None
    assert wa.content(None) is None


def test_history_records_and_stubs():
    r = wa.history_record(GROUP, wmi("A1", "Гарантированный доход каждый день"))
    assert r["sender"]["phone"] == "+77010000001" and r["sender"]["name"] == "Айгерим" and r["ts"] == wa.to_dt(TS)
    added = wa.history_record(GROUP, wmi("A2", stub=27, params=["77010000005@s.whatsapp.net", "77010000006@s.whatsapp.net"]))
    assert added["stub"][0] == "добавил участника" and [t["phone"] for t in added["stub"][1]] == ["+77010000005", "+77010000006"]
    assert wa.history_record(GROUP, wmi("A3", stub=999)) is None  # прочие служебные — не нужны
    hidden = wa.history_record(GROUP, wmi("A4", "текст", who="555@lid"), lid2pn={"555": "77010000007"})
    assert hidden["sender"]["phone"] == "+77010000007" and hidden["sender"]["lid"] == "555"


def test_live_record_and_group_event():
    ev = NS(Info=NS(ID="L1", Timestamp=TS, Pushname="Ерлан",
                    MessageSource=NS(Chat=jid("120363025555555555", "g.us"), Sender=jid("999", "lid"), SenderAlt=jid("77010000008"), IsFromMe=False)),
            Message=NS(conversation="Кто со мной? Бонус 10% за каждого друга"))
    r = wa.live_record(ev)
    assert r["chat"] == GROUP and r["sender"]["phone"] == "+77010000008" and r["content"]["text"].startswith("Кто со мной")
    g = NS(JID=jid("120363025555555555", "g.us"), Sender=jid("77010000001"), Notify="Айгерим", Timestamp=TS, JoinReason="",
           ParticipantVersionID="v2", Join=[jid("77010000010"), jid("77010000011")], Leave=[], Promote=[])
    recs = wa.group_event_records(g)
    assert len(recs) == 1 and recs[0]["stub"][0] == "добавил участника" and recs[0]["sender"]["phone"] == "+77010000001"
    self_join = wa.group_event_records(NS(**{**g.__dict__, "Sender": jid("77010000012"), "Join": [jid("77010000012")]}))
    assert self_join[0]["stub"][0] == "вступил по ссылке"


def test_group_fields_roles():
    info = NS(JID=jid("120363025555555555", "g.us"), OwnerJID=jid("77010000001"), GroupName=NS(Name="Altyn Команда"),
              GroupTopic=NS(Topic="Доход от 1% в день"), GroupCreated=TS - 86400 * 20, GroupAnnounce=NS(IsAnnounce=False),
              Participants=[NS(JID=jid("77010000001"), IsAdmin=True, IsSuperAdmin=True, DisplayName=""),
                            NS(JID=jid("77010000002"), IsAdmin=True, IsSuperAdmin=False, DisplayName=""),
                            NS(JID=jid("888", "lid"), PhoneNumber=jid("77010000003"), IsAdmin=False, IsSuperAdmin=False, DisplayName="")])
    lid2pn = {}
    g = wa.group_fields(info, lid2pn)
    assert [p["role"] for p in g["participants"]] == ["creator", "admin", "member"]
    assert g["participants"][2]["phone"] == "+77010000003" and lid2pn == {"888": "77010000003"}
    assert g["title"] == "Altyn Команда" and g["extra"]["owner"] == "+77010000001"
    assert wa.chat_row(info) == {"jid": GROUP, "title": "Altyn Команда", "kind": "group", "participants": 3, "description": "Доход от 1% в день"}


def test_write_into_shared_tables(fresh):
    """Записи WhatsApp ложатся в общие таблицы: дальше фильтр, реквизиты, участники и риск — как у Telegram."""
    info = NS(JID=jid("120363025555555555", "g.us"), OwnerJID=jid("77010000001"), GroupName=NS(Name="Altyn Команда"), GroupTopic=NS(Topic=""),
              GroupCreated=TS, Participants=[NS(JID=jid("77010000001"), IsAdmin=True, IsSuperAdmin=True, DisplayName="")])
    cid = wa.write_group(GROUP, wa.group_fields(info))
    recs = [wa.history_record(GROUP, wmi("H1", "Гарантированный доход 30% в месяц, пассивный доход без риска! Кошелёк TQ5Lb3hcGXXXXXXXXXXXXXXXXXXXXXXXXX")),
            wa.history_record(GROUP, wmi("H2", stub=27, params=["77010000005@s.whatsapp.net"])),
            wa.history_record(GROUP, wmi("H3", "Регистрация https://altyn-kapital.example/r/A1", who="77010000002@s.whatsapp.net", ts=TS + 60))]
    out = wa.write_records(GROUP, recs, [], "Altyn Команда")
    again = wa.write_records(GROUP, recs, [], "Altyn Команда")  # повтор той же истории не дублирует
    edit = wa.write_records(GROUP, [{"chat": GROUP, "id": "E", "ts": wa.to_dt(TS + 120), "content": {"edit": "H3", "text": "Регистрация закрыта", "extra": {}}}], [])
    gone = wa.write_records(GROUP, [{"chat": GROUP, "id": "R", "ts": None, "content": {"revoke": "H1"}}], [])
    assert out["saved"] == 3 and again["saved"] == 0 and edit["edited"] == 1 and gone["deleted"] == 1
    with session_scope() as db:
        c = db.get(Channel, cid)
        assert c.platform == "whatsapp" and c.tg_id == wa.chat_key(GROUP) and c.participants_count == 1 and c.url is None
        msgs = {m.extra["wa_id"]: m for m in db.scalars(select(Message).where(Message.channel_id == cid))}
        assert msgs["H2"].service_action == "добавил участника" and msgs["H2"].service_target == str(-77010000005)
        assert msgs["H3"].text == "Регистрация закрыта" and msgs["H3"].extra["edits"][0]["text"].startswith("Регистрация https")
        assert "deleted_at" in msgs["H1"].extra
        roles = {p.phone: ms.role for ms, p in db.execute(select(Membership, Person).join(Person, Person.id == Membership.person_id)
                                                          .where(Membership.channel_id == cid))}
        assert roles["+77010000001"] == "creator" and "+77010000002" in roles and "+77010000005" in roles
        kinds = {i.kind for i in db.scalars(select(Identifier))}
        assert "domain" in kinds or "url" in kinds
        assert wa.oldest_anchor(db, cid)[0] == "H1"
        f = ai.run_filter(db)
    assert f["checked"] >= 1 and f["queued"] >= 1  # текст с признаками ушёл в очередь AI, как сообщения Telegram


def test_selection_is_capped_and_kept_locally(fresh, monkeypatch):
    monkeypatch.setattr(wa, "server_selected", lambda: None)  # сервера нет — выбор хранится локально
    chosen = wa.select_chats(["a@g.us", "b@g.us", "a@g.us", "c@g.us", "d@g.us"])
    assert chosen == ["a@g.us", "b@g.us", "c@g.us"] and wa.selected() == chosen
    wa.publish_chats([{"jid": f"{i}@g.us", "title": "Группа " + "очень длинное название " * 5 + str(i), "participants": i,
                       "kind": "group", "description": None} for i in range(40)])
    assert len(wa.local_get(wa.GROUPS, [])) == 40  # длинный список хранится частями
    assert wa.mask_phone("+77010000001") == "+7 701 000 00 01"


def test_on_history_routes_selected_and_buffers_others(fresh):
    col = wa.WaCollector.__new__(wa.WaCollector)  # без подключения: только маршрутизация событий
    import queue as q
    import time
    col.q, col.selected, col.names, col.pushnames, col.lid2pn, col.anchors, col.buffer = q.Queue(), [GROUP], {}, {}, {}, {}, {}
    col.buffer_until = time.time() + 60
    other = "120363000000000001@g.us"
    data = NS(syncType=6, pushnames=[NS(ID="77010000001@s.whatsapp.net", pushname="Айгерим")], phoneNumberToLidMappings=[],
              conversations=[NS(ID=GROUP, name="Altyn", messages=[NS(message=wmi("X1", "Доход 2% в день")), NS(message=wmi("X2", "ещё", ts=TS + 5))]),
                             NS(ID=other, name="Семья", messages=[NS(message=wmi("Y1", "привет"))]),
                             NS(ID="77010000009@s.whatsapp.net", name="Личный", messages=[NS(message=wmi("Z1", "лично"))])])
    col._on_history(NS(Data=data))
    items = []
    while not col.q.empty():
        items.append(col.q.get())
    assert [k for k, _ in items] == ["rec", "rec", "history_page", "history_pack"] and items[2][1] == (GROUP, 2, ("X1", False, TS))
    assert items[3][1] == (6, 2, 2, 1)  # по запросу: групп 2, сообщений выбранной 2, в памяти для остальных 1
    assert list(col.buffer) == [other] and "77010000009@s.whatsapp.net" not in col.buffer  # личные чаты — никуда
    assert col.anchors[GROUP][0] == "X2" and col.names == {GROUP: "Altyn", other: "Семья"}


def test_quiet_library_messages():
    import logging
    f = wa.QuietLibrary()
    rec = lambda name, msg, lvl=logging.ERROR: logging.LogRecord(name, lvl, "", 0, msg, None, None)
    assert not f.filter(rec("whatsmeow.Client", "Error decrypting message X: failed to decrypt normal message: no session found for user 1"))
    assert not f.filter(rec("whatsmeow.Client.Socket", "Error sending close to websocket: EOF"))
    assert not f.filter(rec("whatsmeow.Client", "просто информация", logging.INFO))
    assert f.filter(rec("whatsmeow.Client", "Got 401 connect failure"))  # настоящие ошибки видны
    assert f.filter(rec("serpin.wa", "no session found for user"))  # наши сообщения не трогаем


def test_single_instance(tmp_path):
    import pytest
    with wa.SingleInstance(tmp_path / "wa.lock"):
        with pytest.raises(RuntimeError, match="уже запущен"):
            wa.SingleInstance(tmp_path / "wa.lock").__enter__()
    with wa.SingleInstance(tmp_path / "wa.lock"):  # после выхода — снова можно
        pass


def test_site_commands(fresh):
    col = wa.WaCollector.__new__(wa.WaCollector)
    col.selected, col.names, col.hist = [GROUP], {GROUP: "Altyn"}, {GROUP: {"done": True}}
    col.gaps, col.gap_run, col.cids = {}, {}, {}
    wa.local_set_safe("wa_hist_done", {GROUP: True})
    ok, res = col.run_command({"command": "reload_history", "arg": ""})
    assert ok and "Altyn" in res and GROUP not in col.hist and wa.local_get("wa_hist_done", {}) == {}
    assert wa.local_get(wa.GAPS, {})[GROUP] > 0  # заново — от самого нового сообщения назад, вместе с серединой
    assert col.run_command({"command": "что-то", "arg": ""})[0] is False


# ── Пропуск после долгого простоя ────────────────────────────────────────────
class Phone:
    """Телефон с перепиской группы: отдаёт страницу сообщений, идущих перед указанным."""

    def __init__(self, col, ids, blind=True, page=3):
        self.col, self.ids, self.blind, self.page, self.asked, self.online = col, ids, blind, page, [], True

    def request_history_sync(self, _jid, mid, _from_me, ts, _count):
        self.asked.append(mid)
        if not self.online or (not mid and not self.blind):
            return
        before = [i for i in self.ids if i < (int(mid[1:]) if mid else 10 ** 6)][-self.page:]
        msgs = [NS(message=wmi(f"M{i}", f"сообщение {i}", ts=self.col.base + i * 60)) for i in before]
        self.col._on_history(NS(Data=NS(syncType=6, pushnames=[], phoneNumberToLidMappings=[], conversations=[NS(ID=GROUP, name="Altyn", messages=msgs)])))


def collector(monkeypatch, have, phone_has, **kw):
    import queue as q
    import time
    col = wa.WaCollector.__new__(wa.WaCollector)
    col.q, col.selected, col.names, col.pushnames, col.lid2pn, col.buffer, col.hist = q.Queue(), [], {}, {}, {}, {}, {}
    col.anchors, col.cids, col.selected_at, col.keywords, col.group_at = {}, {}, {}, [], {}
    col.stats = {"saved": 0, "history": 0, "history_packs": 0}
    col.gaps, col.gap_run, col.backlog_done, col.backlog_at = wa.local_get(wa.GAPS, {}), {}, False, time.time()
    col.base = int(time.time()) - 86400
    col.client = Phone(col, phone_has, **kw)
    col.refresh_group = lambda j: None
    col.jid = lambda j: j
    put(col, have)
    monkeypatch.setattr(wa.ws, "WA_HISTORY_PAUSE", 0)
    wa.local_set_safe("wa_hist_done", {GROUP: True})
    return col


def put(col, ids):
    recs = [wa.history_record(GROUP, wmi(f"M{i}", f"сообщение {i}", ts=col.base + i * 60), {}, {}) for i in ids]
    col.cids[GROUP] = wa.write_records(GROUP, recs, [], "Altyn")["channel_id"]


def live(col, i):
    """Новое сообщение в группе: как в _on_message."""
    put(col, [i])
    col.anchors[GROUP] = (f"M{i}", False, col.base + i * 60)


def pump(col, steps=40):
    batch = []
    for _ in range(steps):
        for h in (*col.gap_run.values(), *col.hist.values()):  # время ожидания ответа прошло
            h["sent"] = min(h["sent"], 1)
        col.history_step(lambda *_: None)
        while not col.q.empty():
            kind, val = col.q.get()
            if kind == "rec":
                batch.append(val)
            elif kind == "history_page":
                col.flush(batch)
                batch = []
                col.on_history_page(*val, out=lambda *_: None)


def saved(col):
    with session_scope() as db:
        return sorted(int(m.extra["wa_id"][1:]) for m in db.scalars(select(Message)))


def test_gap_after_break_is_filled(fresh, monkeypatch):
    col = collector(monkeypatch, [1, 2, 3], range(1, 20))
    col.apply_selection([GROUP], lambda *_: None)
    assert wa.local_get(wa.GAPS, {}) == {GROUP: col.base + 180}  # помнится между запусками
    pump(col)
    assert saved(col) == list(range(1, 20)) and not col.gaps and wa.local_get(wa.GAPS, {}) == {}
    assert len(col.client.asked) == 6  # дошли до сохранённого и остановились, старое заново не качаем


def test_gap_waits_for_new_message_if_phone_ignores_blind(fresh, monkeypatch):
    col = collector(monkeypatch, [1, 2, 3], range(1, 20), blind=False)
    col.apply_selection([GROUP], lambda *_: None)
    pump(col)
    assert saved(col) == [1, 2, 3] and col.gaps and col.client.asked == [""] * 3  # не закрыт, но телефон не засыпаем
    live(col, 20)
    pump(col)
    assert col.gaps  # накопленное ещё приходит — рано
    col.backlog_done = True
    pump(col)
    assert saved(col) == list(range(1, 21)) and not col.gaps


def test_gap_survives_restart_midway(fresh, monkeypatch):
    col = collector(monkeypatch, [1, 2, 3], range(1, 20))
    col.apply_selection([GROUP], lambda *_: None)
    pump(col, 2)
    assert 19 in saved(col) and 10 not in saved(col)
    again = collector(monkeypatch, [], range(1, 25))  # перезапуск: последнее сохранённое уже 19, но середины нет
    again.base = col.base
    again.apply_selection([GROUP], lambda *_: None)
    pump(again)
    assert saved(again) == list(range(1, 25))


def test_gap_phone_offline_then_back(fresh, monkeypatch):
    col = collector(monkeypatch, [1, 2], range(1, 9))
    col.client.online = False
    col.apply_selection([GROUP], lambda *_: None)
    live(col, 9)
    col.backlog_done = True
    pump(col)
    assert col.gaps and len(col.client.asked) == 6  # три общих и три от сообщения, дальше пауза полчаса
    col.client.online, col.gap_run[GROUP]["wait"] = True, 0
    pump(col)
    assert saved(col) == list(range(1, 10)) and not col.gaps


def test_no_gap_costs_one_request(fresh, monkeypatch):
    col = collector(monkeypatch, [1, 2, 3], range(1, 4))
    col.apply_selection([GROUP], lambda *_: None)
    pump(col)
    assert not col.gaps and len(col.client.asked) == 1
    short = collector(monkeypatch, [], range(1, 4))
    short.apply_selection([GROUP], lambda *_: None, gaps=False)  # короткий обрыв связи: не проверяем
    assert not short.gaps
