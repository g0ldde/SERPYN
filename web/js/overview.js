/* Сводка (ТЗ п. 2.7): карта Казахстана с данными по городам, важное, ключевые цифры, динамика. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, kpi, fmtDT, parseDate, level, riskBadge, icon } = S;

  function important(M) {
    const c = S.D.ctrl, out = S.importantAlerts ? S.importantAlerts() : [];
    const w = c.worker_state.find(x => x.key === 'collector');
    const seen = w && parseDate(w.updated_at);
    const day = Date.now() - 864e5;
    const fresh = M.content.filter(m => m.susp && m.d && m.d >= day);
    if (fresh.length) out.push(['warning', `${num(fresh.length)} новых публикаций с признаками за сутки`, `из них высокой вероятности: ${fresh.filter(m => m.risk >= 0.75).length}`, '#monitoring']);
    for (const ch of [...M.channels.values()].filter(x => x.pyramidSigns).slice(0, 3)) {
      out.push(['danger', `«${ch.title}»: признаки финансовой пирамиды выявлены`, `${ch.signCodes.join(', ')} · риск ${Math.round(ch.score * 100)}`, `#source/${ch.id}`]);
    }
    const noLic = c.registry_checks.filter(r => r.status === 'not_found' || r.status === 'warning');
    if (noLic.length) out.push(['warning', `Проверки реестров без лицензии или с предупреждением: ${noLic.length}`, 'открыть досье', '#dossiers']);
    const pending = c.chat_queue.filter(r => r.status === 'new').length;
    if (pending) out.push(['info', `Чатов ждут решения: ${pending}`, 'найдены в сообщениях или предложены аналитиками', '#queue']);
    const highPeople = [...M.persons.values()].filter(p => p.level === 'HIGH').length;
    if (highPeople) out.push(['danger', `Участников с высоким риском: ${highPeople}`, 'признаки организующей или вербовочной активности', '#participants']);
    // рост числа участников ≥30% за 7 дней (ТЗ п. 4 — раннее предупреждение)
    for (const [cid, snaps] of M.snapshots) {
      const pts = snaps.filter(s => s.participants_count != null && parseDate(s.captured_at) >= Date.now() - 7 * 864e5);
      if (pts.length >= 2 && pts[0].participants_count && (pts[pts.length - 1].participants_count - pts[0].participants_count) / pts[0].participants_count >= 0.3) {
        out.push(['danger', `Резкий рост участников: «${M.channels.get(cid)?.title}»`, `${num(pts[0].participants_count)} → ${num(pts[pts.length - 1].participants_count)} за 7 дней`, `#source/${cid}`]);
      }
    }
    if (!out.length) out.push(['success', 'Срочного нет', 'новых сигналов не выявлено', '#monitoring']);
    const seenT = new Set();  // одно и то же событие из уведомлений и из расчёта — один раз
    return out.filter(x => { const k = x[1].replace(/\s+/g, ' ').trim(); if (seenT.has(k)) return false; seenT.add(k); return true; });
  }

  /** Состояние сборщика по отметке worker_state: на связи, нужен вход, не запущен. */
  function collector(key) {
    const w = S.D.ctrl.worker_state.find(x => x.key === key);
    let v = w && w.value;
    if (typeof v === 'string') { try { v = JSON.parse(v); } catch { v = {}; } }
    v = v || {};
    const seen = w && parseDate(w.updated_at), fresh = seen && Date.now() - seen < (key === 'whatsapp' ? 3 : 15) * 60e3;
    const text = String(v.status || v.mode || '');
    if (fresh && /QR|вход|пароль/i.test(text)) return ['warn', 'нужен вход', text.includes('пароль') ? 'введите облачный пароль в окне сборщика' : 'отсканируйте QR на сайте', 'Войти'];
    if (fresh) return ['ok', 'работает', `${v.phone ? v.phone + ' · ' : ''}обновлено ${fmtDT(seen)}`, 'Открыть'];
    return ['bad', 'не запущен', seen ? `последний раз ${fmtDT(seen)}` : 'ещё ни разу не запускался', 'Как запустить'];
  }
  const tile = (cls, ic, title, sub, go, href) => `<a class="status-tile ${cls}" href="${href}"><span class="ic">${icon(ic)}</span><div><b>${title}</b><span>${sub}</span></div><span class="go">${go} →</span></a>`;

  S.page('overview', 'Главная', M => {
    const c = S.D.ctrl;
    const stats = S.cityStats(M);
    const known = stats.filter(s => s.city);
    const susp = M.content.filter(m => m.susp);
    const s7 = susp.filter(m => m.d && m.d >= Date.now() - 7 * 864e5).length;
    const persons = [...M.persons.values()];
    const projHigh = c.projects.filter(p => p.risk_level === 'HIGH').length;
    const chPlat = p => [...M.channels.values()].filter(x => S.platOf(x) === p).length;
    const plat = ['telegram', 'whatsapp', 'facebook'].map(p => chPlat(p) + c.social_sources.filter(s => s.platform === p).length);
    const tg = collector('collector'), wa = collector('whatsapp');
    const unread = S.unreadAlerts(), urgent = unread.filter(a => a.severity === 'critical');
    const imp = important(M);
    const link = (href, html) => `<a class="kpi-link" href="${href}">${html}</a>`;
    return `
      <div class="page-head"><div><h1>Главная</h1>
        <p class="desc">Состояние мониторинга по Республике Казахстан: работают ли сборщики Telegram и WhatsApp, что требует внимания, ключевые цифры, карта и динамика. Данные обновляются сами раз в ${S.CFG.refreshSeconds} с.</p></div>
        <div class="toolbar quick"><a class="btn" href="#accounts">${icon('key')} Вход в аккаунты</a><a class="btn" href="#queue">${icon('plus')} Добавить чат Telegram</a><a class="btn" href="#whatsapp">${icon('whatsapp')} Группы WhatsApp</a><a class="btn primary" href="#graph">${icon('graph')} Граф связей</a></div></div>
      ${S.launchButtons ? S.launchButtons() : ''}
      <div class="status-row">
        ${tile(tg[0], 'monitoring', `Telegram: ${tg[1]}`, tg[2], tg[0] === 'ok' ? 'Открыть' : 'Войти', tg[0] === 'ok' ? '#monitoring' : '#accounts')}
        ${tile(wa[0], 'whatsapp', `WhatsApp: ${wa[1]}`, wa[2], wa[0] === 'ok' ? 'Открыть' : 'Войти', wa[0] === 'ok' ? '#whatsapp' : '#accounts')}
        ${(q => tile(q.all.length ? 'warn' : 'ok', 'ai', q.all.length ? `На анализ: ${num(q.all.length)}` : 'Очередь анализа пуста',
          q.all.length ? `Telegram ${num(q.tg.length)} · WhatsApp ${num(q.wa.length)}` : 'все собранные сообщения разобраны', 'Очередь', '#aiqueue'))(S.aiQueue(M))}
        ${tile(urgent.length ? 'bad' : unread.length ? 'warn' : 'ok', 'alerts', urgent.length ? `Срочных уведомлений: ${urgent.length}` : unread.length ? `Новых уведомлений: ${unread.length}` : 'Новых уведомлений нет',
          urgent.length ? esc(urgent[0].title) : unread.length ? 'откройте и отметьте прочитанными' : 'всё прочитано', 'Открыть', '#alerts')}
      </div>
      <div class="grid g-kpi">
        ${link('#monitoring', kpi('Публикации с признаками', num(susp.length), `за 7 дней: ${num(s7)}`, 'warning'))}
        ${link('#sources', kpi('Источники', num(plat[0] + plat[1] + plat[2]), `Telegram ${plat[0]} · WhatsApp ${plat[1]} · Facebook ${plat[2]}`, 'blue'))}
        ${link('#participants', kpi('Участники с признаками', num(persons.filter(p => p.level !== 'LOW').length), `высокий риск: ${persons.filter(p => p.level === 'HIGH').length}`, 'cyan'))}
        ${link('#dossiers', kpi('Проекты под наблюдением', num(c.projects.length), `высокий риск: ${projHigh}`, 'danger'))}
      </div>
      <div class="grid g-2 section">
        <div class="card"><div class="card-head"><h2>Требует внимания</h2><a href="#alerts">Все уведомления →</a></div>
          <ul class="alerts">${imp.slice(0, 6).map(([tone, title, sub, href]) => `<li><a href="${href}" class="alert ${tone}"><b>${esc(title)}</b><span>${esc(sub)}</span></a></li>`).join('')}</ul></div>
        <div class="card"><div class="card-head"><h2>Каналы и группы по риску</h2><a href="#sources">Все →</a></div>
          ${S.sourcesTable(M, [...M.channels.values()].sort((a, b) => b.score - a.score).slice(0, 6), 'ov-src')}</div>
      </div>
      <div class="grid g-2 section">
        <div class="card"><div class="card-head"><h2>Карта Казахстана</h2>
          <div class="legend"><span><i style="background:var(--danger)"></i>высокий риск</span><span><i style="background:var(--warning)"></i>средний</span><span><i style="background:var(--blue)"></i>прочие</span></div></div>
          <div class="card-body map-wrap">${S.kzMap(stats)}
            ${known.length ? `<div class="chips" style="margin-top:8px">${known.slice(0, 8).map(s => `<a class="chip ${s.high ? 'danger' : ''}" href="#" data-city="${esc(s.city)}">${esc(S.cityName(s.city))}: ${num(s.susp)}</a>`).join('')}</div>`
              : '<p class="small muted" style="margin:8px 0 0">Города появятся, когда их названия встретятся в сообщениях или их укажут в досье. Нажмите на город — откроются его публикации.</p>'}</div></div>
        <div class="card"><div class="card-head"><h2>Динамика за 30 дней</h2>
          <div class="legend"><span><i style="background:var(--cyan);opacity:.45"></i>все публикации</span><span><i style="background:var(--blue)"></i>с признаками</span></div></div>
          <div class="card-body">${S.trendChart(M, 30)}</div></div>
      </div>`;
  });

  // клик по городу на карте или в таблице → публикации этого города
  document.addEventListener('click', e => {
    const el = e.target.closest('[data-city]');
    if (!el) return;
    e.preventDefault();
    S.state.mon = { ...S.state.mon, city: el.dataset.city, all: true, limit: 30 };
    location.hash = '#monitoring';
  });
})();
