/* Мониторинг соцсетей: Telegram (сборщик), WhatsApp и Facebook (пока вручную — сборщиков для них нет).
   У каждой площадки — своя папка со своими страницами, группами и публикациями; связи между площадками — через проекты и граф. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, kpi, fmtDT, fmtDate, parseDate, riskBadge, icon } = S;
  const C = () => S.D.ctrl;
  const KINDS = {
    whatsapp: { group: 'Группа', channel: 'Канал', number: 'Номер / бизнес-аккаунт', community: 'Сообщество' },
    facebook: { page: 'Страница', group: 'Группа', profile: 'Профиль', ad: 'Рекламное объявление' },
  };
  const INFO = {
    whatsapp: ['WhatsApp', 'Группы, каналы и номера WhatsApp, которых нет в аккаунте мониторинга: вносятся вручную — со ссылкой, описанием, скриншотами в досье или выгрузкой чата.', 'https://chat.whatsapp.com/…'],
    facebook: ['Facebook', 'Страницы, группы и рекламные объявления Facebook. Сборщик пока не подключён — страницы и публикации вносятся вручную. Рекламу удобно искать в Библиотеке рекламы Meta.', 'https://www.facebook.com/…'],
  };

  /* ---------- Telegram: вкладки над публикациями и каналами ---------- */
  function tgTabs(active) {
    const M = S.D.m;
    return `<div class="tabs"><a href="#monitoring" class="${active === 'posts' ? 'on' : ''}">Публикации с признаками <span class="count">${num(M.content.filter(m => m.susp).length)}</span></a>
      <a href="#sources" class="${active === 'channels' ? 'on' : ''}">Каналы и группы <span class="count">${num([...M.channels.values()].filter(S.isTg).length)}</span></a>
      <a href="#queue">Очередь сбора</a></div>`;
  }
  S.tgTabs = tgTabs;  // вкладки раздела «Мониторинг» теперь общие (меню), здесь не дублируются
  S.TITLES.monitoring = 'Публикации с признаками';

  /* ---------- WhatsApp и Facebook ---------- */
  function manualData(platform) {
    const list = C().social_sources.filter(s => s.platform === platform);
    const ids = new Set(list.map(s => Number(s.id)));
    return { list, posts: C().social_posts.filter(p => ids.has(Number(p.source_id))) };
  }
  function manualTable(platform) {
    const { list, posts } = manualData(platform), placeholder = INFO[platform][2];
    return list.length ? S.sortTable('soc-' + platform, [
          { key: 'name', label: 'Название', html: s => `<a href="#social/${s.id}">${esc(s.name)}</a>${s._test ? ' <span class="chip warning">тест</span>' : s._wait ? ' <span class="chip warning">ждёт отправки</span>' : ''}<div class="small muted">${esc(KINDS[platform][s.kind] || s.kind || '')}${s.url ? ' · ' + esc(s.url) : ''}</div>` },
          { key: 'risk_level', label: 'Риск', sort: s => ({ HIGH: 3, MEDIUM: 2, LOW: 1 }[s.risk_level] || 0), html: s => (s.risk_level ? riskBadge(s.risk_level) : '—') },
          { key: 'members', label: 'Участников', num: true, html: s => num(s.members) },
          { key: 'posts', label: 'Публикаций', num: true, sort: s => posts.filter(p => Number(p.source_id) === Number(s.id)).length, html: s => num(posts.filter(p => Number(p.source_id) === Number(s.id)).length) },
          { key: 'city', label: 'Город', html: s => esc(s.city ? S.cityName(s.city) : '—') },
          { key: 'projects', label: 'Проекты', sort: () => 0, html: s => S.projectsOf('social', s.id).map(p => `<a class="chip info" href="#project/${p.id}">${esc(p.name)}</a>`).join(' ') || '—' },
          { key: 'created_at', label: 'Добавлено', html: s => `${fmtDate(parseDate(s.created_at))}<div class="small muted">${esc(s.created_by || '')}</div>` },
        ], list, { sortKey: 'risk_level', href: s => '#social/' + s.id })
        : `<div class="empty">Пока пусто. Нажмите «Добавить» и внесите ссылку (${esc(placeholder)}), описание и число участников. Скриншоты добавляются в досье.</div>`;
  }
  function platformPage(platform) {
    return M => {
      const [title, about] = INFO[platform];
      const { list, posts } = manualData(platform);
      const members = list.reduce((s, x) => s + (x.members || 0), 0);
      return `
        <div class="page-head"><div><div class="eyebrow">Мониторинг соцсетей</div><h1>${title}</h1><p class="desc">${esc(about)}</p></div>
          <div class="toolbar"><button class="btn primary" data-soc="new" data-platform="${platform}">${icon('plus')} Добавить ${platform === 'whatsapp' ? 'группу или номер' : 'страницу или группу'}</button></div></div>
        <div class="grid g-kpi">
          ${kpi('Источников', num(list.length), Object.entries(KINDS[platform]).map(([k, v]) => `${v.toLowerCase()}: ${list.filter(s => s.kind === k).length}`).join(' · '), 'blue')}
          ${kpi('Участников / подписчиков', num(members), 'по данным, внесённым вручную', 'cyan')}
          ${kpi('Публикаций внесено', num(posts.length), 'тексты и ссылки на сообщения', 'warning')}
          ${kpi('С высоким риском', num(list.filter(s => s.risk_level === 'HIGH').length), 'по оценке сотрудника', 'danger')}
        </div>
        <div class="card section">${manualTable(platform)}</div>`;
    };
  }
  // раздел WhatsApp (аккаунт мониторинга, выбор до 3 групп) — js/whatsapp.js; ручной список — общий
  S.socialManual = { data: manualData, table: manualTable };
  S.page('facebook', 'Мониторинг · Facebook', platformPage('facebook'));

  /* ---------- досье страницы соцсети ---------- */
  S.page('social', 'Досье страницы', (M, id) => {
    const s = C().social_sources.find(x => Number(x.id) === id);
    if (!s) return S.notFound('Страница не найдена');
    const posts = C().social_posts.filter(p => Number(p.source_id) === id).sort((a, b) => String(b.posted_at || b.created_at).localeCompare(String(a.posted_at || a.created_at)));
    const projs = S.projectsOf('social', id);
    return `
      <div class="page-head"><div><div class="eyebrow">${esc(S.PLATFORM[s.platform] || s.platform)} · ${esc((KINDS[s.platform] || {})[s.kind] || s.kind || '')}</div><h1>${esc(s.name)}</h1>
        <p class="desc">${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.url)}</a> · ` : ''}участников: ${num(s.members)} · ${esc(s.city ? S.cityName(s.city) : 'город не указан')}</p></div>
        ${S.dossierBar('social', id)}</div>
      <div class="chips" style="margin-bottom:12px">${s.risk_level ? riskBadge(s.risk_level) + '<span class="chip warning">оценка сотрудника</span>' : '<span class="chip">риск не оценён</span>'}${S.regSummary('social', id)}
        ${projs.map(p => `<a class="chip info" href="#project/${p.id}">${icon('dossiers')} ${esc(p.name)}</a>`).join('')}</div>
      <div class="grid g-2">
        <div class="card"><div class="card-head"><h2>Описание</h2><button class="btn sm ghost" data-dz="edit" data-type="social" data-id="${id}">${icon('edit')} Редактировать</button></div>
          <div class="card-body">${s.description ? `<p style="white-space:pre-wrap;margin-top:0">${esc(s.description)}</p>` : '<p class="muted" style="margin-top:0">Описания нет.</p>'}
          <dl class="kv"><dt>Добавил</dt><dd>${esc(s.created_by || '')} · ${fmtDT(parseDate(s.created_at))}</dd>${s.updated_by && s.updated_by !== s.created_by ? `<dt>Изменил</dt><dd>${esc(s.updated_by)} · ${fmtDT(parseDate(s.updated_at))}</dd>` : ''}</dl></div></div>
        <form class="card" data-soc-post="${id}"><div class="card-head"><h2>Добавить публикацию</h2></div><div class="card-body form-grid">
          <label class="field">Автор<input type="text" name="author" placeholder="имя или номер"></label>
          <label class="field">Дата и время<input type="datetime-local" name="posted_at"></label>
          <label class="field full">Текст сообщения<textarea name="text" rows="3" required></textarea></label>
          <label class="field full">Ссылка на сообщение (если есть)<input type="text" name="url"></label>
          <div class="toolbar full"><button class="btn primary" type="submit">${icon('plus')} Добавить</button>
            <label class="btn">${icon('upload')} Импорт выгрузки чата<input type="file" hidden accept=".txt,.zip" data-soc-import="${id}"></label></div>
          <p class="small muted full" style="margin:0">WhatsApp: в чате «⋮ → Ещё → Экспорт чата → Без медиафайлов», файл .txt или .zip. Повторы не добавляются.</p></div></form>
      </div>
      <div class="section"><div class="page-head"><h2>Публикации (${num(posts.length)})</h2></div>
        <div class="posts">${posts.map(p => `<article class="card post"><div class="post-head"><b>${esc(p.author || 'автор не указан')}</b> · ${fmtDT(parseDate(p.posted_at || p.created_at))}
          <span style="margin-left:auto" class="small muted">внёс ${esc(p.created_by || '')}${p._test ? ' · тест' : p._wait ? ' · ждёт отправки' : ''}</span></div>
          <div class="post-text short">${esc(p.text || '')}</div>
          <div class="post-foot"><span class="chip">внесено вручную</span><span style="margin-left:auto"></span>${p.url ? `<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${icon('external')} Открыть</a>` : ''}
          ${S.D.role === 'admin' ? `<button class="btn sm ghost" data-soc="del-post" data-id="${p.id}">${icon('trash')}</button>` : ''}</div></article>`).join('') || '<div class="card empty">Публикаций пока нет.</div>'}</div></div>
      ${S.registrySection('social', id, s.name)}${S.mediaSection('social', id)}${S.historySection('social', id)}`;
  }, { section: 'dossiers' });

  function form(s, platform) {
    return S.inp('name', 'Название', s.name, 'required') + `<label class="field">Тип<select name="kind">${Object.entries(KINDS[platform] || {}).map(([k, v]) => `<option value="${k}" ${s.kind === k ? 'selected' : ''}>${v}</option>`).join('')}</select></label>`
      + S.inp('url', 'Ссылка', s.url, `placeholder="${esc((INFO[platform] || [])[2] || '')}"`) + S.inp('members', 'Участников / подписчиков', s.members, 'inputmode="numeric"')
      + S.citySel(s.city) + S.riskSel(s.risk_level) + S.area('description', 'Описание: о чём, кто администрирует, что предлагают', s.description, 4);
  }
  S.openSocialEdit = id => {
    const s = C().social_sources.find(x => Number(x.id) === id);
    S.modal(`Редактировать: ${s.name}`, form(s, s.platform), 'soc-edit', { id, platform: s.platform });
  };

  /** Для выгрузки досье страницы. */
  S.socialDoc = id => {
    const s = C().social_sources.find(x => Number(x.id) === id);
    const posts = C().social_posts.filter(p => Number(p.source_id) === id);
    const title = `Досье: ${S.PLATFORM[s.platform]} «${s.name}»`;
    const body = `<h1>${esc(title)}</h1><p class="meta">${esc(s.url || '')} · добавил ${esc(s.created_by || '')} ${fmtDT(parseDate(s.created_at))}</p>
      <h2>Сведения</h2><table><tr><th>Тип</th><td>${esc((KINDS[s.platform] || {})[s.kind] || s.kind || '')}</td></tr><tr><th>Участников</th><td>${num(s.members)}</td></tr>
      <tr><th>Город</th><td>${esc(s.city ? S.cityName(s.city) : '—')}</td></tr><tr><th>Уровень риска</th><td>${esc(s.risk_level ? S.LEVEL_RU[s.risk_level] + ' (оценка сотрудника)' : 'не оценён')}</td></tr></table>
      <h2>Описание</h2><p>${esc(s.description || '—')}</p>
      <h2>Публикации</h2>${posts.map(p => `<h3>${esc(p.author || '')} · ${fmtDT(parseDate(p.posted_at || p.created_at))}</h3><div class="quote">${esc(p.text || '')}</div>${p.url ? `<div class="meta">${esc(p.url)}</div>` : ''}`).join('') || '<p class="muted">Нет.</p>'}`;
    const sheets = [{ name: 'Сведения', header: ['Поле', 'Значение'], rows: [['Площадка', S.PLATFORM[s.platform]], ['Название', s.name], ['Ссылка', s.url || ''], ['Участников', s.members || 0], ['Город', s.city ? S.cityName(s.city) : ''], ['Риск', s.risk_level ? S.LEVEL_RU[s.risk_level] : '']] },
      { name: 'Публикации', header: ['Дата', 'Автор', 'Текст', 'Ссылка', 'Внёс'], rows: posts.map(p => [p.posted_at || p.created_at, p.author || '', p.text || '', p.url || '', p.created_by || '']) }];
    return { title, body, sheets };
  };

  /* ---------- импорт выгрузки чата WhatsApp (.txt или .zip из «Экспорт чата») ---------- */
  const LINE = /^\u200e?\[?(\d{1,2})[./-](\d{1,2})[./-](\d{2,4}),?\s+(\d{1,2}):(\d{2})(?::(\d{2}))?\s*([AaPp]\.?[Mm]\.?)?\]?\s*(?:[-–—]\s*)?(.*)$/;
  function parseChat(text) {
    const out = [];
    let cur = null;
    for (const raw of text.replace(/\r/g, '').split('\n')) {
      const line = raw.replace(/[\u200e\u200f\u202a-\u202e]/g, '');
      const m = line.match(LINE);
      if (!m) { if (cur && line.trim()) cur.text += '\n' + line; continue; }
      let [, a, b, y, hh, mm, ss, ap, rest] = m;
      const slash = /\d\/\d/.test(line.slice(0, 8));
      let day = Number(a), mon = Number(b);
      if (slash && day <= 12 && mon <= 31 && mon > 12) [day, mon] = [mon, day];       // 11/19/26 — американский порядок
      else if (slash && Number(a) <= 12 && Number(b) <= 12) [day, mon] = [Number(b), Number(a)];
      let h = Number(hh);
      if (ap) { const pm = /p/i.test(ap); if (pm && h < 12) h += 12; if (!pm && h === 12) h = 0; }
      const year = y.length === 2 ? 2000 + Number(y) : Number(y);
      const at = new Date(year, mon - 1, day, h, Number(mm), Number(ss || 0));
      const i = rest.indexOf(': ');
      if (i < 1 || i > 80) { cur = null; continue; }  // служебное: «X добавил Y», «сообщения защищены шифрованием»
      cur = { author: rest.slice(0, i).trim(), posted_at: isNaN(at) ? null : at.toISOString(), text: rest.slice(i + 2) };
      out.push(cur);
    }
    return out.map(x => ({ ...x, text: x.text.replace(/<(Без медиафайлов|Media omitted|Медиафайл отсутствует)>/gi, '[медиафайл не выгружен]').trim() })).filter(x => x.text);
  }
  async function chatText(file) {
    if (!/\.zip$/i.test(file.name)) return file.text();
    if (!S.unzipText) throw new Error('архив не поддерживается — распакуйте и загрузите .txt');
    return S.unzipText(file, n => /\.txt$/i.test(n));
  }
  document.addEventListener('change', async e => {
    const f = e.target.closest('[data-soc-import]');
    if (!f || !f.files.length) return;
    const sid = Number(f.dataset.socImport);
    try {
      const posts = parseChat(await chatText(f.files[0]));
      if (!posts.length) throw new Error('не найдено сообщений в формате выгрузки WhatsApp');
      const have = new Set(C().social_posts.filter(p => Number(p.source_id) === sid).map(p => `${p.author}|${p.posted_at && new Date(p.posted_at).toISOString()}|${(p.text || '').slice(0, 80)}`));
      const fresh = posts.filter(p => !have.has(`${p.author}|${p.posted_at}|${p.text.slice(0, 80)}`)).map(p => ({ source_id: sid, ...p, url: null }));
      if (!fresh.length) { S.toast('Все сообщения из файла уже есть'); return; }
      if (!confirm(`Добавить ${fresh.length} сообщений (из ${posts.length} в файле, период ${S.fmtDate(parseDate(fresh[0].posted_at))} — ${S.fmtDate(parseDate(fresh[fresh.length - 1].posted_at))})?`)) return;
      const authors = new Set(fresh.map(p => p.author));
      await S.control(async () => {
        if (S.testMode()) { for (const p of fresh.slice(0, 300)) await S.write('POST', 'social_posts', p); }
        else {
          for (let i = 0; i < fresh.length; i += 500) await S.restWrite('POST', 'social_posts', fresh.slice(i, i + 500));
          await S.logAction('import_chat', `Импорт выгрузки «${f.files[0].name}»: ${fresh.length} сообщений, авторов ${authors.size}`, sid, 'social_sources');
        }
      }, `Импортировано сообщений: ${S.testMode() ? Math.min(300, fresh.length) + ' (тест — не больше 300)' : fresh.length}`);
    } catch (err) { S.toast('Не удалось импортировать: ' + err.message, true); }
    f.value = '';
  });

  document.addEventListener('click', e => {
    const b = e.target.closest('[data-soc]');
    if (!b) return;
    if (b.dataset.soc === 'new') { const pl = b.dataset.platform; S.modal(`Новый источник: ${S.PLATFORM[pl]}`, form({}, pl), 'soc-new', { platform: pl }); }
    if (b.dataset.soc === 'del-post' && confirm('Удалить публикацию?')) S.control(() => S.write('DELETE', 'social_posts', undefined, 'id=eq.' + b.dataset.id), 'Публикация удалена');
  });

  document.addEventListener('submit', async e => {
    const f = e.target;
    const kind = f.dataset && f.dataset.dzForm;
    if (kind === 'soc-new' || kind === 'soc-edit') {
      e.preventDefault(); e.stopImmediatePropagation();
      const d = Object.fromEntries(new FormData(f));
      const body = { platform: f.dataset.platform, name: d.name.trim(), kind: d.kind || null, url: d.url.trim() || null, members: d.members ? Number(String(d.members).replace(/\D/g, '')) || null : null,
        city: d.city || null, risk_level: d.risk_level || null, description: d.description.trim() || null };
      let created;
      const ok = await S.control(async () => { created = kind === 'soc-new' ? (await S.write('POST', 'social_sources', body))[0] : await S.write('PATCH', 'social_sources', body, 'id=eq.' + f.dataset.id); },
        kind === 'soc-new' ? 'Источник добавлен' : 'Сохранено');
      if (!ok) return;
      f.closest('.modal-back')?.remove();
      if (kind === 'soc-new' && created) location.hash = '#social/' + created.id;
    }
    if (f.dataset && f.dataset.socPost) {
      e.preventDefault();
      const d = Object.fromEntries(new FormData(f));
      await S.control(() => S.write('POST', 'social_posts', { source_id: Number(f.dataset.socPost), author: d.author.trim() || null,
        posted_at: d.posted_at ? new Date(d.posted_at).toISOString() : null, text: d.text.trim(), url: d.url.trim() || null }), 'Публикация добавлена');
    }
  }, true);  // раньше общего обработчика досье
})();
