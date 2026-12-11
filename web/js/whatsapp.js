/* Мониторинг WhatsApp: аккаунт мониторинга (сборщик whatsapp/wa.py), «Чаты аккаунта» с выбором до 3 групп, собираемые группы,
   ниже — внесённое вручную (общий список из social.js). Собранные группы — обычные источники (channels.platform = whatsapp). */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, kpi, fmtDT, fmtDate, parseDate, riskBadge, icon } = S;
  const C = () => S.D.ctrl;

  /* ---------- WhatsApp: аккаунт мониторинга, выбор до 3 групп, собранные группы ---------- */
  const WA_MAX = 3;
  const WA_KIND = { group: 'группа', community: 'сообщество', announcement: 'группа объявлений' };
  function waState() {
    const w = C().worker_state.find(x => x.key === 'whatsapp');
    if (!w) return { online: false, seen: null, val: {} };
    let val = w.value;
    if (typeof val === 'string') { try { val = JSON.parse(val); } catch { val = {}; } }
    const seen = parseDate(w.updated_at);
    return { online: !!seen && Date.now() - seen < 3 * 60e3 && val.status === 'на связи', seen, val: val || {} };
  }
  const CMD_RU = { refresh_groups: 'обновить список групп', reload_history: 'загрузить историю заново', reconnect: 'переподключиться', logout: 'выйти из аккаунта' };
  const CMD_ST = { new: ['ждёт сборщика', 'info'], running: ['выполняется', 'warning'], done: ['выполнено', 'success'], failed: ['ошибка', 'danger'] };
  function qrNow() {
    const r = (C().wa_login || []).find(x => x.key === 'qr');
    if (!r || !r.qr || !/^data:image\/svg\+xml[;,]/.test(r.qr)) return null;  // только картинка SVG от сборщика
    const exp = parseDate(r.expires_at);
    return { src: r.qr, fresh: !exp || exp > Date.now() - 5000 };
  }
  function loginCard(st, admin) {
    const need = /QR|вышли/i.test(st.val.status || '');
    if (!need) return '';
    const qr = admin && qrNow();
    return `<div class="card section"><div class="card-head"><div><h2>Вход в WhatsApp</h2><div class="sub">Сборщик ждёт вход: отсканируйте QR телефоном аккаунта мониторинга</div></div></div>
      <div class="card-body" style="display:flex;gap:24px;flex-wrap:wrap;align-items:flex-start">
        ${admin ? (qr ? `<img src="${esc(qr.src)}" alt="QR-код входа в WhatsApp" width="240" height="240" style="border:1px solid var(--border);border-radius:8px;background:#fff;${qr.fresh ? '' : 'opacity:.35'}">`
          : '<div class="empty" style="width:240px">QR появится через несколько секунд…</div>') : '<div class="empty" style="width:240px">QR видит только администратор</div>'}
        <ol class="small" style="margin:0 0 0 18px;padding:0;line-height:1.8;max-width:520px">
          <li>Откройте WhatsApp на телефоне аккаунта мониторинга.</li>
          <li>Android: ⋮ → «Связанные устройства»; iPhone: «Настройки» → «Связанные устройства».</li>
          <li>«Привязка устройства» → наведите камеру на QR. Код меняется каждые ~20 секунд — страница обновляет его сама.</li>
          <li>После входа здесь появится список групп — выберите до ${WA_MAX}.</li></ol></div></div>`;
  }
  function controlCard(st, admin) {
    const cmds = (C().wa_commands || []).slice(0, 8);
    const prog = st.val.history_progress ? Object.entries(st.val.history_progress) : [];
    const btn = (cmd, label, ic, cls = '') => `<button class="btn sm ${cls}" data-wa-cmd="${cmd}" ${admin ? '' : 'disabled title="Только администратор"'}>${icon(ic)} ${label}</button>`;
    return `<div class="card section"><div class="card-head"><div><h2>Сборщик и сессия</h2><div class="sub">Команды выполняет сборщик на своём компьютере в течение нескольких секунд</div></div>
        <div class="toolbar">${btn('refresh_groups', 'Обновить список групп', 'refresh')}${btn('reload_history', 'Загрузить историю заново', 'download')}${btn('reconnect', 'Переподключиться', 'monitoring')}${btn('logout', 'Выйти из аккаунта', 'logout', 'danger')}</div></div>
      <div class="card-body grid g-2">
        <div class="small" style="line-height:1.8">
          <div><b>Состояние:</b> ${esc(st.val.status || 'не запускался')}${st.val.phone ? ' · ' + esc(st.val.phone) : ''}</div>
          ${st.val.connected_since ? `<div><b>На связи с:</b> ${fmtDT(parseDate(st.val.connected_since + 'Z'))}</div>` : ''}
          <div><b>Последний сигнал:</b> ${st.seen ? fmtDT(st.seen) : '—'}</div>
          <div><b>Сохранено за этот запуск:</b> ${num(st.val.saved || 0)} сообщ., из истории ${num(st.val.history || 0)}, пакетов истории от телефона ${num(st.val.history_packs || 0)}</div>
          ${prog.length ? `<div><b>История:</b> ${prog.map(([k, v]) => `${esc(k)} — ${esc(v)}`).join('; ')}</div>` : ''}
          <p class="muted" style="margin:8px 0 0">Чтобы сессия не слетала: держите сборщик запущенным (<span class="mono">whatsapp/run.bat</span> перезапускает его сам), не запускайте второй сборщик с той же сессией,
            не удаляйте «SERPIN» из «Связанных устройств» телефона, а сам телефон с WhatsApp должен выходить в интернет хотя бы раз в 14 дней — иначе WhatsApp отключает связанные устройства.
            Если сеанс всё же завершится, сборщик не закроется: здесь появится новый QR.</p></div>
        <div>${cmds.length ? `<table class="table small"><thead><tr><th>Команда</th><th>Статус</th><th>Кто, когда</th></tr></thead><tbody>${cmds.map(c => `<tr>
            <td>${esc(CMD_RU[c.command] || c.command)}${c.result ? `<div class="muted">${esc(c.result)}</div>` : ''}</td>
            <td><span class="chip ${(CMD_ST[c.status] || [])[1] || ''}">${esc((CMD_ST[c.status] || [c.status])[0])}</span></td>
            <td>${esc(c.created_by || '')}<div class="muted">${fmtDT(parseDate(c.created_at))}</div></td></tr>`).join('')}</tbody></table>`
          : '<div class="empty">Команд ещё не было</div>'}</div></div></div>`;
  }
  function whatsappPage(M) {
    const st = waState(), admin = S.D.role === 'admin';
    const chats = C().wa_chats || [];
    const picked = chats.filter(r => r.selected);
    const groups = [...M.channels.values()].filter(c => !S.isTg(c));
    const byJid = new Map(groups.map(c => [c.extra?.jid, c]));
    const msgs = groups.reduce((s, c) => s + (c.posts || 0), 0), susp = groups.reduce((s, c) => s + (c.suspCount || 0), 0);
    const f = (S.state.wa = S.state.wa || { q: '' });
    const q = f.q.trim().toLowerCase();
    const active = chats.filter(r => !r.left_at || r.selected);
    const list = active.filter(r => !q || (r.title || '').toLowerCase().includes(q) || (r.description || '').toLowerCase().includes(q));
    const statusText = st.val.status || 'не запускался';
    const manual = S.socialManual.data('whatsapp');
    const howto = `<ol class="small" style="margin:8px 0 0 18px;padding:0;line-height:1.7">
        <li>На компьютере сборщика запустите <span class="mono">whatsapp/run.bat</span> (или <span class="mono">py -3.11 wa.py watch</span> в папке whatsapp) — он работает постоянно и сам переподключается.</li>
        <li>При первом запуске здесь (у администратора) и в окне сборщика появится QR: WhatsApp на телефоне → «Связанные устройства» → «Привязка устройства».</li>
        <li>Здесь появится список групп аккаунта — отметьте до ${WA_MAX}. Всё остальное (история, участники, новые сообщения) сборщик делает сам.</li></ol>`;
    const pickBtn = r => {
      if (!admin) return r.selected ? '<span class="chip success">собирается</span>' : '<span class="small muted">выбирает администратор</span>';
      if (r.selected) return `<button class="btn sm" data-wa-pick="${esc(r.jid)}" data-on="0">${icon('pause')} Снять</button>`;
      return picked.length >= WA_MAX ? `<button class="btn sm" disabled title="Уже выбрано ${WA_MAX}: сначала снимите выбор с другой группы">${icon('plus')} Выбрать</button>`
        : `<button class="btn sm primary" data-wa-pick="${esc(r.jid)}" data-on="1">${icon('plus')} Выбрать</button>`;
    };
    return `
      <div class="page-head"><div><div class="eyebrow">Мониторинг соцсетей</div><h1>WhatsApp</h1>
        <p class="desc">Аккаунт мониторинга подключён к WhatsApp как связанное устройство (как WhatsApp Web) и только читает. Собираются лишь выбранные группы — не больше ${WA_MAX};
          остальные чаты аккаунта не сохраняются. Сообщения проходят тот же анализ, что и в Telegram: словарь, AI (признаки S1–S10), реквизиты, участники и их роли, риск, уведомления.</p></div>
        <div class="toolbar"><button class="btn" data-soc="new" data-platform="whatsapp">${icon('plus')} Внести вручную</button></div></div>
      <div class="grid g-kpi">
        ${kpi('Аккаунт мониторинга', `<span class="dot ${st.online ? 'ok' : 'err'}"></span>${esc(st.online ? 'на связи' : statusText === 'на связи' ? 'не на связи' : statusText)}`,
          st.seen ? `${st.val.phone ? esc(st.val.phone) + ' · ' : ''}последний раз ${fmtDT(st.seen)}` : 'сборщик WhatsApp ещё не запускался', st.online ? 'blue' : 'danger')}
        ${kpi('Выбрано групп', `${num(picked.length)}<span class="muted" style="font-size:16px"> из ${WA_MAX}</span>`, `в аккаунте групп: ${num(active.length)}`, 'cyan')}
        ${kpi('Сообщений собрано', num(msgs), `групп в базе: ${num(groups.length)}`, 'blue')}
        ${kpi('С признаками', num(susp), groups.some(c => c.pyramidSigns) ? 'есть группы с признаками финансовой пирамиды' : 'по выводам AI', 'danger')}
      </div>
      ${loginCard(st, admin)}
      ${!st.seen ? `<div class="card section"><div class="card-body"><b>Как подключить WhatsApp</b>${howto}
        <p class="small muted" style="margin:8px 0 0">Это неофициальное подключение: WhatsApp может ограничить аккаунт, если считает активность необычной. Сборщик ничего не отправляет и не отмечает прочитанным, но лучше использовать отдельный номер для мониторинга.</p></div></div>` : ''}
      ${st.seen ? controlCard(st, admin) : ''}
      <div class="card section"><div class="card-head"><div><h2>Собираемые группы</h2><div class="sub">Выбранные группы и уже собранные ранее. Открываются как досье источника — с риском, участниками и публикациями</div></div></div>
        ${groups.length || picked.length ? S.sortTable('wa-groups', [
          { key: 'title', label: 'Группа', html: c => `${c.id ? `<a href="#source/${c.id}">${esc(c.title)}</a>` : esc(c.title)}<div class="small muted">${esc(c.state || '')}</div>` },
          { key: 'level', label: 'Риск', sort: c => c.score || 0, html: c => (c.level ? riskBadge(c.level, Math.round((c.score || 0) * 100)) : '—') + (c.pyramidSigns ? ' <span class="chip danger">признаки пирамиды</span>' : '') },
          { key: 'participants_count', label: 'Участников', num: true, html: c => num(c.participants_count) },
          { key: 'posts', label: 'Сообщений', num: true, html: c => num(c.posts) },
          { key: 'suspCount', label: 'С признаками', num: true, html: c => num(c.suspCount) },
          { key: 'history', label: 'История с', sort: c => c.firstDate || 0, html: c => (c.firstDate ? fmtDate(c.firstDate) : '—') },
          { key: 'selected', label: 'Сбор', sort: c => (c.selected ? 1 : 0), html: c => (c.row ? pickBtn(c.row) + (admin && c.row.selected ? ` <button class="btn sm" data-wa-cmd="reload_history" data-arg="${esc(c.row.jid)}" title="Загрузить историю этой группы заново">${icon('download')}</button>` : '') : '<span class="small muted">не выбрана — собранное сохранено</span>') },
        ], [...new Set([...picked.map(r => r.jid), ...groups.map(c => c.extra?.jid)])].filter(Boolean).map(j => {
          const c = byJid.get(j) || {}, row = chats.find(r => r.jid === j);
          return { ...c, title: c.title || row?.title || j, row, selected: !!row?.selected,
            state: [row?.selected ? row.status || 'ждёт сборщика' : 'снята с наблюдения', row?.collected_at ? 'обновлено ' + fmtDT(parseDate(row.collected_at)) : ''].filter(Boolean).join(' · ') };
        }), { sortKey: 'selected', href: c => (c.id ? '#source/' + c.id : '') })
        : '<div class="empty">Пока ни одна группа не выбрана. Отметьте до 3 в списке «Чаты аккаунта» ниже.</div>'}</div>
      <div class="card section"><div class="card-head"><div><h2>Чаты аккаунта</h2><div class="sub">Группы, в которых состоит аккаунт мониторинга. Сохраняются только названия и число участников — пока группу не выберут</div></div>
        <div class="toolbar"><span class="chip ${picked.length >= WA_MAX ? 'warning' : 'info'}">выбрано ${picked.length} из ${WA_MAX}</span></div></div>
        ${active.length ? `<div class="card-body filters" id="wa-filters"><label class="field">Поиск по названию<input type="search" name="q" value="${esc(f.q)}" placeholder="например: инвест"></label></div>` + S.sortTable('wa-chats', [
          { key: 'title', label: 'Группа', html: r => `${esc(r.title || r.jid)}${byJid.get(r.jid) ? ` · <a href="#source/${byJid.get(r.jid).id}">досье</a>` : ''}<div class="small muted">${esc(WA_KIND[r.kind] || r.kind || '')}${r.description ? ' · ' + esc(r.description.slice(0, 120)) : ''}</div>` },
          { key: 'participants', label: 'Участников', num: true, html: r => num(r.participants) },
          { key: 'status', label: 'Состояние', html: r => (r.selected ? `${esc(r.status || 'ждёт сборщика')}${r.messages ? ` · сообщений ${num(r.messages)}` : ''}${r.selected_by ? `<div class="small muted">выбрал ${esc(r.selected_by)}</div>` : ''}` : r.left_at ? '<span class="small muted">аккаунт вышел из группы</span>' : '—') },
          { key: 'selected', label: 'Сбор', sort: r => (r.selected ? 1 : 0), html: pickBtn },
        ], list, { sortKey: 'selected' })
        : `<div class="empty">Список появится, когда сборщик WhatsApp войдёт в аккаунт.${howto}</div>`}</div>
      <div class="card section"><div class="card-head"><div><h2>Внесено вручную</h2><div class="sub">Группы и номера вне аккаунта мониторинга · источников ${num(manual.list.length)}, публикаций ${num(manual.posts.length)}</div></div></div>
        ${S.socialManual.table('whatsapp')}</div>`;
  }
  S.page('whatsapp', 'Мониторинг · WhatsApp', whatsappPage);
  document.addEventListener('input', e => {
    const f = e.target.closest('#wa-filters input');
    if (!f) return;
    S.state.wa = { ...(S.state.wa || {}), q: f.value };
    clearTimeout(whatsappPage.t);
    whatsappPage.t = setTimeout(() => { S.render(); const x = document.querySelector('#wa-filters input'); if (x) { x.focus(); x.setSelectionRange(x.value.length, x.value.length); } }, 250);
  });
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-wa-pick]');
    if (!b) return;
    const jid = b.dataset.waPick, on = b.dataset.on === '1';
    const row = (C().wa_chats || []).find(r => r.jid === jid);
    if (on && (C().wa_chats || []).filter(r => r.selected).length >= WA_MAX) { S.toast(`Можно выбрать не больше ${WA_MAX} групп: сначала снимите выбор с другой`, true); return; }
    if (!on && !confirm(`Снять «${row?.title || jid}» с наблюдения? Собранные сообщения останутся в базе, новые собираться не будут.`)) return;
    S.control(() => S.write('PATCH', 'wa_chats', { selected: on }, 'jid=eq.' + encodeURIComponent(jid)),
      on ? `«${row?.title || jid}» выбрана: сборщик начнёт сбор в течение минуты (участники, история, новые сообщения)` : `«${row?.title || jid}» снята с наблюдения`);
  });
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-wa-cmd]');
    if (!b || b.disabled) return;
    const command = b.dataset.waCmd, arg = b.dataset.arg || null;
    const row = arg && (C().wa_chats || []).find(r => r.jid === arg);
    if (command === 'logout' && !confirm('Выйти из WhatsApp? Устройство SERPIN будет удалено из «Связанных устройств», сбор остановится до нового входа по QR (он появится здесь). Собранное и выбор групп сохранятся.')) return;
    if (command === 'reload_history' && !confirm(`Загрузить историю ${row ? `«${row.title}»` : 'выбранных групп'} заново? Уже сохранённые сообщения не продублируются.`)) return;
    S.control(() => S.write('POST', 'wa_commands', { command, arg }), `Команда отправлена сборщику: ${CMD_RU[command]}`);
  });

  // пока открыт раздел WhatsApp — состояние сборщика, QR и команды обновляются каждые 4 с (остальной сайт — раз в минуту)
  let busy = false;
  setInterval(async () => {
    if (busy || document.hidden || !/^#whatsapp/.test(location.hash) || !S.D.m) return;
    busy = true;
    try {
      const sig = t => JSON.stringify(C()[t] || []);
      const before = ['worker_state', 'wa_login', 'wa_commands', 'wa_chats'].map(sig).join('|');
      const [ws, login, cmds, chats] = await Promise.all([S.rest('worker_state', 'order=key'), S.rest('wa_login', 'order=key').catch(() => []),
        S.rest('wa_commands', 'order=id.desc&limit=50').catch(() => []), S.rest('wa_chats', 'order=title').catch(() => C().wa_chats || [])]);
      for (const [t, v] of [['worker_state', ws], ['wa_login', login], ['wa_commands', cmds], ['wa_chats', chats]]) {
        if (S.D.serverCtrl) S.D.serverCtrl[t] = v;
        if (!S.testMode() || !['wa_chats', 'wa_commands'].includes(t)) C()[t] = v;
      }
      const typing = document.activeElement && /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName);
      if (!typing && ['worker_state', 'wa_login', 'wa_commands', 'wa_chats'].map(sig).join('|') !== before) S.render();
    } catch { /* нет сети — попробуем через 4 с */ } finally { busy = false; }
  }, 4000);
})();
