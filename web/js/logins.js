/* Вход в Telegram по QR через сайт: сборщик (tg/run.bat или tg.py watch) без сессии показывает QR здесь и в своём окне.
   QR видит только admin (таблица login_qr закрыта правилами БД). Пока нужен вход — страница обновляет QR каждые 4 с. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, parseDate } = S;
  const C = () => S.D.ctrl;

  function tgState() {
    const w = (C().worker_state || []).find(x => x.key === 'collector');
    let val = w && w.value;
    if (typeof val === 'string') { try { val = JSON.parse(val); } catch { val = {}; } }
    return { mode: (val && val.mode) || '', seen: w && parseDate(w.updated_at) };
  }
  const needLogin = () => /QR|пароль/i.test(tgState().mode) && Date.now() - (tgState().seen || 0) < 10 * 60e3;
  function qr(key) {
    const r = (C().login_qr || []).find(x => x.key === key);
    if (!r || !r.qr || !/^data:image\/svg\+xml[;,]/.test(r.qr)) return null;  // только картинка SVG от сборщика
    const exp = parseDate(r.expires_at);
    return { src: r.qr, fresh: !exp || exp > Date.now() - 5000 };
  }
  function card() {
    if (!needLogin()) return '';
    const st = tgState(), admin = S.D.role === 'admin', code = admin && qr('telegram');
    const pwd = /пароль/i.test(st.mode);
    return `<div class="card section login-card"><div class="card-head"><div><h2>Вход в Telegram</h2>
        <div class="sub">${pwd ? 'QR отсканирован. На аккаунте включён облачный пароль — введите его в окне сборщика (на сайт пароль не передаётся).' : 'Сборщик ждёт вход: отсканируйте QR телефоном аккаунта мониторинга'}</div></div></div>
      <div class="card-body login-body">
        ${pwd ? '' : admin ? (code ? `<img class="login-qr ${code.fresh ? '' : 'stale'}" src="${esc(code.src)}" alt="QR-код входа в Telegram" width="240" height="240">`
          : '<div class="empty login-qr">QR появится через несколько секунд…</div>') : '<div class="empty login-qr">QR видит только администратор</div>'}
        <ol class="small login-steps">
          <li>Откройте Telegram на телефоне аккаунта мониторинга.</li>
          <li>«Настройки» → «Устройства» → «Подключить устройство».</li>
          <li>Наведите камеру на QR. Код меняется примерно раз в 30 секунд — страница обновляет его сама.</li>
          <li>После входа сборщик сразу продолжит: очередь чатов, сбор, уведомления. Сессия сохраняется — повторный вход не нужен.</li></ol></div></div>`;
  }

  const base = S.pages.queue;
  S.pages.queue = (M, id, sub) => {
    const html = base(M, id, sub), end = S.headEnd(html);
    return end > 0 ? html.slice(0, end + 6) + card() + html.slice(end + 6) : card() + html;
  };
  S.tgLoginCard = card;

  // пока нужен вход — QR и состояние обновляются каждые 4 с на страницах «Очередь сбора» и «Сводка»
  let busy = false;
  setInterval(async () => {
    if (busy || document.hidden || !S.D.m || !/^#(queue|overview)?$|^$/.test(location.hash.replace(/\/.*/, '')) || !needLogin()) return;
    busy = true;
    try {
      const before = JSON.stringify([C().worker_state, C().login_qr]);
      const [ws, lq] = await Promise.all([S.rest('worker_state', 'order=key'), S.rest('login_qr', 'order=key').catch(() => [])]);
      for (const [t, v] of [['worker_state', ws], ['login_qr', lq]]) { if (S.D.serverCtrl) S.D.serverCtrl[t] = v; C()[t] = v; }
      const typing = document.activeElement && /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName);
      if (!typing && JSON.stringify([C().worker_state, C().login_qr]) !== before) S.render();
    } catch { /* нет сети — через 4 с ещё раз */ } finally { busy = false; }
  }, 4000);
})();
