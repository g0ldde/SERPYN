/* Очередь сообщений на анализ AI — тот же порядок, что у сборщика (tg/serpin_tg/ai.py → queued):
   сначала Telegram (новые первыми), в каждом пакете гарантирована доля WhatsApp — так AI не уходит целиком на Telegram.
   Путь сообщения: собрано → фильтр словаря (бытовое отсеивается без AI) → очередь → разобрано AI. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, fmtDT, icon } = S;
  const BATCH = 100, WA_SHARE = 0.25;  // как в сборщике: ai-export --limit 100, AI_WA_SHARE

  /** Порядок очереди: Telegram первым, четверть пакета — WhatsApp (если есть); неиспользованная доля отдаётся другой площадке. */
  function order(M) {
    const q = M.content.filter(m => m.filter_status === 'queued').sort((a, b) => (b.d || 0) - (a.d || 0) || b.id - a.id);
    const isWa = m => !S.isTg(M.channels.get(m.channel_id));
    const tg = q.filter(m => !isWa(m)), wa = q.filter(isWa);
    let waN = Math.min(wa.length, Math.max(wa.length ? 1 : 0, Math.round(BATCH * WA_SHARE)));
    const tgN = Math.min(tg.length, BATCH - waN);
    waN = Math.min(wa.length, BATCH - tgN);
    const next = [...tg.slice(0, tgN), ...wa.slice(0, waN)];
    const rest = [...tg.slice(tgN), ...wa.slice(waN)];
    return { all: q, tg, wa, next, rest };
  }
  S.aiQueue = order;
  const plat = c => (S.isTg(c) ? '<span class="plat tg">Telegram</span>' : '<span class="plat wa">WhatsApp</span>');

  /* Кнопка «Отправить на анализ»: сайт ставит команду (ai_commands), анализ выполняет компьютер сборщика через Claude. */
  const C = () => S.D.ctrl;
  const active = () => (C().ai_commands || []).find(r => r.status === 'new' || r.status === 'running');
  function analyzeCard(o) {
    const admin = S.D.role === 'admin', run = active(), last = (C().ai_commands || [])[0];
    const st = (C().worker_state || []).find(r => r.key === 'ai'), eng = st && S.json(st.value);
    const alive = st && Date.now() - S.parseDate(st.updated_at) < 5 * 60e3;
    const why = !admin ? 'Отправить на анализ может администратор' : S.testMode() ? 'Выключите тестовый режим: анализ работает с настоящей очередью'
      : !alive ? 'Компьютер сборщика не на связи: запустите start.bat' : !eng.ready ? eng.hint : !o.all.length ? 'Очередь пуста' : '';
    const btn = (n, label, cls) => `<button class="btn ${cls}" data-ai-run="${n}" ${why || run ? 'disabled' : ''}>${icon('ai')} ${label}</button>`;
    const pc = run && run.total ? Math.round((run.done || 0) / run.total * 100) : 0;
    const body = run ? `<div aria-live="polite"><div class="small" style="margin-bottom:6px"><b>Идёт анализ:</b> ${run.total ? `разобрано ${num(run.done || 0)} из ${num(run.total)}` : run.status === 'new' ? 'ждёт сборщика' : 'готовим сообщения'}
          <span class="muted">· запущен ${fmtDT(S.parseDate(run.created_at))}. Страницу можно закрыть: анализ продолжится</span></div>
          <div class="share-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pc}"><i class="tg" style="width:${pc}%"></i></div></div>`
      : `${why ? `<p class="small" style="margin:0">${esc(why)}</p>` : ''}
         ${last ? `<p class="small muted" style="margin:${why ? '8px' : 0} 0 0"><b>Последний анализ</b> ${fmtDT(S.parseDate(last.updated_at))}${last.created_by ? ', ' + esc(last.created_by) : ''}:
           <span class="chip ${last.status === 'done' ? 'success' : 'danger'}">${last.status === 'done' ? 'выполнен' : 'не выполнен'}</span> ${esc(last.result || '')}</p>` : ''}`;
    return `<div class="card section"><div class="card-head"><div><h2>Анализ очереди</h2>
        <div class="sub">AI определит класс каждого сообщения и признаки S1–S10 с цитатами${eng && eng.ready ? ` · ${esc(eng.engine)}` : ''}</div></div>
        <div class="toolbar">${btn(BATCH, `Отправить на анализ: ${num(Math.min(BATCH, o.all.length))}`, 'primary')}${o.all.length > BATCH ? btn(0, `Вся очередь: ${num(o.all.length)}`, '') : ''}</div></div>
      ${body.trim() ? `<div class="card-body">${body}</div>` : ''}</div>`;
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-ai-run]');
    if (!b || b.disabled) return;
    const n = Number(b.dataset.aiRun);
    b.disabled = true;  // двойной щелчок не ставит вторую команду
    S.control(() => S.write('POST', 'ai_commands', { max_messages: n || null }), 'Сообщения отправлены на анализ');
  });
  // пока анализ идёт — ход обновляется каждые 3 с, разобранные сообщения подгружаются по мере готовности
  let busy = false;
  setInterval(async () => {
    const run = S.D.m && active();
    if (busy || !run || document.hidden || S.testMode()) return;
    busy = true;
    try {
      const rows = await S.rest('ai_commands', 'order=id.desc&limit=20');
      const r = rows.find(x => x.id === run.id);
      if (r && (r.done !== run.done || r.status !== run.status || r.total !== run.total)) {
        if (S.D.serverCtrl) S.D.serverCtrl.ai_commands = rows;
        C().ai_commands = rows;
        await S.D.load();
        if (r.status === 'done' || r.status === 'failed') S.toast(r.result || 'Анализ завершён', r.status === 'failed');
        const typing = document.activeElement && /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName);
        if (!typing) S.render();
      }
    } catch { /* нет сети — попробуем через 3 с */ } finally { busy = false; }
  }, 3000);

  S.page('aiqueue', 'Очередь на анализ', M => {
    const o = order(M), all = M.content.filter(m => !m.service_action);
    const by = s => all.filter(m => m.filter_status === s).length;
    const day = Date.now() - 864e5;
    const doneDay = all.filter(m => m.filter_status === 'done' && m.ai_analyzed_at && new Date(m.ai_analyzed_at) >= day).length;
    const tgShare = o.next.length ? Math.round(o.next.filter(m => S.isTg(M.channels.get(m.channel_id))).length / o.next.length * 100) : 0;
    const chats = [...M.channels.values()].map(c => {
      const ms = all.filter(m => m.channel_id === c.id);
      return { c, queued: ms.filter(m => m.filter_status === 'queued').length, done: ms.filter(m => m.filter_status === 'done').length,
        skipped: ms.filter(m => m.filter_status === 'skipped').length, susp: ms.filter(m => m.susp).length };
    }).filter(x => x.queued || x.done).sort((a, b) => b.queued - a.queued || b.susp - a.susp);
    const recent = all.filter(m => m.filter_status === 'done' && m.msg_class).sort((a, b) => String(b.ai_analyzed_at || '').localeCompare(String(a.ai_analyzed_at || ''))).slice(0, 8);
    const row = (m, i) => { const c = M.channels.get(m.channel_id) || {};
      return `<tr class="q-row"><td class="num">${i + 1}</td><td>${plat(c)}</td><td><a href="#source/${c.id}">${esc(c.title || '—')}</a><div class="small muted">${esc(S.personName(M, m.sender_person_id))}</div></td>
        <td class="small">${fmtDT(m.d)}</td><td><div class="q-text">${esc((m.text || '').slice(0, 400))}</div></td>
        <td class="small">${(m.matched_keywords || []).slice(0, 3).map(k => `<span class="chip">${esc(k)}</span>`).join(' ') || '<span class="muted">эвристика</span>'}</td></tr>`; };
    return `
      <div class="page-head"><div><h1>Очередь на анализ</h1>
        <p class="desc">Каждое собранное сообщение сначала проходит фильтр словаря (без AI): бытовое отсеивается сразу и не тратит AI. Остальное встаёт в очередь — её разбирает AI: класс сообщения, признаки S1–S10 с дословными цитатами.
          Порядок: сначала Telegram (новые первыми), в каждом пакете из ${BATCH} сообщений четверть гарантирована WhatsApp — так хватает и на WhatsApp, где сообщений меньше.</p></div>
        <div class="toolbar"><a class="btn" href="#monitoring">${icon('monitoring')} Результаты анализа</a></div></div>
      <div class="pipe">
        <div class="step"><span class="n">${num(all.length)}</span><span class="t">собрано сообщений</span></div>
        <div class="step"><span class="n">${num(by('pending'))}</span><span class="t">ждут фильтра словаря</span></div>
        <div class="step"><span class="n">${num(by('skipped'))}</span><span class="t">отсеяно фильтром — AI не нужен</span></div>
        <div class="step hot"><span class="n">${num(o.all.length)}</span><span class="t">в очереди на AI: Telegram ${num(o.tg.length)} · WhatsApp ${num(o.wa.length)}</span></div>
        <div class="step"><span class="n">${num(by('done'))}</span><span class="t">разобрано AI${doneDay ? ` · за сутки ${num(doneDay)}` : ''}</span></div>
      </div>
      ${analyzeCard(o)}
      <div class="card section"><div class="card-head"><div><h2>Следующий пакет на анализ</h2>
          <div class="sub">${o.next.length ? `${num(o.next.length)} сообщений: Telegram ${tgShare}% · WhatsApp ${100 - tgShare}%${o.rest.length ? ` · после него в очереди ещё ${num(o.rest.length)}` : ''}` : 'Очередь пуста — всё собранное разобрано'}</div></div>
          ${o.next.length ? `<div style="width:220px"><div class="share-bar"><i class="tg" style="width:${tgShare}%"></i><i class="wa" style="width:${100 - tgShare}%"></i></div></div>` : ''}</div>
        ${o.next.length ? `<div class="table-wrap"><table><thead><tr><th class="num">№</th><th>Площадка</th><th>Чат, автор</th><th>Дата</th><th>Текст</th><th>Почему в очереди</th></tr></thead>
          <tbody>${o.next.slice(0, 40).map(row).join('')}</tbody></table></div>${o.next.length > 40 ? `<p class="small muted" style="padding:0 16px 12px">… и ещё ${num(o.next.length - 40)} в этом пакете</p>` : ''}`
          : '<div class="empty">Новых сообщений для AI нет. Как только сборщики соберут новые сообщения с признаками, они появятся здесь.</div>'}</div>
      <div class="grid g-2 section">
        <div class="card"><div class="card-head"><h2>По чатам</h2><span class="sub">в очереди и разобрано</span></div>
          ${chats.length ? `<div class="table-wrap"><table><thead><tr><th>Чат</th><th class="num">В очереди</th><th class="num">Разобрано</th><th class="num">С признаками</th></tr></thead><tbody>
            ${chats.map(x => `<tr><td>${plat(x.c)} <a href="#source/${x.c.id}">${esc(x.c.title)}</a></td><td class="num">${x.queued ? `<b>${num(x.queued)}</b>` : '—'}</td><td class="num">${num(x.done)}</td><td class="num">${num(x.susp)}</td></tr>`).join('')}
          </tbody></table></div>` : '<div class="empty">Пока пусто</div>'}</div>
        <div class="card"><div class="card-head"><h2>Только что разобрано</h2><a href="#monitoring">Все результаты →</a></div>
          ${recent.length ? `<ul class="alerts">${recent.map(m => { const c = M.channels.get(m.channel_id) || {};
            return `<li><a class="alert ${m.susp ? (m.risk >= 0.75 ? 'danger' : 'warning') : 'info'}" href="#source/${c.id}"><b>${esc(S.CLASSES[m.msg_class] || m.msg_class)} · ${esc(c.title || '')}</b>
              <span>${esc((m.text || '').slice(0, 120))}</span></a></li>`; }).join('')}</ul>` : '<div class="empty">Разобранных сообщений пока нет</div>'}</div>
      </div>`;
  });
})();
