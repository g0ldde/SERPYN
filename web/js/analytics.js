/* Аналитика (стандартная) и журнал аудита (ТЗ п. 4.8). */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, pct, kpi, fmtDT, parseDate, icon } = S;
  const C = () => S.D.ctrl;

  const hbars = (rows, label = x => x) => {
    const max = Math.max(1, ...rows.map(r => r[1]));
    return rows.map(([k, v]) => `<div class="hbar"><span>${esc(label(k))}</span>${S.bar(v / max)}<span class="num">${num(v)}</span></div>`).join('') || '<div class="empty">Нет данных</div>';
  };

  function heatmap(msgs) {
    const days = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'], grid = days.map(() => Array(24).fill(0));
    for (const m of msgs) if (m.d) { const local = new Date(m.d); grid[(local.getDay() + 6) % 7][local.getHours()]++; }
    const max = Math.max(1, ...grid.flat());
    return `<div class="heat"><div></div>${Array.from({ length: 24 }, (_, h) => `<div class="hh">${h % 3 ? '' : h}</div>`).join('')}
      ${grid.map((row, d) => `<div class="hd">${days[d]}</div>${row.map((v, h) => `<div class="hc" style="opacity:${v ? 0.15 + 0.85 * v / max : 0.06}" title="${days[d]} ${h}:00 — ${v}"></div>`).join('')}`).join('')}</div>`;
  }

  function data(M) {
    const all = M.content, susp = all.filter(m => m.susp);
    const status = S.countBy(all, m => m.filter_status);
    const signs = new Map();
    for (const m of susp) for (const k of Object.keys(m.ai_signs || {})) signs.set(k, (signs.get(k) || 0) + 1);
    const tags = new Map();
    for (const m of susp) for (const t of m.tags || []) tags.set(t, (tags.get(t) || 0) + 1);
    return {
      all, susp, status,
      classes: [...S.countBy(susp, m => m.msg_class)].sort((a, b) => b[1] - a[1]),
      cats: [...S.countBy(susp.filter(m => m.category), m => m.category)].sort((a, b) => b[1] - a[1]),
      signs: [...signs].sort((a, b) => S.signOrder(a[0]) - S.signOrder(b[0])),
      tags: [...tags].sort((a, b) => b[1] - a[1]),
      idents: [...S.countBy([...M.identifiers.values()], i => i.kind)].sort((a, b) => b[1] - a[1]),
      levels: ['HIGH', 'MEDIUM', 'LOW'].map(l => [l, [...M.persons.values()].filter(p => p.level === l).length]),
      topPeople: [...M.persons.values()].filter(p => p.suspCount).sort((a, b) => b.suspCount - a.suspCount).slice(0, 10),
      bySource: [...M.channels.values()].map(c => [c.title, c.posts, c.suspCount, c.posts ? c.suspCount / c.posts : 0]).sort((a, b) => b[2] - a[2]),
    };
  }

  S.page('analytics', 'Аналитика', M => {
    const d = data(M);
    const avg = d.susp.length ? d.susp.reduce((s, m) => s + (m.class_confidence || 0), 0) / d.susp.length : 0;
    const funnel = [['Собрано сообщений', d.all.length], ['Прошли фильтр (к AI)', (d.status.get('queued') || 0) + (d.status.get('done') || 0)],
      ['Проверено AI', d.status.get('done') || 0], ['С признаками пирамиды', d.susp.length]];
    return `
      <div class="page-head"><div><div class="eyebrow">Анализ</div><h1>Аналитика</h1>
        <p class="desc">Сводные показатели по собранным данным: классы и признаки, категории и теги, активность по времени, участники, реквизиты.</p></div>
        <div class="toolbar"><button class="btn" data-an="excel">${icon('download')} Excel</button><button class="btn" data-an="pdf">${icon('download')} PDF</button></div></div>
      <div class="grid g-kpi">
        ${kpi('Сообщений', num(d.all.length), `источников: ${M.channels.size + C().social_sources.length}`, 'blue')}
        ${kpi('С признаками', num(d.susp.length), `${d.all.length ? pct(d.susp.length / d.all.length) : '—'} от собранного`, 'danger')}
        ${kpi('Средняя вероятность', d.susp.length ? pct(avg) : '—', 'по сообщениям с признаками (AI)', 'warning')}
        ${kpi('Участников', num(M.persons.size), d.levels.map(([l, n]) => `${S.LEVEL_RU[l].toLowerCase()}: ${n}`).join(' · '), 'cyan')}
      </div>
      <div class="grid g-half section">
        <div class="card"><div class="card-head"><h2>Путь сообщения</h2><span class="sub">фильтр — скрипт, AI — только отобранное</span></div><div class="card-body">${hbars(funnel)}</div></div>
        <div class="card"><div class="card-head"><h2>Признаки S1–S10</h2><span class="sub">в скольких сообщениях найден признак</span></div><div class="card-body">${hbars(d.signs, k => `${k} · ${S.SIGNS[k]?.[0] || ''}`)}</div></div>
        <div class="card"><div class="card-head"><h2>Классы сообщений</h2></div><div class="card-body">${hbars(d.classes, k => S.CLASSES[k] || k)}</div></div>
        <div class="card"><div class="card-head"><h2>Категории признаков</h2><span class="sub">справочник categories</span></div><div class="card-body">${hbars(d.cats, k => S.CATEGORIES[k] || k)}</div></div>
        <div class="card"><div class="card-head"><h2>Теги</h2><span class="sub">справочник tags</span></div><div class="card-body">${hbars(d.tags.slice(0, 12), k => S.TAGS[k] || k)}</div></div>
        <div class="card"><div class="card-head"><h2>Реквизиты по типам</h2></div><div class="card-body">${hbars(d.idents, k => S.KINDS[k] || k)}</div></div>
      </div>
      <div class="card section"><div class="card-head"><div><h2>Когда публикуют</h2><div class="sub">публикации с признаками по дням недели и часам (местное время)</div></div></div><div class="card-body">${heatmap(d.susp)}</div></div>
      <div class="grid g-half section">
        <div class="card"><div class="card-head"><h2>Источники</h2></div><div class="table-wrap"><table><thead><tr><th>Источник</th><th class="num">Сообщений</th><th class="num">С признаками</th><th class="num">Доля</th></tr></thead>
          <tbody>${d.bySource.map(([t, n, s, r]) => `<tr><td>${esc(t)}</td><td class="num">${num(n)}</td><td class="num">${num(s)}</td><td class="num">${pct(r)}</td></tr>`).join('')}</tbody></table></div></div>
        <div class="card"><div class="card-head"><h2>Самые активные распространители</h2></div><div class="table-wrap"><table><thead><tr><th>Участник</th><th class="num">С признаками</th><th>Риск</th></tr></thead>
          <tbody>${d.topPeople.map(p => `<tr class="click" data-href="#participant/${p.id}"><td>${esc(S.personName(M, p.id))}</td><td class="num">${num(p.suspCount)}</td><td>${S.riskBadge(p.level, p.points)}</td></tr>`).join('')}</tbody></table></div></div>
      </div>`;
  });

  function sheets(M) {
    const d = data(M);
    return [
      { name: 'Классы', header: ['Класс', 'Сообщений'], rows: d.classes.map(([k, v]) => [S.CLASSES[k] || k, v]) },
      { name: 'Признаки', header: ['Код', 'Признак', 'Сообщений'], rows: d.signs.map(([k, v]) => [k, S.SIGNS[k]?.[0] || '', v]) },
      { name: 'Категории', header: ['Категория', 'Сообщений'], rows: d.cats.map(([k, v]) => [S.CATEGORIES[k] || k, v]) },
      { name: 'Теги', header: ['Тег', 'Сообщений'], rows: d.tags.map(([k, v]) => [S.TAGS[k] || k, v]) },
      { name: 'Источники', header: ['Источник', 'Сообщений', 'С признаками', 'Доля'], rows: d.bySource.map(([t, n, s, r]) => [t, n, s, Math.round(r * 1000) / 1000]) },
      { name: 'Участники', header: ['Участник', 'Уровень', 'Баллы', 'С признаками', 'Сообщений', 'Чатов', 'Админ'], rows: [...M.persons.values()].sort((a, b) => b.points - a.points).map(p => [S.personName(M, p.id), S.LEVEL_RU[p.level], p.points, p.suspCount, p.posts, p.groups, p.adminGroups]) },
      { name: 'Реквизиты', header: ['Тип', 'Значение'], rows: [...M.identifiers.values()].map(i => [S.KINDS[i.kind] || i.kind, i.value_normalized]) },
    ];
  }
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-an]');
    if (!b) return;
    const title = `Аналитика СЕРПІН на ${S.fmtDate(new Date())}`;
    if (b.dataset.an === 'excel') S.exportExcel(title, sheets(S.D.m), { table: 'analytics' });
    else S.sheetsPdf(title, sheets(S.D.m), { table: 'analytics' });
  });

  /* ---------- журнал аудита ---------- */
  const st = { actor: '', table: '', action: '' };
  S.page('audit', 'Журнал аудита', () => {
    const all = C().audit_log;
    const list = all.filter(a => (!st.actor || a.actor === st.actor) && (!st.table || a.table_name === st.table) && (!st.action || a.action === st.action));
    const opts = (vals, cur, label, name) => `<select data-au="${name}"><option value="">${label}</option>${[...new Set(vals)].filter(Boolean).sort().map(v => `<option value="${esc(v)}" ${cur === v ? 'selected' : ''}>${esc(name === 'table' ? S.TABLE_RU[v] || v : name === 'action' ? S.ACTION[v] || v : v)}</option>`).join('')}</select>`;
    return `
      <div class="page-head"><div><div class="eyebrow">Аудит действий</div><h1>Журнал аудита</h1>
        <p class="desc">Кто, когда и что изменил: досье, проекты, связи, проверки реестров, очередь, оценки, доступы, выгрузки. Записи делает сама база — изменить или удалить их нельзя.
          Здесь — последние ${num(all.length)}.</p></div></div>
      <div class="card"><div class="card-head"><div class="toolbar">${opts(all.map(a => a.actor), st.actor, 'Все сотрудники', 'actor')}${opts(all.map(a => a.table_name), st.table, 'Все объекты', 'table')}${opts(all.map(a => a.action), st.action, 'Все действия', 'action')}</div>
        <span class="sub">${num(list.length)}</span></div>
        ${S.sortTable('au', [
          { key: 'at', label: 'Когда', html: a => fmtDT(parseDate(a.at)) },
          { key: 'actor', label: 'Кто', html: a => esc(a.actor || '') },
          { key: 'action', label: 'Действие', html: a => `<span class="chip ${a.action === 'delete' ? 'danger' : a.action === 'insert' ? 'success' : a.action.startsWith('export') ? 'info' : ''}">${esc(S.ACTION[a.action] || a.action)}</span>` },
          { key: 'table_name', label: 'Объект', html: a => `${esc(S.TABLE_RU[a.table_name] || a.table_name || '')}${a.row_id ? ` <span class="mono small">#${esc(a.row_id)}</span>` : ''}` },
          { key: 'what', label: 'Что изменилось', sort: () => 0, html: a => (a.note ? esc(a.note) : '') + S.changes(a) + (a.action === 'insert' && a.after ? `<div class="small muted">${esc(summary(a.after))}</div>` : '') + (a.action === 'delete' && a.before ? `<div class="small muted">было: ${esc(summary(a.before))}</div>` : '') },
        ], list, { sortKey: 'at' })}</div>`;
  });
  const summary = r => Object.entries(r).filter(([k, v]) => v != null && v !== '' && !/(_at|_by|^id)$/.test(k)).slice(0, 5).map(([k, v]) => `${k}: ${typeof v === 'object' ? JSON.stringify(v).slice(0, 60) : String(v).slice(0, 60)}`).join(' · ');
  document.addEventListener('change', e => {
    const k = e.target.dataset && e.target.dataset.au;
    if (!k) return;
    st[k] = e.target.value; S.state.page.au = 0; S.render();
  });
})();
