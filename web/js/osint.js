/* Сведения из интернета в досье проекта: сайт компании, отзывы, соцсети, новости (собирает tg/serpin_tg/osint.py).
   Чужой текст — мнение автора страницы, а не вывод системы: у каждой находки ссылка и решение сотрудника.
   Пока работает на локальном сайте: таблиц osint_runs и osint_findings на сервере ещё нет. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, fmtDT, fmtDate, parseDate, icon } = S;
  const C = () => S.D.ctrl;
  const ON = !!(window.SERPIN_CONFIG || {}).local;
  const KIND = { review: 'Отзывы', social: 'Соцсети', site: 'Сайт', news: 'Новости', official: 'Госорганы', other: 'Другое' };
  const MATCH = { exact: ['та же компания', 'success', 'Совпал сайт, БИН или телефон либо источник выбрал сотрудник'], likely: ['вероятно, та же компания', 'info', 'Совпало название, рядом слова о деньгах или бизнесе'],
    name: ['возможно, другая компания', 'warning', 'Совпало только название'] };
  const VIA = { page: 'прочитано на странице', search: 'отрывок из поиска', staff: 'вставлено сотрудником', registry: 'реестр доменов' };
  const st = { pid: null, kind: 'all', all: false };

  const runsOf = pid => (C().osint_runs || []).filter(r => Number(r.project_id) === pid);
  const isBusy = r => r && (r.status === 'new' || r.status === 'running');
  const rank = f => (f.worries?.length ? 0 : 4) + { exact: 0, likely: 1, name: 2 }[f.match];
  const findingsOf = pid => (C().osint_findings || []).filter(f => Number(f.project_id) === pid).sort((a, b) => rank(a) - rank(b) || String(b.date || '').localeCompare(String(a.date || '')) || b.id - a.id);
  const safe = u => (/^https?:\/\//i.test(u || '') ? u : '');
  const day = d => (d ? fmtDate(parseDate(d)) : '');

  function card(f) {
    const [m, cls, why] = MATCH[f.match] || MATCH.name, url = safe(f.url);
    const btn = (v, label, ic) => `<button class="btn sm ${f.verdict === v ? 'primary' : 'ghost'}" data-osint="verdict" data-id="${f.id}" data-v="${v}" aria-pressed="${f.verdict === v}">${ic ? icon(ic) : ''} ${label}</button>`;
    return `<li class="osint-item ${f.verdict === 'reject' ? 'off' : ''}">
      <div class="post-head"><span class="src">${esc(f.source)}</span><span class="chip">${esc(KIND[f.kind] || f.kind)}</span>
        <span class="chip ${cls}" title="${esc(why)}">${m}</span>${(f.worries || []).map(w => `<span class="chip danger" title="Слово из текста автора, а не вывод системы">упоминается: ${esc(w)}</span>`).join('')}
        ${f.date ? `<span>${day(f.date)}</span>` : ''}</div>
      <div class="osint-title">${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(f.title)} ${icon('external')}</a>` : esc(f.title)}</div>
      ${(f.excerpts || []).map(x => `<blockquote>${esc(x)}</blockquote>`).join('')}
      <div class="post-foot"><span class="small muted">${esc(VIA[f.via] || '')}${f.note ? ' · ' + esc(f.note) : ''} · найдено ${fmtDT(parseDate(f.created_at))}${f.verdict_by ? ` · решение: ${esc(f.verdict_by)}` : ''}</span>
        <span class="toolbar">${btn('confirm', 'Подтвердить', 'check')}${btn('reject', 'Не относится')}</span></div></li>`;
  }

  function block(type, id) {
    if (!ON || type !== 'project') return '';
    const p = C().projects.find(x => Number(x.id) === id);
    if (!p) return '';
    if (st.pid !== id) Object.assign(st, { pid: id, kind: 'all', all: false });
    const list = findingsOf(id), kept = list.filter(f => f.verdict !== 'reject'), last = runsOf(id)[0], busy = isBusy(last);
    const shown = list.filter(f => (st.kind === 'rejected' ? f.verdict === 'reject' : f.verdict !== 'reject' && (st.kind === 'all' || (st.kind === 'worry' ? f.worries?.length : f.kind === st.kind))));
    const tabs = [['all', 'Все', kept.length], ['worry', 'С жалобами', kept.filter(f => f.worries?.length).length],
      ...Object.entries(KIND).map(([k, t]) => [k, t, kept.filter(f => f.kind === k).length]), ['rejected', 'Не относится', list.length - kept.length]].filter(([k, , n]) => n || k === 'all' || k === st.kind);
    const gis = 'https://2gis.kz/search/' + encodeURIComponent(p.name || p.legal_name || '');
    const status = busy ? `<p class="small" aria-live="polite" style="margin:0 0 12px"><b>Идёт сбор:</b> ${esc(last.step || 'ждёт очереди')}. Страницу можно закрыть — сбор продолжится</p>`
      : last ? `<p class="small muted" style="margin:0 0 12px"><b>Последний сбор</b> ${fmtDT(parseDate(last.updated_at))}${last.created_by === 'сборщик' ? ', автоматически' : ''}:
          <span class="chip ${last.status === 'failed' ? 'danger' : last.search === 'ok' ? 'success' : 'warning'}">${last.status === 'failed' ? 'не выполнен' : last.search === 'ok' ? 'выполнен' : 'выполнен частично'}</span> ${esc(last.result || '')}</p>` : '';
    return `<div class="card section" id="osint"><div class="card-head"><div><h2>Сведения из интернета</h2>
        <div class="sub">Сайт компании, отзывы, соцсети, новости. Это слова авторов страниц, а не вывод системы: проверьте и отметьте каждую находку</div></div>
        <div class="toolbar"><button class="btn sm" data-osint="paste" data-pid="${id}">${icon('plus')} Вставить отзывы</button>
          <button class="btn sm primary" data-osint="run" data-pid="${id}" ${busy || S.testMode() ? 'disabled' : ''}>${icon('refresh')} ${last ? 'Собрать заново' : 'Собрать из интернета'}</button></div></div>
      <div class="card-body">${status}
        <p class="small" style="margin:0 0 12px">2ГИС не пускает программы: откройте <a href="${esc(gis)}" target="_blank" rel="noopener noreferrer">поиск компании в 2ГИС ${icon('external')}</a>, выделите отзывы, скопируйте и нажмите «Вставить отзывы».</p>
        ${list.length ? `<div class="tabs" role="group" aria-label="Вид находок">${tabs.map(([k, t, n]) => `<a href="#project/${id}" data-osint="tab" data-k="${k}" class="${st.kind === k ? 'on' : ''}">${t} <span class="count">${num(n)}</span></a>`).join('')}</div>
          <ul class="osint-list">${(st.all ? shown : shown.slice(0, 10)).map(card).join('') || '<li class="muted">Здесь пусто</li>'}</ul>
          ${!st.all && shown.length > 10 ? `<button class="btn sm" data-osint="more" style="margin-top:12px">Показать ещё ${num(shown.length - 10)}</button>` : ''}`
        : busy ? '' : '<p class="muted" style="margin:0">Находок пока нет.</p>'}</div></div>`;
  }
  S.dossierBlocks.push(block);

  // в выгрузку досье — всё, кроме «не относится»; непроверенное помечено
  S.docBlocks.push((type, id) => {
    const list = ON && type === 'project' ? findingsOf(id).filter(f => f.verdict !== 'reject') : [];
    if (!list.length) return '';
    return `<h2>Сведения из интернета</h2><p>Слова авторов страниц, а не вывод системы.</p><table><tr><th>Источник</th><th>Что написано</th><th>Совпадение</th><th>Проверка</th></tr>${list.slice(0, 60).map(f =>
      `<tr><td>${esc(f.source)}${f.date ? ', ' + day(f.date) : ''}<br>${esc(safe(f.url))}</td><td><b>${esc(f.title)}</b><br>${(f.excerpts || []).map(esc).join('<br>')}</td><td>${esc((MATCH[f.match] || MATCH.name)[0])}</td>
        <td>${f.verdict === 'confirm' ? 'Подтверждено сотрудником' : 'Не проверено'}</td></tr>`).join('')}</table>${list.length > 60 ? `<p>Показаны 60 из ${num(list.length)}.</p>` : ''}`;
  });

  document.addEventListener('click', e => {
    const b = e.target.closest('[data-osint]');
    if (!b || b.disabled) return;
    const act = b.dataset.osint;
    if (act === 'run') {
      b.disabled = true;
      S.control(() => S.write('POST', 'osint_runs', { project_id: Number(b.dataset.pid) }), 'Сбор запущен');
    } else if (act === 'paste') {
      S.modal('Вставить отзывы', `<p class="small full" style="margin:0">Откройте страницу с отзывами в своём браузере, раскройте длинные отзывы, выделите всё (Ctrl+A), скопируйте (Ctrl+C) и вставьте сюда. Программа сама разделит текст на отзывы с автором и датой.</p>`
        + S.inp('url', 'Ссылка на страницу', '', 'placeholder="https://2gis.kz/…"') + S.area('text', 'Скопированный текст', '', 12), 'osint-paste', { pid: b.dataset.pid });
    } else if (act === 'verdict') {
      const f = C().osint_findings.find(x => String(x.id) === b.dataset.id), v = f && f.verdict === b.dataset.v ? null : b.dataset.v;  // повторный щелчок снимает решение
      S.control(() => S.write('PATCH', 'osint_findings', { verdict: v }, 'id=eq.' + b.dataset.id), v === 'confirm' ? 'Подтверждено' : v ? 'Отмечено: не относится' : 'Решение снято');
    } else if (act === 'tab') { e.preventDefault(); st.kind = b.dataset.k; st.all = false; S.render(); }
    else if (act === 'more') { st.all = true; S.render(); }
  });
  document.addEventListener('submit', async e => {
    const f = e.target.closest('[data-dz-form="osint-paste"]');
    if (!f) return;
    e.preventDefault(); e.stopImmediatePropagation();
    if (S.testMode()) { S.toast('Выключите тестовый режим: отзывы сохраняются в базу', true); return; }
    const d = Object.fromEntries(new FormData(f));
    let n = 0;
    const ok = await S.control(async () => { n = (await S.write('POST', 'osint_findings', { project_id: Number(f.dataset.pid), url: d.url.trim(), text: d.text }) || []).length; }, 'Отзывы обработаны');
    if (ok) { f.closest('.modal-back')?.remove(); S.toast(n ? `Добавлено новых отзывов: ${n}` : 'Новых отзывов нет: все уже были в досье'); }
  }, true);

  // ход сбора — каждые 3 с; находки подгружаются по окончании
  let polling = false;
  setInterval(async () => {
    const run = ON && S.D.m && (C().osint_runs || []).find(isBusy);
    if (polling || !run || document.hidden || S.testMode()) return;
    polling = true;
    try {
      const r = (await S.rest('osint_runs', 'id=eq.' + run.id))[0];
      if (!r || r.updated_at !== run.updated_at) {
        if (!isBusy(r)) { await S.D.load(); if (r) S.toast(r.result || 'Сбор завершён', r.status === 'failed'); } else Object.assign(run, r);
        if (!/INPUT|SELECT|TEXTAREA/.test(document.activeElement?.tagName || '')) S.render();
      }
    } catch { /* нет связи — попробуем через 3 с */ } finally { polling = false; }
  }, 3000);
})();
