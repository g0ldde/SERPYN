/* Досье (ТЗ п. 2.6, 2.7, 4.5): проекты и досье каналов, участников, страниц соцсетей.
   Ручное создание и правка любого поля, фото/видео/файлы, проверка по реестрам (п. 2.4), история изменений (п. 4.8),
   выгрузка: досье — Word и PDF, цифры — Excel и PDF. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, pct, kpi, fmtDT, fmtDate, parseDate, level, riskBadge, icon, toast } = S;
  const C = () => S.D.ctrl;
  const BUCKET = 'serpin-media';

  const REGISTRIES = {
    AFM: ['АФМ', 'Реестр юрлиц и проектов с признаками финансовой пирамиды', 'https://www.gov.kz/memleket/entities/afm/documents/details/997176?lang=ru'],
    ARRFR: ['АРРФР', 'Реестр выданных и переоформленных лицензий на микрофинансовую деятельность (АРРФР)', 'https://www.gov.kz/memleket/entities/ardfm/documents/details/282950?lang=ru'],
    AIFC: ['МФЦА (AFSA)', 'Публичный реестр Международного финансового центра «Астана»', 'https://publicreg.myafsa.com'],
    STAT_GOV: ['stat.gov.kz', 'Сведения о зарегистрированных юрлицах (по БИН)', 'https://stat.gov.kz'],
    CBR_RF: ['ЦБ РФ', 'Список компаний с признаками нелегальной деятельности', 'https://www.cbr.ru/inside/warning-list/'],
    OTHER: ['Другой источник', 'Иной официальный реестр или перечень', ''],
  };
  // официальные источники (ссылки предоставлены заказчиком): где проверить организацию вручную
  const OFFICIAL = [
    ['АРРФР — реестр лицензий МФО', 'Организации, осуществляющие микрофинансовую деятельность: выданные и переоформленные лицензии', 'https://www.gov.kz/memleket/entities/ardfm/documents/details/282950?lang=ru'],
    ['МФЦА — публичный реестр AFSA', 'Независимый регулятор финансовых услуг МФЦА: лицензированные компании и лица', 'https://publicreg.myafsa.com/'],
    ['АФМ РК', 'Агентство РК по финансовому мониторингу на Единой платформе интернет-ресурсов госорганов', 'https://www.gov.kz/memleket/entities/afm?lang=ru'],
  ];
  const officialLinks = (cls = '') => `<div class="official ${cls}">${OFFICIAL.map(([t, d, u]) => `<a class="official-link" href="${u}" target="_blank" rel="noopener noreferrer">
      <b>${icon('external')} ${esc(t)}</b><span>${esc(d)}</span></a>`).join('')}</div>`;
  const REG_STATUS = {
    not_found: ['Не обнаружено', 'danger'], warning: ['В списке предупреждений', 'danger'], activity_mismatch: ['Вид деятельности не совпадает', 'warning'],
    found_licensed: ['Лицензия найдена', 'success'], unknown: ['Не удалось проверить', ''],
  };
  const PROJECT_STATUS = { active: 'Под наблюдением', not_pyramid: 'Не пирамида', archived: 'Архив' };
  const TYPE_NAME = { channel: 'Канал или группа', person: 'Участник', project: 'Проект', social: 'Страница соцсети', identifier: 'Реквизит' };
  const PLATFORM = { telegram: 'Telegram', whatsapp: 'WhatsApp', facebook: 'Facebook', instagram: 'Instagram', tiktok: 'TikTok', youtube: 'YouTube', website: 'Сайт', other: 'Другое' };

  /* ---------- общие данные досье ---------- */
  const links = pid => C().project_links.filter(l => Number(l.project_id) === Number(pid));
  const projectsOf = (type, id) => C().project_links.filter(l => l.target_type === type && Number(l.target_id) === Number(id))
    .map(l => C().projects.find(p => Number(p.id) === Number(l.project_id))).filter(Boolean);
  const checksOf = (type, id) => C().registry_checks.filter(r => r.target_type === type && Number(r.target_id) === Number(id));
  const mediaOf = (type, id) => {
    const own = C().media.filter(m => m.target_type === type && Number(m.target_id) === Number(id));
    if (type !== 'channel' && type !== 'person') return own;
    const M = S.D.m, key = type === 'channel' ? 'channel_id' : 'sender_person_id';
    return own.concat(C().media.filter(m => m.target_type === 'message' && Number(M.messages.get(Number(m.target_id))?.[key]) === Number(id)));
  };
  /** Дополнительные блоки досье от других модулей: SERPIN.dossierBlocks.push((type, id, M) => html) и для выгрузки docBlocks. */
  S.dossierBlocks = S.dossierBlocks || [];
  S.docBlocks = S.docBlocks || [];
  const blocks = (type, id) => S.dossierBlocks.map(f => { try { return f(type, id, S.D.m) || ''; } catch (e) { console.error(e); return ''; } }).join('');
  const docBlocks = (type, id) => S.docBlocks.map(f => { try { return f(type, id, S.D.m) || ''; } catch (e) { console.error(e); return ''; } }).join('');

  function regSummary(type, id) {
    const last = {};
    for (const r of checksOf(type, id)) { const k = r.status === 'warning' ? r.registry + ':warning' : r.registry; if (!last[k]) last[k] = r; }  // уже по убыванию даты
    const keys = Object.keys(last);
    if (!keys.length) return '<span class="chip">реестры не проверялись</span>';
    return keys.map(k => `<span class="chip ${REG_STATUS[last[k].status][1]}">${REGISTRIES[last[k].registry][0]}: ${REG_STATUS[last[k].status][0].toLowerCase()}</span>`).join('');
  }

  function titleOf(type, id) {
    const M = S.D.m;
    if (type === 'channel') return M.channels.get(id)?.title || `канал #${id}`;
    if (type === 'person') return S.personName(M, id);
    if (type === 'identifier') return M.identifiers.get(id)?.value_normalized || `реквизит #${id}`;
    if (type === 'project') return C().projects.find(p => Number(p.id) === id)?.name || `проект #${id}`;
    if (type === 'social') return C().social_sources.find(s => Number(s.id) === id)?.name || `страница #${id}`;
    return '';
  }
  const hrefOf = (type, id) => ({ channel: '#source/', person: '#participant/', identifier: '#identifier/', project: '#project/', social: '#social/' }[type] || '#') + id;

  /* ---------- проект: показатели по карточке ТЗ п. 2.7 ---------- */
  function projectStats(pid) {
    const M = S.D.m, L = links(pid);
    const chIds = L.filter(l => l.target_type === 'channel').map(l => Number(l.target_id)).filter(id => M.channels.has(id));
    const chans = chIds.map(id => M.channels.get(id));
    const people = new Set(L.filter(l => l.target_type === 'person').map(l => Number(l.target_id)));
    const admins = new Set(), spreaders = new Set();
    for (const id of chIds) for (const ms of M.membersByChannel.get(id) || []) {
      people.add(ms.person_id);
      if (ms.role !== 'member') admins.add(ms.person_id);
    }
    for (const pidn of people) { const p = M.persons.get(pidn); if (p && p.suspCount >= 3) spreaders.add(pidn); }
    const refIds = new Set();
    for (const id of chIds) for (const i of M.identsByChannel.get(id) || []) if (['referral_link', 'referral_code'].includes(M.identifiers.get(i)?.kind)) refIds.add(i);
    for (const l of L.filter(x => x.target_type === 'identifier')) if (['referral_link', 'referral_code'].includes(M.identifiers.get(Number(l.target_id))?.kind)) refIds.add(Number(l.target_id));
    const social = L.filter(l => l.target_type === 'social').map(l => C().social_sources.find(s => Number(s.id) === Number(l.target_id))).filter(Boolean);
    const audience = chans.reduce((s, c) => s + (c.participants_count || 0), 0) + social.reduce((s, x) => s + (x.members || 0), 0);
    const posts = chIds.flatMap(id => (M.byChannel.get(id) || []).filter(m => m.susp));
    const signs = new Set(chans.flatMap(c => c.signCodes));
    const key = [...signs].some(c => S.SIGNS[c] && S.SIGNS[c][1]);
    const platforms = new Set([...chans.map(c => S.platOf(c)), ...social.map(s => s.platform)]);
    return { chans, social, people: people.size, admins: admins.size, spreaders: spreaders.size, refs: refIds.size, audience, posts,
      signs: [...signs].sort((a, b) => S.signOrder(a) - S.signOrder(b)), pyramid: signs.size >= 3 && key, platforms: [...platforms],
      maxRisk: Math.max(0, ...chans.map(c => c.score)) };
  }
  const projectLevel = (p, st) => p.risk_level || (S.projectRisk ? S.projectRisk(p.id).level : st.pyramid && st.maxRisk >= 0.6 ? 'HIGH' : st.maxRisk >= 0.3 ? 'MEDIUM' : 'LOW');
  function regStatus(type, id, reg) {
    const r = checksOf(type, id).find(x => x.registry === reg && x.status !== 'warning') || checksOf(type, id).find(x => x.registry === reg);
    return r ? REG_STATUS[r.status][0] : 'не проверялось';
  }

  /* ---------- список досье ---------- */
  S.page('dossiers', 'Досье и проекты', (M, id, sub) => {
    const tab = sub || 'projects';
    const tabs = [['projects', 'Проекты', C().projects.length], ['channels', 'Каналы и группы', M.channels.size],
      ['social', 'WhatsApp и Facebook', C().social_sources.length], ['people', 'Участники с признаками', [...M.persons.values()].filter(p => p.level !== 'LOW').length]];
    let body = '';
    if (tab === 'projects') {
      const rows = C().projects.map(p => ({ ...p, st: projectStats(p.id) })).map(p => ({ ...p, lvl: projectLevel(p, p.st) }));
      body = `<div class="card">${S.sortTable('pj', [
        { key: 'name', label: 'Проект', sort: p => (p.name || '').toLowerCase(), html: p => `<a href="#project/${p.id}">${esc(p.name)}</a>${p._test ? ' <span class="chip warning">тест</span>' : p._wait ? ' <span class="chip warning">ждёт отправки</span>' : ''}<div class="small muted">${esc([p.legal_name, p.domain, S.cityName(p.city)].filter(Boolean).join(' · '))}</div>` },
        { key: 'lvl', label: 'Риск', sort: p => ({ HIGH: 3, MEDIUM: 2, LOW: 1 }[p.lvl]), html: p => riskBadge(p.lvl) + (p.risk_level ? ' <span class="chip warning">вручную</span>' : '') },
        { key: 'audience', label: 'Аудитория', num: true, sort: p => p.st.audience, html: p => num(p.st.audience) },
        { key: 'chats', label: 'Площадки', num: true, sort: p => p.st.chans.length + p.st.social.length, html: p => num(p.st.chans.length + p.st.social.length) },
        { key: 'posts', label: 'С признаками', num: true, sort: p => p.st.posts.length, html: p => num(p.st.posts.length) },
        { key: 'reg', label: 'Реестры', sort: () => 0, html: p => `<div class="chips">${regSummary('project', p.id)}</div>` },
        { key: 'status', label: 'Статус', html: p => esc(PROJECT_STATUS[p.status] || p.status) },
      ], rows, { sortKey: 'lvl', href: p => '#project/' + p.id })}</div>`;
    } else if (tab === 'channels') {
      body = `<div class="card">${S.sourcesTable(M, [...M.channels.values()], 'dz-ch', 100)}</div>`;
    } else if (tab === 'social') {
      body = `<div class="card">${S.sortTable('dz-soc', [
        { key: 'name', label: 'Страница', html: s => `<a href="#social/${s.id}">${esc(s.name)}</a><div class="small muted">${esc(PLATFORM[s.platform] || s.platform)} · ${esc(s.kind || '')}</div>` },
        { key: 'risk_level', label: 'Риск', html: s => (s.risk_level ? riskBadge(s.risk_level) : '—') },
        { key: 'members', label: 'Участников', num: true, html: s => num(s.members) },
        { key: 'city', label: 'Город', html: s => esc(s.city ? S.cityName(s.city) : '—') },
      ], C().social_sources, { sortKey: 'name', sortDir: 1, href: s => '#social/' + s.id })}</div>`;
    } else {
      body = `<div class="card">${S.sortTable('dz-p', [
        { key: 'name', label: 'Участник', sort: p => S.personName(M, p.id), html: p => `<a href="#participant/${p.id}">${esc(S.personName(M, p.id))}</a>` },
        { key: 'points', label: 'Риск', num: true, html: p => riskBadge(p.level, p.points) },
        { key: 'suspCount', label: 'С признаками', num: true, html: p => num(p.suspCount) },
        { key: 'groups', label: 'Чатов', num: true, html: p => num(p.groups) },
      ], [...M.persons.values()].filter(p => p.level !== 'LOW'), { sortKey: 'points', href: p => '#participant/' + p.id })}</div>`;
    }
    return `
      <div class="page-head"><div><div class="eyebrow">Доказательная и аналитическая база</div><h1>Досье и проекты</h1>
        <p class="desc">Проект объединяет каналы, страницы соцсетей, участников и реквизиты одной схемы. В каждом досье — проверка по реестрам, материалы, история изменений и выгрузка в Word, PDF и Excel.</p></div>
        <div class="toolbar"><button class="btn primary" data-dz="new-project">${icon('plus')} Новое досье проекта</button></div></div>
      <div class="tabs">${tabs.map(([k, t, n]) => `<a href="#dossiers/${k}" class="${tab === k ? 'on' : ''}">${t} <span class="count">${num(n)}</span></a>`).join('')}</div>
      ${body}`;
  }, { section: 'dossiers' });

  /* ---------- досье проекта ---------- */
  S.page('project', 'Досье проекта', (M, id) => {
    const p = C().projects.find(x => Number(x.id) === id);
    if (!p) return S.notFound('Проект не найден');
    const st = projectStats(id), lvl = projectLevel(p, st);
    const L = links(id);
    const fields = Object.entries(p.fields || {}).filter(([, v]) => v !== '' && v != null);
    const linkRow = l => `<li><span><span class="chip">${esc(TYPE_NAME[l.target_type])}</span> <a href="${hrefOf(l.target_type, Number(l.target_id))}">${esc(titleOf(l.target_type, Number(l.target_id)))}</a>
      ${l.note ? `<span class="small muted"> — ${esc(l.note)}</span>` : ''}</span>${S.D.role === 'admin' ? `<button class="btn sm ghost" data-dz="unlink" data-id="${l.id}" title="Убрать из проекта">${icon('trash')}</button>` : ''}</li>`;
    return `
      <div class="page-head"><div><div class="eyebrow">Досье проекта ${id < 0 ? '(номер появится после отправки)' : '№ ' + String(id).padStart(6, '0')}${p._test ? ' · тест' : p._wait ? ' · ждёт отправки' : ''}</div><h1>${esc(p.name)}</h1>
        <p class="desc">${esc([p.legal_name, p.bin && 'БИН ' + p.bin, p.domain, p.city && S.cityName(p.city), PROJECT_STATUS[p.status]].filter(Boolean).join(' · '))}</p></div>
        ${dossierBar('project', id)}</div>
      <div class="chips" style="margin-bottom:16px">${riskBadge(lvl)}${p.created_by === 'автоматически' ? '<span class="chip info">Досье создано автоматически</span>' : ''}${p.risk_level ? `<span class="chip warning" title="${esc(p.risk_reason || '')}">уровень задан вручную</span>` : '<span class="chip info">Автоматический вывод</span>'}
        ${st.pyramid ? '<span class="chip danger">Признаки финансовой пирамиды выявлены</span>' : ''}${regSummary('project', id)}</div>
      <div class="grid g-kpi">
        ${kpi('Участников (аудитория)', num(st.audience), `выявлено лиц: ${num(st.people)}`, 'blue')}
        ${kpi('Чатов и страниц', num(st.chans.length + st.social.length), esc(st.platforms.map(x => PLATFORM[x]).join(', ') || 'не привязаны'), 'cyan')}
        ${kpi('Администраторов', num(st.admins), `активных распространителей: ${num(st.spreaders)}`, 'warning')}
        ${kpi('Реферальных связей', num(st.refs), `признаки: ${esc(st.signs.join(', ') || 'нет')}`, 'danger')}
      </div>
      <div class="card section"><div class="card-head"><h2>Карточка проекта (ТЗ п. 2.7)</h2><span class="auto-note">${icon('info')}Автоматический вывод — требует проверки сотрудником</span></div>
        <div class="card-body"><p style="margin:0">Проект «${esc(p.name)}»: выявлено участников — ${num(st.audience)}, открытых чатов и групп — ${num(st.chans.length + st.social.length)},
          администраторы — ${num(st.admins)}, активные распространители — ${num(st.spreaders)}, выявленные реферальные связи — ${num(st.refs)},
          лицензия АРРФР — ${esc(regStatus('project', id, 'ARRFR').toLowerCase())}, сведения в реестрах МФЦА — ${esc(regStatus('project', id, 'AIFC').toLowerCase())},
          признаки финансовой пирамиды — ${st.pyramid ? 'выявлены' : 'не выявлены'}, уровень риска — ${S.LEVEL_RU[lvl].toLowerCase()}.</p></div></div>
      <div class="grid g-2 section">
        <div class="card"><div class="card-head"><h2>Описание</h2>${editBtn('project', id)}</div><div class="card-body">
          ${p.description ? `<p style="white-space:pre-wrap;margin-top:0">${esc(p.description)}</p>` : '<p class="muted" style="margin-top:0">Описания нет — добавьте в «Редактировать».</p>'}
          <dl class="kv">${[['Категория', S.CATEGORIES[p.category] || p.category], ['Юрлицо', p.legal_name], ['БИН', p.bin], ['Сайт', p.domain], ['Город', p.city && S.cityName(p.city)],
            ['Уровень риска', p.risk_level ? `${S.LEVEL_RU[p.risk_level]} (вручную${p.risk_reason ? ': ' + p.risk_reason : ''})` : null], ...fields]
            .filter(([, v]) => v).map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}
            <dt>Создал</dt><dd>${esc(p.created_by || '')} · ${fmtDT(parseDate(p.created_at))}</dd></dl></div></div>
        <div class="card"><div class="card-head"><h2>Состав проекта</h2><button class="btn sm" data-dz="link" data-pid="${id}">${icon('link')} Добавить</button></div>
          <div class="card-body"><ul class="list-plain">${L.map(linkRow).join('') || '<li class="muted">Каналы, страницы, участники и реквизиты ещё не привязаны.</li>'}</ul></div></div>
      </div>
      ${blocks('project', id)}
      ${registrySection('project', id, p.legal_name || p.name)}
      ${mediaSection('project', id)}
      ${st.posts.length ? `<div class="section"><div class="page-head"><h2>Публикации с признаками (${num(st.posts.length)})</h2></div>
        <div class="posts">${st.posts.sort((a, b) => b.risk - a.risk).slice(0, 20).map(m => S.postCard(M, m, { short: true })).join('')}</div></div>` : ''}
      ${historySection('project', id)}`;
  }, { section: 'dossiers' });

  /* ---------- блоки досье ---------- */
  function editBtn(type, id) { return `<button class="btn sm ghost" data-dz="edit" data-type="${type}" data-id="${id}">${icon('edit')} Редактировать</button>`; }

  function dossierBar(type, id) {
    return `<div class="toolbar">${editBtn(type, id)}
      ${type !== 'project' ? `<button class="btn sm" data-dz="to-project" data-type="${type}" data-id="${id}">${icon('dossiers')} В проект</button>` : ''}
      <div class="menu-wrap"><button class="btn sm primary" data-dz="export-menu">${icon('download')} Выгрузить ▾</button>
        <div class="menu"><button data-dz="export" data-fmt="word" data-type="${type}" data-id="${id}">Досье — Word</button>
          <button data-dz="export" data-fmt="pdf" data-type="${type}" data-id="${id}">Досье — PDF</button>
          <button data-dz="export" data-fmt="excel" data-type="${type}" data-id="${id}">Цифры — Excel</button>
          <button data-dz="export" data-fmt="numpdf" data-type="${type}" data-id="${id}">Цифры — PDF</button></div></div></div>`;
  }

  function registrySection(type, id, subject) {
    const list = checksOf(type, id);
    return `<div class="card section" id="registry"><div class="card-head"><div><h2>Проверка легальности (ТЗ п. 2.4)</h2>
        <div class="sub">Лицензия, вид деятельности, реестры АРРФР и МФЦА, юрлицо, предупреждения регулятора. Отсутствие записи — признак, а не доказательство.</div></div>
        <button class="btn sm primary" data-dz="registry" data-type="${type}" data-id="${id}" data-subject="${esc(subject || '')}">${icon('plus')} Записать проверку</button></div>
      <div class="card-body"><p class="small muted" style="margin:0 0 8px">Проверить вручную на официальных сайтах:</p>${officialLinks()}
      ${S.registryHints ? S.registryHints(type, id, subject) : ''}
      ${list.length ? `<div class="table-wrap"><table><thead><tr><th>Реестр</th><th>Результат</th><th>Что проверяли</th><th>Лицензия / детали</th><th>Кто, когда</th></tr></thead><tbody>
        ${list.map(r => `<tr><td>${esc(REGISTRIES[r.registry][0])}</td><td><span class="chip ${REG_STATUS[r.status][1]}">${esc(REG_STATUS[r.status][0])}</span></td>
          <td>${esc(r.subject || '')}${r.source_url ? ` <a href="${esc(r.source_url)}" target="_blank" rel="noopener noreferrer">${icon('external')}</a>` : ''}</td>
          <td>${esc([r.license, r.details].filter(Boolean).join(' · '))}</td><td class="small">${esc(r.checked_by || '')}<br>${fmtDT(parseDate(r.checked_at))}${r.checked_by === 'автоматически' && r.status !== 'not_found'
            ? `<div class="toolbar" style="margin-top:6px"><button class="btn sm" data-rg="confirm" data-id="${r.id}">Подтвердить</button><button class="btn sm ghost" data-rg="reject" data-id="${r.id}">Не относится</button></div>` : ''}</td></tr>`).join('')}
      </tbody></table></div>` : '<p class="muted" style="margin:0">Проверок ещё не было. Откройте реестр, найдите организацию и запишите результат.</p>'}</div></div>`;
  }

  function mediaSection(type, id) {
    const list = mediaOf(type, id);
    return `<div class="card section"><div class="card-head"><div><h2>Материалы</h2><div class="sub">Скриншоты, фото, видео, документы (PDF). Хранятся в закрытом хранилище, видны только допущенным.</div></div>
        <label class="btn sm primary">${icon('image')} Добавить файлы<input type="file" hidden multiple accept="image/*,video/*,application/pdf" data-dz-upload="${type}:${id}"></label></div>
      <div class="card-body">${list.length ? `<div class="gallery">${list.map(m => `<figure class="media" data-media-id="${m.id}">
          ${m.kind === 'image' ? `<a data-media-open="${m.id}"><img data-media-src="${esc(m.path)}" alt="${esc(m.caption || m.name || '')}"></a>`
            : m.kind === 'video' ? `<video data-media-src="${esc(m.path)}" controls preload="metadata"></video>`
            : `<a class="file" data-media-open="${m.id}">${icon('file')} ${esc(m.name || 'файл')}</a>`}
          <figcaption>${esc(m.caption || m.name || '')}<span class="small muted">${esc(m.created_by || '')} · ${fmtDate(parseDate(m.created_at))}</span>
            ${S.D.role === 'admin' ? `<button class="btn sm ghost" data-dz="media-del" data-id="${m.id}" title="Удалить">${icon('trash')}</button>` : ''}</figcaption></figure>`).join('')}</div>`
        : '<p class="muted" style="margin:0">Материалов пока нет.</p>'}</div></div>`;
  }

  /** История изменений: записи журнала аудита по этому досье и всему, что к нему привязано. */
  function historyOf(type, id) {
    return C().audit_log.filter(a => {
      const r = a.after || a.before || {};
      if (type === 'project' && a.table_name === 'projects' && String(a.row_id) === String(id)) return true;
      if (type === 'project' && a.table_name === 'project_links' && Number(r.project_id) === id) return true;
      if (type === 'social' && a.table_name === 'social_sources' && String(a.row_id) === String(id)) return true;
      if (type === 'social' && a.table_name === 'social_posts' && Number(r.source_id) === id) return true;
      if (r.target_type === type && Number(r.target_id) === id) return true;
      if (a.table_name === 'chat_settings' && type === 'channel' && Number(r.channel_id) === id) return true;
      return a.row_id === `${type}:${id}` || (a.note && a.row_id === String(id) && a.table_name === ({ project: 'projects', channel: 'channels', person: 'persons', social: 'social_sources' }[type]));
    });
  }
  const ACTION = { insert: 'добавлено', update: 'изменено', delete: 'удалено', export_word: 'выгрузка Word', export_pdf: 'выгрузка PDF', export_excel: 'выгрузка Excel', import_registry: 'загрузка списка реестра', delete_registry: 'удаление списка реестра', import_chat: 'импорт выгрузки чата' };
  const TABLE_RU = { osint_runs: 'сбор из интернета', osint_findings: 'находка из интернета', projects: 'проект', project_links: 'состав проекта', dossier_edits: 'правка досье', media: 'материал', graph_edges: 'связь графа', registry_checks: 'проверка реестра',
    social_sources: 'страница соцсети', social_posts: 'публикация соцсети', chat_queue: 'очередь чатов', chat_settings: 'настройки сбора', reviews: 'оценка', web_access: 'доступ', alerts: 'уведомление', registry_entries: 'список реестра', priority: 'приоритет проверок' };
  function changes(a) {
    if (!a.before || !a.after) return '';
    const skip = new Set(['updated_at', 'updated_by', 'created_at', 'created_by']);
    const keys = [...new Set([...Object.keys(a.before), ...Object.keys(a.after)])].filter(k => !skip.has(k) && JSON.stringify(a.before[k]) !== JSON.stringify(a.after[k]));
    return keys.map(k => `<div class="small"><b>${esc(k)}</b>: <s class="muted">${esc(short(a.before[k]))}</s> → ${esc(short(a.after[k]))}</div>`).join('');
  }
  const short = v => { const s = typeof v === 'string' ? v : JSON.stringify(v); return s == null ? '—' : s.length > 160 ? s.slice(0, 160) + '…' : s; };
  function historySection(type, id) {
    const list = historyOf(type, id);
    return `<div class="card section"><div class="card-head"><div><h2>История изменений</h2><div class="sub">Кто, когда и что изменил — из журнала аудита</div></div><a href="#audit">Весь журнал →</a></div>
      <div class="card-body">${list.length ? `<ul class="timeline">${list.slice(0, 50).map(a => `<li><span class="small muted">${fmtDT(parseDate(a.at))}</span>
        <div><b>${esc(a.actor || '')}</b> — ${esc(ACTION[a.action] || a.action)} · ${esc(TABLE_RU[a.table_name] || a.table_name || '')}${a.note ? ': ' + esc(a.note) : ''}${changes(a)}</div></li>`).join('')}</ul>`
        : `<p class="muted" style="margin:0">Изменений ещё не было${S.testMode() ? ' (в тестовом режиме журнал не пишется)' : ''}.</p>`}</div></div>`;
  }

  /* ---------- досье канала, участника: добавляем блоки к существующим страницам ---------- */
  function extend(name, type, subject) {
    const base = S.pages[name];
    S.pages[name] = (M, id, sub) => {
      const html = base(M, id, sub);
      if (!html || html.includes('class="card empty"') && !M[type === 'channel' ? 'channels' : 'persons'].has(id)) return html;
      const x = type === 'channel' ? M.channels.get(id) : M.persons.get(id);
      const e = S.edits(type, id);
      const FIELD_RU = { title: 'название', description: 'описание', city: 'город', username: '@имя', type: 'тип', first_name: 'имя', last_name: 'фамилия', bio: 'о себе', phone: 'телефон' };
      const manual = x && x.manual ? `<div class="note-box section" style="margin-top:0">Есть ручные правки: ${esc([...x.manual.keys.map(k => FIELD_RU[k] || k), x.manual.risk_level && 'уровень риска'].filter(Boolean).join(', '))}
        ${x.manual.risk_level ? ` · уровень риска задан вручную: <b>${esc(S.LEVEL_RU[x.manual.risk_level])}</b>${x.manual.risk_reason ? ' — ' + esc(x.manual.risk_reason) : ''}` : ''}</div>` : '';
      const notes = e.notes ? `<div class="card section"><div class="card-head"><h2>Заметки сотрудника</h2>${editBtn(type, id)}</div><div class="card-body"><p style="white-space:pre-wrap;margin:0">${esc(e.notes)}</p></div></div>` : '';
      const custom = Object.entries(e.fields || {}).filter(([, v]) => v);
      const fields = custom.length ? `<div class="card section"><div class="card-head"><h2>Дополнительные сведения</h2>${editBtn(type, id)}</div><div class="card-body"><dl class="kv">${custom.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl></div></div>` : '';
      const projs = projectsOf(type, id);
      const inProjects = projs.length ? `<div class="chips" style="margin-bottom:12px">${projs.map(p => `<a class="chip info" href="#project/${p.id}">${icon('dossiers')} ${esc(p.name)}</a>`).join('')}</div>` : '';
      // панель досье — внутрь заголовка страницы, справа
      const end = headEnd(html);
      const head = end > 0 ? html.slice(0, end) + dossierBar(type, id) + html.slice(end) : html;
      return head + manual + inProjects + notes + fields + blocks(type, id) + registrySection(type, id, subject(x)) + mediaSection(type, id) + historySection(type, id);
    };
  }

  /** Позиция закрывающего </div> блока «page-head» (по глубине вложенности) — чтобы вставить кнопки или вкладки. */
  function headEnd(html) {
    const start = html.indexOf('<div class="page-head"');
    if (start < 0) return -1;
    const rx = /<div\b|<\/div>/g;
    rx.lastIndex = start;
    let depth = 0, m;
    while ((m = rx.exec(html))) {
      depth += m[0] === '</div>' ? -1 : 1;
      if (depth === 0) return m.index;
    }
    return -1;
  }

  /* ---------- окна: правка, новый проект, состав, проверка реестра ---------- */
  function modal(title, inner, kind, data = {}) {
    document.querySelector('.modal-back')?.remove();
    const box = document.createElement('div');
    box.className = 'modal-back';
    box.innerHTML = `<form class="card modal wide" data-dz-form="${kind}" ${Object.entries(data).map(([k, v]) => `data-${k}="${esc(v)}"`).join(' ')}>
      <div class="card-head"><h2>${esc(title)}</h2><button type="button" class="btn sm ghost" data-action="close-modal">✕</button></div>
      <div class="card-body form-grid">${inner}
        <div class="toolbar full"><button class="btn primary" type="submit">Сохранить</button><button class="btn" type="button" data-action="close-modal">Отмена</button>
          ${S.testMode() ? '<span class="small muted">Тестовый режим: в БД не сохранится</span>' : ''}</div></div></form>`;
    document.body.appendChild(box);
    box.querySelector('input:not([type=hidden]),textarea,select')?.focus();
  }
  const inp = (name, label, value, attrs = '') => `<label class="field">${label}<input type="text" name="${name}" value="${esc(value ?? '')}" ${attrs}></label>`;
  const area = (name, label, value, rows = 4) => `<label class="field full">${label}<textarea name="${name}" rows="${rows}">${esc(value ?? '')}</textarea></label>`;
  const sel = (name, label, opts, cur) => `<label class="field">${label}<select name="${name}">${Object.entries(opts).map(([k, v]) => `<option value="${esc(k)}" ${String(cur ?? '') === k ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></label>`;
  const citySel = cur => `<label class="field">Город<select name="city">${S.cityOptions(cur)}</select></label>`;
  const riskSel = cur => sel('risk_level', 'Уровень риска (вручную)', { '': 'автоматически', HIGH: 'Высокий', MEDIUM: 'Средний', LOW: 'Низкий' }, cur);
  function customFields(fields) {
    const rows = Object.entries(fields || {});
    return `<div class="field full">Дополнительные поля (любые: телефон офиса, адрес, ФИО руководителя, суммы…)
      <div class="kv-edit" data-kv>${[...rows, ['', '']].map(([k, v]) => `<div class="kv-row"><input type="text" data-k value="${esc(k)}" placeholder="Название"><input type="text" data-v value="${esc(v)}" placeholder="Значение"></div>`).join('')}</div>
      <button type="button" class="btn sm ghost" data-dz="kv-add">${icon('plus')} Ещё поле</button></div>`;
  }

  function openEdit(type, id) {
    if (type === 'project') {
      const p = C().projects.find(x => Number(x.id) === id) || {};
      modal(`Редактировать: ${p.name || 'проект'}`, inp('name', 'Название проекта', p.name, 'required') + sel('status', 'Статус', PROJECT_STATUS, p.status || 'active')
        + sel('category', 'Категория признаков', { '': '—', ...S.CATEGORIES }, p.category) + citySel(p.city)
        + inp('legal_name', 'Юрлицо', p.legal_name) + inp('bin', 'БИН', p.bin, 'inputmode="numeric" maxlength="12"') + inp('domain', 'Сайт / домен', p.domain)
        + riskSel(p.risk_level) + inp('risk_reason', 'Причина ручного уровня', p.risk_reason) + area('description', 'Описание схемы', p.description, 5)
        + customFields(p.fields), 'project-edit', { id });
      return;
    }
    if (type === 'social') { S.openSocialEdit(id); return; }
    const M = S.D.m, e = S.edits(type, id);
    const x = type === 'channel' ? M.channels.get(id) : M.persons.get(id);
    const auto = (x && x._auto) || {};
    const val = k => (e[k] != null ? e[k] : x ? (auto[k] ?? x[k]) : '');
    const body = type === 'channel'
      ? inp('title', 'Название', val('title')) + citySel(e.city || x?.city) + area('description', 'Описание', val('description'), 3)
      : inp('first_name', 'Имя', val('first_name')) + inp('last_name', 'Фамилия', val('last_name')) + inp('username', '@имя', val('username')) + inp('phone', 'Телефон', val('phone'))
        + area('bio', 'О себе', val('bio'), 2);
    modal(`Редактировать досье: ${titleOf(type, id)}`, body + riskSel(e.risk_level) + inp('risk_reason', 'Причина ручного уровня', e.risk_reason)
      + area('notes', 'Заметки сотрудника', e.notes, 4) + customFields(e.fields)
      + '<p class="small muted full" style="margin:0">Автоматические данные не стираются: правки показываются поверх них и видны в истории изменений.</p>', 'edit', { type, id });
  }

  function readKV(form) {
    const out = {};
    form.querySelectorAll('.kv-row').forEach(r => { const k = r.querySelector('[data-k]').value.trim(), v = r.querySelector('[data-v]').value.trim(); if (k) out[k] = v; });
    return out;
  }

  function openNewProject(preset = {}) {
    modal('Новое досье проекта', inp('name', 'Название проекта', preset.name || '', 'required placeholder="например: QazInvest Pro"')
      + sel('category', 'Категория признаков', { '': '—', ...S.CATEGORIES }, '') + citySel('') + inp('legal_name', 'Юрлицо (если заявлено)', '')
      + inp('bin', 'БИН', '', 'inputmode="numeric" maxlength="12"') + inp('domain', 'Сайт / домен', '') + riskSel('') + area('description', 'Описание схемы', '', 4)
      + customFields({}), 'project-new', preset.link ? { ltype: preset.link[0], lid: preset.link[1] } : {});
  }

  function openLink(pid) {
    const M = S.D.m;
    const opts = [
      ...[...M.channels.values()].map(c => [`channel:${c.id}`, `${S.PLAT_RU[S.platOf(c)]}: ${c.title}`]),
      ...C().social_sources.map(s => [`social:${s.id}`, `${PLATFORM[s.platform]}: ${s.name}`]),
      ...[...M.persons.values()].filter(p => p.level !== 'LOW' || p.adminGroups).map(p => [`person:${p.id}`, `Участник: ${S.personName(M, p.id)}`]),
      ...[...M.identifiers.values()].map(i => [`identifier:${i.id}`, `${S.KINDS[i.kind] || i.kind}: ${i.value_normalized}`]),
    ];
    modal('Добавить в проект', `<label class="field full">Что добавить<input list="dz-link-opts" name="pick" required placeholder="начните вводить название, @имя, ссылку…">
      <datalist id="dz-link-opts">${opts.map(([v, t]) => `<option value="${esc(t)}" data-v="${v}"></option>`).join('')}</datalist></label>`
      + inp('note', 'Пояснение (необязательно)', ''), 'link', { pid, opts: JSON.stringify(opts) });
  }

  function openToProject(type, id) {
    const list = C().projects;
    modal(`«${titleOf(type, id)}» — в проект`, `<label class="field full">Проект<select name="pid"><option value="">— выберите —</option>${list.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('')}
      <option value="new">+ создать новый проект</option></select></label>` + inp('note', 'Пояснение (необязательно)', ''), 'to-project', { type, id });
  }

  function openRegistry(type, id, subject) {
    modal('Проверка по реестру', sel('registry', 'Реестр', Object.fromEntries(Object.entries(REGISTRIES).map(([k, v]) => [k, v[0] + ' — ' + v[1]])), 'ARRFR')
      + sel('status', 'Результат', Object.fromEntries(Object.entries(REG_STATUS).map(([k, v]) => [k, v[0]])), 'not_found')
      + inp('subject', 'Что искали (название, юрлицо, БИН)', subject) + inp('license', 'Лицензия: номер, вид деятельности', '')
      + inp('source_url', 'Ссылка на запись или страницу поиска', '') + area('details', 'Детали: что заявлено и что найдено', '', 3)
      + `<p class="small muted full" style="margin:0">Откройте реестр по ссылке, выполните поиск и зафиксируйте результат. Кто и когда проверял — запишется автоматически.</p>`,
    'registry', { type, id });
  }

  /* ---------- файлы: Supabase Storage (в тестовом режиме — только в памяти браузера) ---------- */
  const localFiles = new Map();  // путь → objectURL (тестовый режим)
  const signed = new Map();      // путь → [url, до]
  async function upload(type, id, files) {
    for (const f of files) {
      const kind = f.type.startsWith('image/') ? 'image' : f.type.startsWith('video/') ? 'video' : 'file';
      const safe = f.name.replace(/[^\w.\-]+/g, '_').slice(-80);
      const path = `${type}/${id}/${Date.now()}-${safe}`;
      try {
        if (S.testMode()) localFiles.set(path, URL.createObjectURL(f));
        else {
          const res = await fetch(`${S.BASE}/storage/v1/object/${BUCKET}/${path}`, {
            method: 'POST', body: f,
            headers: { apikey: S.CFG.anonKey, Authorization: 'Bearer ' + await S.token(), 'Content-Type': f.type || 'application/octet-stream', 'x-upsert': 'false' },
          });
          if (!res.ok) { const d = await res.json().catch(() => ({})); throw new Error(d.message || d.error || res.statusText); }
        }
        await S.write('POST', 'media', { target_type: type, target_id: id, kind, path, name: f.name, mime: f.type, size: f.size });
        toast(`${S.testMode() ? 'Тест: ' : ''}Загружено: ${f.name}`);
      } catch (e) { toast(`Не загрузилось «${f.name}»: ${e.message}`, true); }
    }
    try { await S.D.loadControl(); } catch { /* сеть */ }
    S.render();
  }
  async function mediaUrl(path) {
    if (localFiles.has(path)) return localFiles.get(path);
    const c = signed.get(path);
    if (c && c[1] > Date.now()) return c[0];
    const res = await fetch(`${S.BASE}/storage/v1/object/sign/${BUCKET}/${path}`, {
      method: 'POST', headers: { apikey: S.CFG.anonKey, Authorization: 'Bearer ' + await S.token(), 'Content-Type': 'application/json' },
      body: JSON.stringify({ expiresIn: 3600 }),
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok || !d.signedURL) throw new Error(d.message || 'нет доступа к файлу');
    const url = `${S.BASE}/storage/v1${d.signedURL}`;
    signed.set(path, [url, Date.now() + 50 * 60e3]);
    return url;
  }
  S.afterRender.push(() => {
    document.querySelectorAll('[data-media-src]').forEach(async el => {
      try { el.src = await mediaUrl(el.dataset.mediaSrc); } catch { el.replaceWith(Object.assign(document.createElement('span'), { className: 'small muted', textContent: 'файл недоступен' + (S.testMode() ? ' (тестовые файлы живут до перезагрузки страницы)' : '') })); }
    });
  });

  /* ---------- выгрузка ---------- */
  function docFor(type, id) {
    const M = S.D.m;
    const tbl = (head, rows) => `<table><tr>${head.map(h => `<th>${esc(h)}</th>`).join('')}</tr>${rows.map(r => `<tr>${r.map(v => `<td>${v}</td>`).join('')}</tr>`).join('')}</table>`;
    const postsHtml = posts => posts.slice(0, 60).map(m => {
      const c = M.channels.get(m.channel_id) || {}, url = S.link(M, m);
      return `<h3>${esc(c.title || '')} · ${esc(S.personName(M, m.sender_person_id))} · ${fmtDT(m.d)}</h3>
        <div>${esc(S.CLASSES[m.msg_class] || '')}, вероятность ${pct(m.class_confidence)}${m.category ? ' · ' + esc(S.CATEGORIES[m.category] || m.category) : ''}</div>
        <div class="quote">${esc((m.text || '').slice(0, 1200))}</div>
        ${Object.entries(m.ai_signs || {}).map(([k, q]) => `<div class="meta">${esc(k)} · ${esc(S.SIGNS[k]?.[0] || '')}: «${esc(q)}»</div>`).join('')}
        ${url ? `<div class="meta">Источник: <a href="${esc(url)}">${esc(url)}</a></div>` : ''}`;
    }).join('');
    const regHtml = () => { const l = checksOf(type, id); return l.length ? tbl(['Реестр', 'Результат', 'Что проверяли', 'Детали', 'Кто, когда'], l.map(r => [esc(REGISTRIES[r.registry][0]), esc(REG_STATUS[r.status][0]), esc(r.subject || ''), esc([r.license, r.details, r.source_url].filter(Boolean).join(' · ')), esc(`${r.checked_by || ''}, ${fmtDT(parseDate(r.checked_at))}`)])) : '<p class="muted">Проверки по реестрам не проводились.</p>'; };
    const mediaHtml = () => { const l = mediaOf(type, id); return l.length ? `<ul>${l.map(m => `<li>${esc(m.name || m.path)}${m.caption ? ' — ' + esc(m.caption) : ''} (${esc(m.created_by || '')}, ${fmtDate(parseDate(m.created_at))})</li>`).join('')}</ul>` : '<p class="muted">Материалов нет.</p>'; };
    const e = S.edits(type, id);
    const extra = Object.entries(type === 'project' ? (C().projects.find(p => Number(p.id) === id)?.fields || {}) : (e.fields || {})).filter(([, v]) => v);
    let title, body, sheets;
    if (type === 'project') {
      const p = C().projects.find(x => Number(x.id) === id), st = projectStats(id), lvl = projectLevel(p, st);
      title = `Досье проекта «${p.name}»`;
      const figures = [['Участников (аудитория)', st.audience], ['Выявлено лиц', st.people], ['Чатов и страниц', st.chans.length + st.social.length], ['Администраторов', st.admins],
        ['Активных распространителей', st.spreaders], ['Реферальных связей', st.refs], ['Публикаций с признаками', st.posts.length], ['Признаки S1–S10', st.signs.join(', ') || 'нет'],
        ['Лицензия АРРФР', regStatus('project', id, 'ARRFR')], ['Реестр МФЦА', regStatus('project', id, 'AIFC')], ['Признаки финансовой пирамиды', st.pyramid ? 'выявлены' : 'не выявлены'],
        ['Уровень риска', S.LEVEL_RU[lvl] + (p.risk_level ? ' (задан вручную)' : ' (автоматический вывод)')]];
      body = `<h1>${esc(title)}</h1><p class="meta">Досье ${id < 0 ? '(ещё не отправлено в базу)' : '№ ' + String(id).padStart(6, '0')} · ${esc(PROJECT_STATUS[p.status] || '')} · создал ${esc(p.created_by || '')} ${fmtDT(parseDate(p.created_at))}</p>
        <h2>Краткое описание</h2><p>${esc(p.description || '—')}</p>
        ${tbl(['Сведение', 'Значение'], [['Юрлицо', esc(p.legal_name || '—')], ['БИН', esc(p.bin || '—')], ['Сайт', esc(p.domain || '—')], ['Город', esc(p.city ? S.cityName(p.city) : '—')], ['Категория', esc(S.CATEGORIES[p.category] || '—')], ...extra.map(([k, v]) => [esc(k), esc(v)])])}
        <h2>Ключевые показатели</h2>${tbl(['Показатель', 'Значение'], figures.map(([k, v]) => [esc(k), esc(typeof v === 'number' ? num(v) : v)]))}
        <h2>Используемые площадки и состав</h2>${tbl(['Тип', 'Название'], links(id).map(l => [esc(TYPE_NAME[l.target_type]), esc(titleOf(l.target_type, Number(l.target_id))) + (l.note ? ' — ' + esc(l.note) : '')]))}
        <h2>Результаты проверки лицензий</h2>${regHtml()}
        <h2>Выявленные признаки и публикации</h2>${postsHtml(st.posts.sort((a, b) => b.risk - a.risk)) || '<p class="muted">Нет.</p>'}
        ${docBlocks(type, id)}<h2>Приложения (материалы)</h2>${mediaHtml()}`;
      sheets = [{ name: 'Показатели', header: ['Показатель', 'Значение'], rows: figures },
        { name: 'Состав', header: ['Тип', 'Название', 'Пояснение'], rows: links(id).map(l => [TYPE_NAME[l.target_type], titleOf(l.target_type, Number(l.target_id)), l.note || '']) },
        { name: 'Публикации', header: ['Дата', 'Источник', 'Автор', 'Класс', 'Вероятность', 'Признаки', 'Текст', 'Ссылка'], rows: st.posts.map(m => [m.d ? m.d.toISOString() : '', M.channels.get(m.channel_id)?.title || '', S.personName(M, m.sender_person_id), S.CLASSES[m.msg_class] || '', m.class_confidence || 0, Object.keys(m.ai_signs || {}).join(', '), m.text || '', S.link(M, m) || '']) }];
    } else if (type === 'channel') {
      const c = M.channels.get(id);
      title = `Досье канала «${c.title}»`;
      const posts = (M.byChannel.get(id) || []).filter(m => m.susp).sort((a, b) => b.risk - a.risk);
      const people = (M.membersByChannel.get(id) || []).map(ms => ({ ms, p: M.persons.get(ms.person_id) })).filter(x => x.p).sort((a, b) => b.p.points - a.p.points);
      const figures = [['Участников', c.participants_count || 0], ['Публикаций', c.posts], ['С признаками', c.suspCount], ['Признаки S1–S10', c.signCodes.join(', ') || 'нет'],
        ['Риск (модель B)', Math.round(c.score * 100)], ['Уровень риска', S.LEVEL_RU[c.manual?.risk_level || c.level] + (c.manual?.risk_level ? ' (вручную)' : '')],
        ['Признаки пирамиды', c.pyramidSigns ? 'выявлены' : 'не выявлены'], ['Город', c.city ? S.cityName(c.city) : 'не определён'], ['Первая публикация', fmtDate(c.firstDate)], ['Последняя', fmtDate(c.lastDate)]];
      body = `<h1>${esc(title)}</h1><p class="meta">${esc(S.chanUrl(c) || 'закрытый')} · ${esc(S.TYPE_RU[c.type] || c.type)}</p>
        <h2>Описание</h2><p>${esc(c.description || '—')}</p>${e.notes ? `<h2>Заметки сотрудника</h2><p>${esc(e.notes)}</p>` : ''}
        ${extra.length ? tbl(['Сведение', 'Значение'], extra.map(([k, v]) => [esc(k), esc(v)])) : ''}
        <h2>Ключевые показатели</h2>${tbl(['Показатель', 'Значение'], figures.map(([k, v]) => [esc(k), esc(typeof v === 'number' ? num(v) : v)]))}
        <h2>Профиль риска</h2>${c.factors.length ? `<ul>${c.factors.map(f => `<li>${esc(f)}</li>`).join('')}</ul>` : '<p>Признаков не выявлено.</p>'}
        ${c.signCodes.map(k => `<div class="quote">${esc(k)} · ${esc(S.SIGNS[k]?.[0] || '')}: «${esc(c.signs[k])}»</div>`).join('')}
        <h2>Администраторы и активные участники</h2>${tbl(['Участник', 'Роль', 'Риск', 'Сообщений'], people.slice(0, 40).map(({ ms, p }) => [esc(S.personName(M, p.id)), esc(S.ROLE_RU[ms.role] || ms.role), esc(`${S.LEVEL_RU[p.level]} ${p.points}`), num(p.posts)]))}
        <h2>Результаты проверки по реестрам</h2>${regHtml()}
        <h2>Публикации с признаками</h2>${postsHtml(posts) || '<p class="muted">Нет.</p>'}${docBlocks(type, id)}<h2>Приложения</h2>${mediaHtml()}`;
      sheets = [{ name: 'Показатели', header: ['Показатель', 'Значение'], rows: figures },
        { name: 'Участники', header: ['Участник', 'Роль', 'Уровень', 'Баллы', 'Сообщений', 'С признаками'], rows: people.map(({ ms, p }) => [S.personName(M, p.id), S.ROLE_RU[ms.role] || ms.role, S.LEVEL_RU[p.level], p.points, p.posts, p.suspCount]) },
        { name: 'Публикации', header: ['Дата', 'Автор', 'Класс', 'Вероятность', 'Признаки', 'Текст', 'Ссылка'], rows: posts.map(m => [m.d ? m.d.toISOString() : '', S.personName(M, m.sender_person_id), S.CLASSES[m.msg_class] || '', m.class_confidence || 0, Object.keys(m.ai_signs || {}).join(', '), m.text || '', S.link(M, m) || '']) },
        { name: 'Участники по дням', header: ['Дата', 'Участников'], rows: (M.snapshots.get(id) || []).map(s => [s.captured_at, s.participants_count || 0]) }];
    } else if (type === 'person') {
      const p = M.persons.get(id);
      title = `Досье участника ${S.personName(M, id)}`;
      const msgs = (M.bySender.get(id) || []).filter(m => !m.service).sort((a, b) => b.risk - a.risk);
      const mem = (M.membersByPerson.get(id) || []).map(ms => [M.channels.get(ms.channel_id)?.title || '', S.ROLE_RU[ms.role] || ms.role, ms.messages_count || 0]);
      const figures = [['Уровень риска', S.LEVEL_RU[p.manual?.risk_level || p.level] + (p.manual?.risk_level ? ' (вручную)' : ' (автоматический вывод)')], ['Баллы', p.points],
        ['Чатов', p.groups], ['Администрирует', p.adminGroups], ['Сообщений', p.posts], ['С признаками', p.suspCount], ['Вербовка', p.recruit], ['Реф. ссылки', p.refs], ['Привлёк участников', p.invited]];
      body = `<h1>${esc(title)}</h1><p class="meta">${esc([p.first_name, p.last_name].filter(Boolean).join(' '))}${p.username ? ' · t.me/' + esc(p.username) : ''}</p>
        <h2>Карточка участника (ТЗ п. 2.7)</h2><p>Участник ${esc(S.personName(M, id))}: активен в ${num(p.groups)} группах, администрирует ${num(p.adminGroups)}, разместил ${num(p.posts)} публикаций (с признаками — ${num(p.suspCount)}),
          привлечено участников — ${num(p.invited)}, реферальные ссылки — ${p.refs ? 'обнаружены' : 'не обнаружены'}, уровень риска — ${esc(S.LEVEL_RU[p.level].toLowerCase())}. ${esc(p.notes.join('; '))}</p>
        <h2>Основания оценки</h2><ul>${p.reasons.map(r => `<li>${esc(r)}</li>`).join('') || '<li>Признаков нет</li>'}</ul>
        ${e.notes ? `<h2>Заметки сотрудника</h2><p>${esc(e.notes)}</p>` : ''}${extra.length ? tbl(['Сведение', 'Значение'], extra.map(([k, v]) => [esc(k), esc(v)])) : ''}
        <h2>Показатели</h2>${tbl(['Показатель', 'Значение'], figures.map(([k, v]) => [esc(k), esc(typeof v === 'number' ? num(v) : v)]))}
        <h2>Чаты</h2>${tbl(['Чат', 'Роль', 'Сообщений'], mem.map(r => r.map(v => esc(typeof v === 'number' ? num(v) : v))))}
        <h2>Результаты проверки по реестрам</h2>${regHtml()}<h2>Сообщения с признаками</h2>${postsHtml(msgs.filter(m => m.susp)) || '<p class="muted">Нет.</p>'}${docBlocks(type, id)}<h2>Приложения</h2>${mediaHtml()}`;
      sheets = [{ name: 'Показатели', header: ['Показатель', 'Значение'], rows: figures }, { name: 'Чаты', header: ['Чат', 'Роль', 'Сообщений'], rows: mem },
        { name: 'Сообщения', header: ['Дата', 'Чат', 'Класс', 'Вероятность', 'Текст', 'Ссылка'], rows: msgs.map(m => [m.d ? m.d.toISOString() : '', M.channels.get(m.channel_id)?.title || '', S.CLASSES[m.msg_class] || '', m.class_confidence || 0, m.text || '', S.link(M, m) || '']) }];
    } else {
      const d = S.socialDoc(id);
      title = d.title; body = d.body + `<h2>Результаты проверки по реестрам</h2>${regHtml()}${docBlocks(type, id)}<h2>Приложения</h2>${mediaHtml()}`; sheets = d.sheets;
    }
    return { title, body, sheets };
  }

  function doExport(fmt, type, id) {
    const d = docFor(type, id), audit = { id, table: { project: 'projects', channel: 'channels', person: 'persons', social: 'social_sources' }[type] };
    if (fmt === 'word') S.exportWord(d.title, d.body, audit);
    if (fmt === 'pdf') S.exportPdf(d.title, d.body, audit);
    if (fmt === 'excel') S.exportExcel(d.title, d.sheets, audit);
    if (fmt === 'numpdf') S.sheetsPdf(d.title + ' — цифры', d.sheets, audit);
  }

  /* ---------- события ---------- */
  document.addEventListener('click', async e => {
    const mo = e.target.closest('[data-media-open]');
    if (mo) {
      const m = C().media.find(x => Number(x.id) === Number(mo.dataset.mediaOpen));
      const w = window.open('', '_blank');  // окно — сразу, иначе браузер блокирует после await
      try { const url = await mediaUrl(m.path); if (w) w.location = url; } catch (err) { if (w) w.close(); toast('Файл недоступен: ' + err.message, true); }
      return;
    }
    const b = e.target.closest('[data-dz]');
    if (!b) { document.querySelectorAll('.menu-wrap.open').forEach(m => m.classList.remove('open')); return; }
    const a = b.dataset.dz, type = b.dataset.type, id = Number(b.dataset.id);
    if (a === 'export-menu') { b.parentElement.classList.toggle('open'); return; }
    document.querySelectorAll('.menu-wrap.open').forEach(m => m.classList.remove('open'));
    if (a === 'edit') openEdit(type, id);
    if (a === 'new-project') openNewProject();
    if (a === 'link') openLink(Number(b.dataset.pid));
    if (a === 'to-project') openToProject(type, id);
    if (a === 'registry') openRegistry(type, id, b.dataset.subject);
    if (a === 'export') doExport(b.dataset.fmt, type, id);
    if (a === 'kv-add') b.previousElementSibling.insertAdjacentHTML('beforeend', '<div class="kv-row"><input type="text" data-k placeholder="Название"><input type="text" data-v placeholder="Значение"></div>');
    if (a === 'unlink' && confirm('Убрать из проекта? Сам канал, участник или реквизит не удаляется.')) S.control(() => S.write('DELETE', 'project_links', undefined, 'id=eq.' + id), 'Убрано из проекта');
    if (a === 'media-del' && confirm('Удалить материал? Файл будет удалён из хранилища без возможности восстановления.')) deleteMedia(id);
  });

  async function deleteMedia(id) {
    const m = C().media.find(x => Number(x.id) === id);
    await S.control(async () => {
      await S.write('DELETE', 'media', undefined, 'id=eq.' + id);
      if (m && !S.testMode()) {
        await fetch(`${S.BASE}/storage/v1/object/${BUCKET}`, { method: 'DELETE', headers: { apikey: S.CFG.anonKey, Authorization: 'Bearer ' + await S.token(), 'Content-Type': 'application/json' }, body: JSON.stringify({ prefixes: [m.path] }) });
      }
    }, 'Материал удалён');
  }

  document.addEventListener('change', e => {
    const up = e.target.closest('[data-dz-upload]');
    if (up && up.files.length) { const [type, id] = up.dataset.dzUpload.split(':'); upload(type, Number(id), [...up.files]); }
  });

  document.addEventListener('submit', async e => {
    const f = e.target.closest('[data-dz-form]');
    if (!f) return;
    e.preventDefault();
    const kind = f.dataset.dzForm, d = Object.fromEntries(new FormData(f)), ds = f.dataset;
    const clean = o => Object.fromEntries(Object.entries(o).map(([k, v]) => [k, typeof v === 'string' ? v.trim() : v]).map(([k, v]) => [k, v === '' ? null : v]));
    f.querySelector('button[type=submit]').disabled = true;
    const close = () => document.querySelector('.modal-back')?.remove();
    let ok = true;
    if (kind === 'project-edit' || kind === 'project-new') {
      const body = clean({ name: d.name, status: d.status || 'active', category: d.category, city: d.city, legal_name: d.legal_name, bin: d.bin, domain: d.domain,
        risk_level: d.risk_level, risk_reason: d.risk_reason, description: d.description });
      body.fields = readKV(f);
      if (kind === 'project-edit') ok = await S.control(() => S.write('PATCH', 'projects', body, 'id=eq.' + ds.id), 'Досье проекта сохранено');
      else {
        let created;
        ok = await S.control(async () => {
          created = (await S.write('POST', 'projects', body))[0];
          if (created && ds.ltype) await S.write('POST', 'project_links', { project_id: created.id, target_type: ds.ltype, target_id: Number(ds.lid) });
        }, 'Досье проекта создано');
        if (created) ok = true;  // проект уже есть: повторная отправка формы создала бы второй
        if (created) location.hash = '#project/' + created.id;
      }
      if (ok) close();
    }
    if (kind === 'edit') {
      const prev = S.edits(ds.type, Number(ds.id));
      const data = { ...prev, ...clean(Object.fromEntries(Object.entries(d))) };
      data.fields = readKV(f);
      // правкой считается только то, что отличается от автоматических данных
      const M = S.D.m, x = ds.type === 'channel' ? M.channels.get(Number(ds.id)) : M.persons.get(Number(ds.id));
      const auto = k => (x && x._auto && k in x._auto ? x._auto[k] : x ? x[k] : undefined);
      for (const k of Object.keys(data)) if (data[k] == null || (k !== 'fields' && (auto(k) ?? null) === data[k])) delete data[k];
      if (!Object.keys(data.fields || {}).length) delete data.fields;
      ok = await S.control(() => S.write('POST', 'dossier_edits', { target_type: ds.type, target_id: Number(ds.id), data }, 'on_conflict=target_type,target_id'), 'Досье сохранено');
      if (ok) close();
    }
    if (kind === 'link') {
      const opts = JSON.parse(ds.opts), hit = opts.find(([, t]) => t === d.pick);
      if (!hit) { toast('Выберите вариант из списка', true); f.querySelector('button[type=submit]').disabled = false; return; }
      const [type, id] = hit[0].split(':');
      ok = await S.control(() => S.write('POST', 'project_links', { project_id: Number(ds.pid), target_type: type, target_id: Number(id), note: d.note || null }), 'Добавлено в проект');
      if (ok) close();
    }
    if (kind === 'to-project') {
      if (d.pid === 'new') { close(); openNewProject({ name: titleOf(ds.type, Number(ds.id)), link: [ds.type, ds.id] }); return; }
      if (!d.pid) { toast('Выберите проект', true); f.querySelector('button[type=submit]').disabled = false; return; }
      ok = await S.control(() => S.write('POST', 'project_links', { project_id: Number(d.pid), target_type: ds.type, target_id: Number(ds.id), note: d.note || null }), 'Добавлено в проект');
      if (ok) close();
    }
    if (kind === 'registry') {
      ok = await S.control(() => S.write('POST', 'registry_checks', { target_type: ds.type, target_id: Number(ds.id), ...clean({ registry: d.registry, status: d.status, subject: d.subject, license: d.license, source_url: d.source_url, details: d.details }) }), 'Результат проверки записан');
      if (ok) close();
    }
  });

  extend('source', 'channel', c => (c ? c.title : ''));
  extend('participant', 'person', p => (p ? [p.first_name, p.last_name].filter(Boolean).join(' ') || p.username || '' : ''));
  Object.assign(S, { OFFICIAL, officialLinks, projectStats, mediaOf, mediaUrl, checksOf, links, headEnd, dossierBar, registrySection, mediaSection, historySection, regSummary, projectsOf, openNewProject, modal, inp, area, sel, citySel, riskSel, customFields, readKV, PLATFORM, REGISTRIES, REG_STATUS, TABLE_RU, ACTION, changes, titleOf, hrefOf, TYPE_NAME, doExport });
})();
