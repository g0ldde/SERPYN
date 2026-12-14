/* Вход в аккаунты мониторинга: Telegram и WhatsApp на одной странице, крупные кнопки «Войти», QR прямо здесь.
   QR присылают сборщики (tg/run.bat, whatsapp/run.bat), видит только admin. Пока страница открыта — состояние и QR обновляются каждые 4 с. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, icon, fmtDT, parseDate } = S;
  const C = () => S.D.ctrl;
  const open = { telegram: false, whatsapp: false };

  function stateOf(key) {
    const w = (C().worker_state || []).find(x => x.key === key);
    let v = w && w.value;
    if (typeof v === 'string') { try { v = JSON.parse(v); } catch { v = {}; } }
    v = v || {};
    const seen = w && parseDate(w.updated_at), text = String(v.status || v.mode || '');
    const alive = seen && Date.now() - seen < (key === 'whatsapp' ? 3 : 15) * 60e3;
    let s;
    if (alive && /пароль/i.test(text)) s = 'password';
    else if (alive && /QR|вход по|вышли/i.test(text)) s = 'qr';
    else if (alive && /блокир/i.test(text)) s = 'banned';
    else if (alive) s = 'ok';
    else s = 'off';
    return { s, seen, v, text };
  }
  function qrOf(table, key) {
    const r = (C()[table] || []).find(x => x.key === key);
    if (!r || !r.qr || !/^data:image\/svg\+xml[;,]/.test(r.qr)) return null;
    const exp = parseDate(r.expires_at);
    return { src: r.qr, fresh: !exp || exp > Date.now() - 5000 };
  }
  /** Нужно ли что-то сделать со входом (для кнопки в меню и главной). */
  function needs() {
    const t = stateOf('collector').s, w = stateOf('whatsapp').s;
    return { telegram: t !== 'ok', whatsapp: w !== 'ok', any: t !== 'ok' || w !== 'ok' };
  }
  S.accountsState = () => ({ telegram: stateOf('collector'), whatsapp: stateOf('whatsapp'), ...needs() });
  S.accountsButton = () => {
    if (!S.D.m) return '';
    const n = needs();
    return n.any ? `<a class="acc-btn" href="#accounts">${icon('key')} Войти: ${[n.telegram && 'Telegram', n.whatsapp && 'WhatsApp'].filter(Boolean).join(' и ')}</a>`
      : `<a class="acc-btn ok" href="#accounts">${icon('check')} Telegram и WhatsApp подключены</a>`;
  };

  /* Запуск сборщиков с локального сайта: окно run.bat открывается на этом компьютере. Сайт в интернете так не умеет. */
  const LOCAL = !!(window.SERPIN_CONFIG || {}).local;
  let procs = null, procsAt = 0;
  async function loadProcs(force) {
    if (!LOCAL || (!force && Date.now() - procsAt < 5000)) return;
    procsAt = Date.now();
    try {
      const before = JSON.stringify(procs);
      procs = await S.rest('collectors', 'select=*');
      if (JSON.stringify(procs) !== before) S.render();
    } catch (e) { /* сайт перезапускается */ }
  }
  /** Кнопки «Запустить» для сборщиков, которые не работают; пусто, если всё запущено или сайт не локальный. */
  S.launchButtons = (only, big) => {
    if (!LOCAL || !procs) { loadProcs(); return ''; }
    const st = { telegram: stateOf('collector').s, whatsapp: stateOf('whatsapp').s };
    const list = procs.filter(p => (!only || p.key === only) && p.can_start);
    const btn = p => p.running ? '' : p.starting
      ? `<button class="btn${big ? ' huge' : ''}" disabled>${icon('refresh')} ${esc(p.title)}: окно открывается…</button>`
      : `<button class="btn primary${big ? ' huge' : ''}" data-launch="${esc(p.key)}">${icon('play')} Запустить сбор ${esc(p.title)}</button>`;
    const off = list.filter(p => !p.running && !(st[p.key] === 'ok' && !p.starting));
    if (!off.length) return '';
    const both = !only && off.filter(p => !p.starting).length === 2 ? `<button class="btn" data-launch="all">${icon('play')} Запустить оба</button>` : '';
    return `<div class="launch">${off.map(btn).join('')}${both}<span class="small muted">Откроется окно сборщика на этом компьютере. Закроете окно — сбор остановится.</span></div>`;
  };

  const STATE_TEXT = {
    ok: ['ok', 'Вход выполнен — сбор идёт'], qr: ['warn', 'Ждёт вход по QR'], password: ['warn', 'Нужен облачный пароль'],
    banned: ['bad', 'Временная блокировка WhatsApp'], off: ['bad', 'Сборщик не запущен'],
  };
  function card(plat) {
    const tg = plat === 'telegram', st = stateOf(tg ? 'collector' : 'whatsapp'), admin = S.D.role === 'admin';
    const qr = tg ? qrOf('login_qr', 'telegram') : qrOf('wa_login', 'qr');
    const [cls, txt] = STATE_TEXT[st.s];
    const name = tg ? 'Telegram' : 'WhatsApp', run = tg ? 'tg\\run.bat' : 'whatsapp\\run.bat';
    const steps = tg ? ['Откройте Telegram на телефоне аккаунта мониторинга.', '«Настройки» → «Устройства» → «Подключить устройство».', 'Наведите камеру на QR. Код обновляется сам.']
      : ['Откройте WhatsApp на телефоне аккаунта мониторинга.', 'Android: ⋮ → «Связанные устройства»; iPhone: «Настройки» → «Связанные устройства».', '«Привязка устройства» → наведите камеру на QR. Код обновляется сам.'];
    const showQr = st.s === 'qr' || open[plat];
    let body = '';
    if (st.s === 'ok') {
      body = `<p style="margin:0">${st.v.phone ? `Номер: <b>${esc(st.v.phone)}</b> · ` : ''}последний сигнал ${fmtDT(st.seen)}.${tg ? '' : ` Групп в сборе: ${esc(String(st.v.selected ?? '—'))} из 3.`}</p>
        <div class="toolbar"><a class="btn" href="${tg ? '#queue' : '#whatsapp'}">${icon(tg ? 'queue' : 'whatsapp')} ${tg ? 'Очередь чатов' : 'Выбрать группы'}</a>
          ${!tg && admin ? `<button class="btn danger" data-acc-logout>${icon('logout')} Выйти и войти в другой аккаунт</button>` : ''}</div>`;
    } else if (st.s === 'password') {
      body = '<div class="acc-run">QR отсканирован. На аккаунте включён облачный пароль — введите его в окне сборщика на компьютере (на сайт пароль не передаётся).</div>';
    } else if (st.s === 'banned') {
      body = `<div class="acc-run">WhatsApp временно ограничил аккаунт (${esc(st.v.reason || '')}). Не запускайте сборщик повторно до окончания срока.</div>`;
    } else if (st.s === 'qr' || showQr) {
      body = `<div class="acc-qr" id="qr-${plat}">
          ${!admin ? '<div class="empty">QR видит только администратор</div>' : qr ? `<img src="${esc(qr.src)}" alt="QR-код входа в ${name}" style="${qr.fresh ? '' : 'opacity:.35'}">`
            : st.s === 'qr' ? '<div class="empty">QR появится через несколько секунд…</div>' : '<div class="empty">Сборщик не запущен — QR появится, когда его запустят</div>'}
          <ol class="acc-steps">${steps.map(x => `<li>${x}</li>`).join('')}</ol></div>
        ${st.s === 'off' ? `<div class="acc-run">Сначала запустите сборщик на компьютере мониторинга: <b>${esc(run)}</b> (двойной щелчок). Он работает постоянно и сам переподключается; если входа ещё не было — QR появится здесь.</div>` : ''}`;
    } else {
      body = `<div class="acc-run">Сборщик ${name} сейчас не запущен${st.seen ? ` (последний сигнал ${fmtDT(st.seen)})` : ''}. Запустите на компьютере мониторинга <b>${esc(run)}</b> — если сессия сохранена, вход произойдёт сам, иначе здесь появится QR.</div>`;
    }
    return `<div class="card acc-card">
      <div class="acc-top"><span class="acc-logo ${tg ? 'tg' : 'wa'}">${icon(tg ? 'monitoring' : 'whatsapp')}</span>
        <div><h2>${name}</h2><div class="acc-state ${cls}">${txt}</div></div></div>
      ${st.s === 'off' && S.launchButtons(plat) ? S.launchButtons(plat, true) : st.s === 'ok' ? '' : `<button class="btn primary huge" data-acc-login="${plat}">${icon('key')} Войти в ${name}</button>`}
      ${body}</div>`;
  }

  S.page('accounts', 'Вход в аккаунты', () => `
    <div class="page-head"><div><h1>Вход в аккаунты мониторинга</h1>
      <p class="desc">Аккаунты, через которые система читает Telegram и WhatsApp. Нажмите «Войти» и отсканируйте QR телефоном этого аккаунта. Сессия сохраняется на компьютере сборщика — повторный вход не нужен, пока сессию не завершат на телефоне.</p></div></div>
    <div class="acc-grid">${card('telegram')}${card('whatsapp')}</div>`);

  document.addEventListener('click', async e => {
    const l = e.target.closest('[data-launch]');
    if (l) {
      l.disabled = true;
      try {
        procs = await S.restWrite('POST', 'collectors', { target: l.dataset.launch });
        S.toast(l.dataset.launch === 'all' ? 'Открываются окна сборщиков Telegram и WhatsApp' : 'Открывается окно сборщика. Через минуту здесь появится «работает» или QR для входа');
      } catch (err) { S.toast(err.message, true); }
      procsAt = Date.now();
      S.render();
      return;
    }
    const b = e.target.closest('[data-acc-login]');
    if (b) {
      open[b.dataset.accLogin] = true;
      S.render();
      document.getElementById('qr-' + b.dataset.accLogin)?.scrollIntoView({ behavior: 'smooth', block: 'center' });
      return;
    }
    if (e.target.closest('[data-acc-logout]')) {
      if (!confirm('Выйти из WhatsApp? Сбор остановится до нового входа: здесь появится QR. Собранное и выбор групп сохранятся.')) return;
      S.control(() => S.write('POST', 'wa_commands', { command: 'logout', arg: null }), 'Команда отправлена: выход из WhatsApp. Через несколько секунд появится новый QR');
    }
  });

  // пока открыта страница входа (или нужен вход) — состояние и QR каждые 4 с
  let busy = false;
  setInterval(async () => {
    if (!document.hidden && /^#(accounts|overview)?$/.test(location.hash)) loadProcs();
    if (busy || document.hidden || !S.D.m || !/^#accounts/.test(location.hash)) return;
    busy = true;
    try {
      const tabs = ['worker_state', 'login_qr', 'wa_login'];
      const before = JSON.stringify(tabs.map(t => C()[t]));
      const got = await Promise.all(tabs.map(t => S.rest(t, 'order=key').catch(() => C()[t] || [])));
      tabs.forEach((t, i) => { if (S.D.serverCtrl) S.D.serverCtrl[t] = got[i]; C()[t] = got[i]; });
      if (JSON.stringify(tabs.map(t => C()[t])) !== before) S.render();
    } catch { /* нет сети */ } finally { busy = false; }
  }, 4000);
})();
