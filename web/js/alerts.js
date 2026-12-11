/* Уведомления раннего предупреждения (ТЗ п. 4) и приоритизация проверок (п. 4.6).
   Уведомления создаёт сборщик по правилам (tg/serpin_tg/alerts.py) или сотрудник вручную; здесь — чтение, «в работу», «закрыто», комментарий. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, fmtDT, parseDate, riskBadge, icon } = S;
  const C = () => S.D.ctrl;
  const SEV = { critical: ['Срочно', 'danger'], high: ['Важно', 'warning'], info: ['Для сведения', 'info'] };
  const STAT = { new: 'Новое', in_work: 'В работе', closed: 'Закрыто' };
  const TYPE = {
    pyramid_signs: 'Признаки пирамиды', posts_burst: 'Массовые публикации', victim_complaints: 'Жалобы пострадавших', members_growth: 'Рост участников',
    shared_identifier: 'Общие реквизиты', referral_growth: 'Рост реферальных ссылок', new_groups: 'Новые группы', multi_platform: 'Несколько площадок',
    registry_warning: 'Предупреждение регулятора', site_changed: 'Изменился сайт', young_domain: 'Молодой домен', osint: 'Жалобы в интернете', manual: 'Вручную',
  };
  const me = () => (S.session?.email || '').toLowerCase();
  const isRead = a => (a.read_by || []).map(x => String(x).toLowerCase()).includes(me());
  const st = { status: 'open', severity: '', type: '' };

  function evidence(M, a) {
    return (a.evidence || []).map(ev => {
      if (ev.message_id) { const m = M.messages.get(Number(ev.message_id)); const url = ev.url || (m && S.link(M, m)); return url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${icon('external')} сообщение ${m ? S.fmtDate(m.d) : ''}</a>` : `<span>сообщение #${esc(ev.message_id)}</span>`; }
      if (ev.url) return `<a href="${esc(ev.url)}" target="_blank" rel="noopener noreferrer nofollow">${icon('external')} ${esc(ev.url.slice(0, 60))}</a>`;
      if (ev.registry_check_id) return '<span>проверка реестра</span>';
      return '';
    }).filter(Boolean).join(' · ');
  }
  function row(M, a, focus) {
    const target = a.target_type && a.target_id != null ? `<a href="${S.hrefOf(a.target_type, Number(a.target_id))}">${esc(S.TYPE_NAME[a.target_type] || a.target_type)}: ${esc(S.titleOf(a.target_type, Number(a.target_id)))}</a>` : '';
    return `<div class="alert-row ${a.severity} ${isRead(a) ? '' : 'unread'} ${a.status === 'closed' ? 'closed' : ''} ${focus ? 'focus' : ''}" id="alert-${a.id}">
      <span class="stripe"></span>
      <div><div class="a-title">${esc(a.title)}</div>${a.body ? `<div class="a-body">${esc(a.body)}</div>` : ''}
        <div class="a-meta"><span class="chip ${SEV[a.severity][1]}">${SEV[a.severity][0]}</span><span class="chip">${esc(TYPE[a.type] || a.type)}</span>${target}
          <span>${fmtDT(parseDate(a.created_at))} · ${esc(a.created_by || 'сборщик')}</span>${evidence(M, a)}
          ${a.status !== 'new' ? `<span>${esc(STAT[a.status])}${a.updated_by ? ': ' + esc(a.updated_by) : ''}</span>` : ''}${a.sent_to_bot ? '<span>отправлено ботом</span>' : ''}</div>
        ${a.comment ? `<div class="small" style="margin-top:6px"><b>Комментарий:</b> ${esc(a.comment)}</div>` : ''}
        <div class="small muted" style="margin-top:4px">${a.type === 'manual' ? '' : 'Автоматический вывод — требует проверки сотрудником. '}Прочитали: ${esc((a.read_by || []).join(', ') || 'никто')}</div></div>
      <div class="toolbar" style="align-items:flex-start">
        ${isRead(a) ? '' : `<button class="btn sm" data-al="read" data-id="${a.id}">${icon('check')} Прочитано</button>`}
        ${a.status !== 'in_work' && a.status !== 'closed' ? `<button class="btn sm" data-al="in_work" data-id="${a.id}">В работу</button>` : ''}
        ${a.status !== 'closed' ? `<button class="btn sm ghost" data-al="closed" data-id="${a.id}">Закрыть</button>` : `<button class="btn sm ghost" data-al="new" data-id="${a.id}">Открыть снова</button>`}
        <button class="btn sm ghost" data-al="comment" data-id="${a.id}" title="Комментарий">${icon('edit')}</button></div></div>`;
  }

  S.page('alerts', 'Уведомления', (M, id) => {
    const all = C().alerts;
    const list = all.filter(a => (st.status === 'open' ? a.status !== 'closed' : !st.status || a.status === st.status)
      && (!st.severity || a.severity === st.severity) && (!st.type || a.type === st.type));
    const unread = S.unreadAlerts();
    const opt = (k, cur, label, vals) => `<select data-alf="${k}"><option value="">${label}</option>${Object.entries(vals).map(([v, t]) => `<option value="${v}" ${cur === v ? 'selected' : ''}>${esc(Array.isArray(t) ? t[0] : t)}</option>`).join('')}</select>`;
    if (id != null) setTimeout(() => document.getElementById('alert-' + id)?.scrollIntoView({ block: 'center' }), 50);
    return `
      <div class="page-head"><div><div class="eyebrow">Модуль раннего предупреждения</div><h1>Уведомления</h1>
        <p class="desc">Сборщик сам проверяет правила: резкий рост участников, массовые публикации с признаками, новые группы, рост реферальных ссылок, одинаковые реквизиты в разных чатах, проект на нескольких площадках, жалобы, предупреждения регулятора, изменения сайтов.
          Одно событие — одно уведомление. Эти же записи читает бот (поле «отправлено ботом»).</p></div>
        <div class="toolbar">${unread.length ? `<button class="btn" data-al="read-all">${icon('check')} Прочитать все (${num(unread.length)})</button>` : ''}
          <button class="btn primary" data-al="new-alert">${icon('plus')} Новое уведомление</button></div></div>
      <div class="grid g-kpi">
        ${S.kpi('Не прочитано', num(unread.length), 'вами', 'blue')}
        ${S.kpi('Срочных открытых', num(all.filter(a => a.severity === 'critical' && a.status !== 'closed').length), 'признаки пирамиды, рост, регулятор', 'danger')}
        ${S.kpi('В работе', num(all.filter(a => a.status === 'in_work').length), '', 'warning')}
        ${S.kpi('За 7 дней', num(all.filter(a => parseDate(a.created_at) >= Date.now() - 7 * 864e5).length), `всего: ${num(all.length)}`, 'cyan')}
      </div>
      <div class="card section"><div class="card-head"><div class="toolbar">
          ${opt('status', st.status, 'Все', { open: 'Открытые', ...STAT })}${opt('severity', st.severity, 'Любая важность', SEV)}${opt('type', st.type, 'Все правила', TYPE)}</div>
        <span class="sub">${num(list.length)}</span></div>
        ${list.map(a => row(M, a, Number(a.id) === id)).join('') || '<div class="empty">Уведомлений нет.</div>'}</div>`;
  });

  async function patch(id, body, ok) { await S.control(() => S.write('PATCH', 'alerts', body, 'id=eq.' + id), ok); }
  const byId = id => C().alerts.find(a => Number(a.id) === Number(id));
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-al]');
    if (!b) return;
    const a = byId(b.dataset.id), act = b.dataset.al;
    const withRead = x => [...new Set([...(x.read_by || []), S.session?.email].filter(Boolean))];
    if (act === 'read') await patch(a.id, { read_by: withRead(a) }, 'Отмечено как прочитанное');
    if (['in_work', 'closed', 'new'].includes(act)) await patch(a.id, { status: act, read_by: withRead(a) }, 'Статус: ' + STAT[act].toLowerCase());
    if (act === 'comment') {
      const text = prompt('Комментарий к уведомлению', a.comment || '');
      if (text != null) await patch(a.id, { comment: text.trim() || null, read_by: withRead(a) }, 'Комментарий сохранён');
    }
    if (act === 'read-all') {
      const list = S.unreadAlerts();
      await S.control(async () => { for (const x of list) await S.write('PATCH', 'alerts', { read_by: withRead(x) }, 'id=eq.' + x.id); }, `Прочитано: ${list.length}`);
    }
    if (act === 'new-alert') {
      S.modal('Новое уведомление', S.inp('title', 'Что произошло', '', 'required') + S.sel('severity', 'Важность', { high: 'Важно', critical: 'Срочно', info: 'Для сведения' }, 'high')
        + S.inp('target', 'Ссылка на досье (необязательно), например #project/3 или #source/12', location.hash.startsWith('#alerts') ? '' : location.hash) + S.area('body', 'Подробности', ''), 'alert-new');
    }
  });
  document.addEventListener('submit', async e => {
    const f = e.target.closest('[data-dz-form="alert-new"]');
    if (!f) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const d = Object.fromEntries(new FormData(f));
    const m = (d.target || '').match(/#(project|source|participant|social|identifier)\/(\d+)/);
    const tt = m && { project: 'project', source: 'channel', participant: 'person', social: 'social', identifier: 'identifier' }[m[1]];
    const ok = await S.control(() => S.write('POST', 'alerts', { type: 'manual', severity: d.severity, title: d.title.trim(), body: d.body.trim() || null,
      target_type: tt || null, target_id: m ? Number(m[2]) : null, evidence: [], read_by: [S.session?.email].filter(Boolean) }), 'Уведомление создано');
    if (ok) f.closest('.modal-back')?.remove();
  }, true);
  document.addEventListener('change', e => {
    const k = e.target.dataset && e.target.dataset.alf;
    if (!k) return;
    st[k] = e.target.value; S.render();
  });

  /* ================= приоритет проверок (ТЗ п. 4.6) ================= */
  // Вклад в приоритет, 0–100: риск 45, масштаб 15, скорость роста 15, активность распространителей 15, реестры 10.
  const W = { risk: 45, scale: 15, growth: 15, activity: 15, registry: 10 };
  const REG_W = { warning: 1, not_found: 0.8, activity_mismatch: 0.6, unknown: 0.4, none: 0.4, found_licensed: 0 };
  function regFactor(checks) {
    const v = Object.values(checks).map(r => r.status);
    const k = v.includes('warning') ? 'warning' : v.includes('activity_mismatch') ? 'activity_mismatch' : v.includes('found_licensed') ? 'found_licensed' : v.includes('not_found') ? 'not_found' : v.length ? 'unknown' : 'none';
    return [REG_W[k], { warning: 'в списке предупреждений', activity_mismatch: 'вид деятельности не совпадает', found_licensed: 'лицензия найдена', not_found: 'лицензия не найдена', unknown: 'не удалось проверить', none: 'не проверялось' }[k]];
  }
  const recent = (msgs, days = 7) => msgs.filter(m => m.susp && m.d && m.d >= Date.now() - days * 864e5).length;
  function scoreOf(parts) { const total = Math.round(Object.entries(parts).reduce((s, [k, v]) => s + W[k] * Math.max(0, Math.min(1, v[0])), 0)); return { total, prio: total >= 60 ? 'HIGH' : total >= 35 ? 'MEDIUM' : 'LOW', parts }; }
  function objects(M) {
    const out = [], inProj = new Set();
    for (const p of C().projects) {
      if (p.status !== 'active') continue;
      const r = S.projectRisk(p.id), st = S.projectStats(p.id);
      r.chIds.forEach(id => inProj.add(id));
      const g = Math.max(0, ...st.chans.map(c => c.growth?.rate || 0));
      const checks = S.lastChecks(C().registry_checks.filter(x => (x.target_type === 'project' && Number(x.target_id) === Number(p.id)) || (x.target_type === 'channel' && r.chIds.includes(Number(x.target_id)))));
      const act = st.chans.reduce((s, c) => s + recent(M.byChannel.get(c.id) || []), 0);
      out.push({ type: 'project', id: Number(p.id), name: p.name, href: '#project/' + p.id, level: p.risk_level || r.level, ...scoreOf({
        risk: [r.points / 100, `${S.LEVEL_RU[p.risk_level || r.level]} риск, ${r.points} баллов`], scale: [Math.log10(1 + st.audience) / 5, `аудитория ${num(st.audience)}, площадок ${st.chans.length + st.social.length}`],
        growth: [g / 0.5, g ? `рост +${Math.round(g * 100)}% за 7 дней` : 'роста нет'], activity: [act / 20 + st.spreaders / 10, `${act} публикаций с признаками за 7 дней, распространителей ${st.spreaders}`],
        registry: regFactor(checks) }) });
    }
    for (const c of M.channels.values()) {
      if (inProj.has(c.id) || (!c.suspCount && c.level === 'LOW')) continue;
      const checks = S.lastChecks(C().registry_checks.filter(x => x.target_type === 'channel' && Number(x.target_id) === c.id));
      const act = recent(M.byChannel.get(c.id) || []);
      out.push({ type: 'channel', id: c.id, name: c.title, href: '#source/' + c.id, level: c.manual?.risk_level || c.level, ...scoreOf({
        risk: [c.points / 100, `${S.LEVEL_RU[c.level]} риск, ${c.points} баллов`], scale: [Math.log10(1 + (c.participants_count || 0)) / 5, `участников ${num(c.participants_count || 0)}`],
        growth: [(c.growth?.rate || 0) / 0.5, c.growth ? `рост ${c.growth.rate >= 0 ? '+' : ''}${Math.round(c.growth.rate * 100)}% за 7 дней` : 'нет снимков'],
        activity: [act / 20, `${act} публикаций с признаками за 7 дней`], registry: regFactor(checks) }) });
    }
    return out.sort((a, b) => b.total - a.total);
  }
  function people(M) {
    return [...M.persons.values()].filter(p => p.level !== 'LOW' || p.suspCount >= 3).map(p => {
      const act = recent(M.bySender.get(p.id) || []);
      return { type: 'person', id: p.id, name: S.personName(M, p.id), href: '#participant/' + p.id, level: p.manual?.risk_level || p.level, ...scoreOf({
        risk: [p.points / 100, `${S.LEVEL_RU[p.level]} риск, ${p.points} баллов${p.notes.length ? ' · ' + p.notes.join(', ') : ''}`], scale: [p.groups / 5 + p.adminGroups / 2, `чатов ${p.groups}, администрирует ${p.adminGroups}`],
        growth: [p.invited / 10, `привлёк участников: ${p.invited}`], activity: [act / 10, `${act} сообщений с признаками за 7 дней`],
        registry: [p.refs ? 0.8 : 0.2, p.refs ? `реферальные ссылки: ${p.refs}` : 'реф. ссылок нет'] }) };
    }).sort((a, b) => b.total - a.total);
  }
  const PARTS_RU = { risk: 'Риск', scale: 'Масштаб', growth: 'Рост', activity: 'Активность', registry: 'Реестры' };
  const PARTS_PEOPLE = { risk: 'Риск', scale: 'Охват', growth: 'Привлечение', activity: 'Активность', registry: 'Реф. ссылки' };
  function table(id, rows, names) {
    return S.sortTable(id, [
      { key: 'total', label: 'Приоритет', num: true, html: r => `${riskBadge(r.total >= 60 ? 'HIGH' : r.total >= 35 ? 'MEDIUM' : 'LOW')} <span class="prio-score">${r.total}</span>` },
      { key: 'name', label: 'Объект', html: r => `<a href="${r.href}">${esc(r.name)}</a><div class="small muted">${esc(S.TYPE_NAME[r.type] || '')} · уровень риска ${esc(S.LEVEL_RU[r.level].toLowerCase())}</div>` },
      { key: 'why', label: 'Из чего сложился', sort: () => 0, html: r => `<div class="small">${Object.entries(r.parts).map(([k, v]) => `<div><b>${names[k]}</b> +${Math.round(W[k] * Math.max(0, Math.min(1, v[0])))}: ${esc(v[1])}</div>`).join('')}</div>` },
    ], rows, { sortKey: 'total', href: r => r.href });
  }
  S.page('priority', 'Приоритет проверок', (M, id, sub) => {
    const tab = sub || 'projects';
    const rows = tab === 'people' ? people(M) : objects(M);
    const cnt = l => ['HIGH', 'MEDIUM', 'LOW'].map(x => l.filter(r => r.total >= (x === 'HIGH' ? 60 : x === 'MEDIUM' ? 35 : 0) && r.total < (x === 'HIGH' ? 101 : x === 'MEDIUM' ? 60 : 35)).length);
    const [h, m, l] = cnt(rows);
    return `<div class="page-head"><div><div class="eyebrow">Модуль приоритизации проверок</div><h1>Приоритет проверок</h1>
        <p class="desc">Кого проверять первым. Приоритет 0–100 складывается из уровня риска (до ${W.risk}), масштаба (${W.scale}), скорости роста (${W.growth}), активности распространителей (${W.activity}) и результатов проверки реестров (${W.registry}).
          Высокий — от 60, средний — от 35. Автоматический вывод — порядок может изменить сотрудник, задав уровень риска вручную в досье.</p></div>
        <div class="toolbar"><button class="btn" data-pr="excel">${icon('download')} Excel</button></div></div>
      <div class="grid g-kpi">${S.kpi('Высокий приоритет', num(h), 'проверить в первую очередь', 'danger')}${S.kpi('Средний', num(m), '', 'warning')}${S.kpi('Низкий', num(l), '', 'cyan')}${S.kpi('Всего в списке', num(rows.length), tab === 'people' ? 'участники с признаками' : 'проекты и каналы вне проектов', 'blue')}</div>
      <div class="tabs section"><a href="#priority/projects" class="${tab !== 'people' ? 'on' : ''}">Проекты и каналы</a><a href="#priority/people" class="${tab === 'people' ? 'on' : ''}">Лица</a></div>
      <div class="card">${rows.length ? table('prio-' + tab, rows, tab === 'people' ? PARTS_PEOPLE : PARTS_RU) : '<div class="empty">Пока нечего проверять: объектов с признаками нет.</div>'}</div>`;
  });
  document.addEventListener('click', e => {
    if (!e.target.closest('[data-pr="excel"]')) return;
    const M = S.D.m, sheet = (name, rows, names) => ({ name, header: ['Приоритет', 'Уровень', 'Объект', 'Тип', ...Object.values(names)], rows: rows.map(r => [r.total, S.LEVEL_RU[r.total >= 60 ? 'HIGH' : r.total >= 35 ? 'MEDIUM' : 'LOW'], r.name, S.TYPE_NAME[r.type] || '', ...Object.keys(names).map(k => r.parts[k][1])]) });
    S.exportExcel(`Приоритет проверок на ${S.fmtDate(new Date())}`, [sheet('Проекты и каналы', objects(M), PARTS_RU), sheet('Лица', people(M), PARTS_PEOPLE)], { table: 'priority' });
  });

  /* ---------- «Важное» на сводке: открытые уведомления первыми ---------- */
  S.importantAlerts = () => S.unreadAlerts().filter(a => a.severity !== 'info').slice(0, 5)
    .map(a => [SEV[a.severity][1], a.title, (TYPE[a.type] || '') + ' · ' + fmtDT(parseDate(a.created_at)), '#alerts/' + a.id]);
  Object.assign(S, { priorityObjects: () => objects(S.D.m), priorityPeople: () => people(S.D.m) });
})();
