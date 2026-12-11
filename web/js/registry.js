/* Реестры (ТЗ п. 2.4): загрузка официальных списков и автосверка досье.
   Списки АФМ и МФЦА локальный сайт загружает и сверяет сам (tg/serpin_tg/autopilot.py); АРРФР и ЦБ РФ отдают списки файлами.
   Файл администратор загружает здесь → строки попадают в таблицу registry_entries → каждое досье сверяется с ними:
   совпадение по БИН, домену или названию (без «ТОО», «АО», кавычек). Результат записывается в проверку одной кнопкой —
   решение и подпись остаются за сотрудником. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, fmtDT, parseDate, icon, toast } = S;
  const C = () => S.D.ctrl;
  const KIND = { licensed: 'лицензии и разрешения', warning: 'предупреждения, нелегальная деятельность' };
  // организационно-правовые формы: в JS  не работает с кириллицей — границы слов задаём пробелами
  const FORMS = new RegExp('(^| )(' + ['микрофинансовая организация', 'товарищество с ограниченной ответственностью', 'акционерное общество', 'общество с ограниченной ответственностью', 'жауапкершілігі шектеулі серіктестік',
    'тоо', 'ао', 'ооо', 'оао', 'зао', 'пао', 'ип', 'кх', 'пк', 'мфо', 'тов', 'жшс', 'ақ', 'llp', 'llc', 'ltd', 'limited', 'jsc', 'inc', 'corp', 'co', 'gmbh', 'plc'].join('|') + ')(?= |$)', 'g');
  const normName = s => (' ' + String(s || '').toLowerCase().replace(/ё/g, 'е').replace(/[^0-9a-zа-яәғқңөұүһі]+/gi, ' ') + ' ').replace(FORMS, ' ').replace(FORMS, ' ').replace(/\s+/g, ' ').trim();
  const normBin = s => (String(s || '').match(/\d{12}/) || [null])[0];

  /* ---------- список строк: с сервера (или тестовые — только в памяти вкладки) ---------- */
  let entries = null, loading = false, testRows = [], sources = [], mark = '';
  const LOCAL = !!(window.SERPIN_CONFIG || {}).local;
  const stamp = () => sources.map(s => s.ok_at || '').join();
  async function load(force) {
    if (loading || (entries && !force)) return;
    loading = true;
    try { entries = (await S.rest('registry_entries', 'select=id,registry,list_kind,name,name_norm,bin,license,activity,domain,url,source_file,created_by,created_at&order=id')).map(prep); }
    catch (e) { entries = []; toast('Списки реестров не загрузились: ' + e.message, true); }
    if (LOCAL) try { sources = await S.rest('registry_sources', 'select=*'); mark = stamp(); } catch (e) { /* список источников — справка, без него страница работает */ }
    loading = false;
    S.render();
  }
  // списки обновляет сам сайт: когда загрузились новые — перечитываем
  if (LOCAL) setInterval(async () => {
    if (entries === null || loading) return;
    try { sources = await S.rest('registry_sources', 'select=*'); if (stamp() !== mark) await load(true); } catch (e) { /* сайт перезапускается */ }
  }, 30000);
  function prep(r) { return { ...r, name_norm: r.name_norm || normName(r.name), bin: normBin(r.bin), domain: r.domain ? S.hostOf(r.domain) : null }; }
  const all = () => (entries || []).concat(testRows);
  let index = null, indexOf = null;
  function idx() {
    const list = all();
    if (indexOf === list) return index;
    const byBin = new Map(), byDomain = new Map(), byName = new Map(), loaded = new Set();
    const put = (m, k, r) => { if (!k) return; if (!m.has(k)) m.set(k, []); m.get(k).push(r); };
    for (const r of list) { put(byBin, r.bin, r); put(byDomain, r.domain, r); put(byName, r.name_norm, r); loaded.add(r.registry + ':' + r.list_kind); }
    indexOf = list; index = { byBin, byDomain, byName, loaded, list };
    return index;
  }

  /** Что сверять у объекта досье: названия, БИН, домены. */
  function subjectOf(type, id) {
    const M = S.D.m, names = new Set(), bins = new Set(), domains = new Set(S.domainsOf ? S.domainsOf(type, id, M) : []);
    if (type === 'project') {
      const p = C().projects.find(x => Number(x.id) === id) || {};
      [p.name, p.legal_name, ...Object.values(p.fields || {}).filter(v => /тоо|ао|llp|ltd|ооо/i.test(String(v)))].forEach(v => v && names.add(v));
      if (normBin(p.bin)) bins.add(normBin(p.bin));
      for (const v of Object.values(p.fields || {})) if (normBin(v)) bins.add(normBin(v));
    } else if (type === 'channel') {
      const c = M.channels.get(id); if (c) names.add(c.title);
    } else if (type === 'social') {
      const s = C().social_sources.find(x => Number(x.id) === id); if (s) names.add(s.name);
    } else if (type === 'person') {
      const p = M.persons.get(id); if (p) names.add([p.first_name, p.last_name].filter(Boolean).join(' '));
    }
    if (type === 'channel' || type === 'project') {
      const chIds = type === 'channel' ? [id] : (S.projectRisk ? S.projectRisk(id).chIds : []);
      for (const c of chIds) for (const i of M.identsByChannel.get(c) || []) { const x = M.identifiers.get(i); if (x && (x.kind === 'bin') && normBin(x.value_normalized)) bins.add(normBin(x.value_normalized)); if (x && x.kind === 'company_name') names.add(x.value_normalized); }
    }
    return { names: [...names].filter(n => normName(n).length >= 3), bins: [...bins], domains: [...domains] };
  }
  /** Совпадения: [{r, how}] — по БИН и домену точно, по названию — точно или все слова короткого названия входят в длинное. */
  function matches(type, id) {
    const I = idx(), sub = subjectOf(type, id), out = new Map();
    const hit = (r, how) => { if (!out.has(r.id)) out.set(r.id, { r, how }); };
    for (const b of sub.bins) for (const r of I.byBin.get(b) || []) hit(r, `БИН ${b}`);
    for (const d of sub.domains) for (const r of I.byDomain.get(d) || []) hit(r, `сайт ${d}`);
    for (const n of sub.names) {
      const k = normName(n);
      for (const r of I.byName.get(k) || []) hit(r, `название «${n}»`);
      const words = k.split(' ').filter(w => w.length >= 3);
      if (!words.length || k.length < 5) continue;
      for (const r of I.list) {
        if (out.has(r.id) || !r.name_norm) continue;
        const rw = new Set(r.name_norm.split(' '));
        const short = words.length <= rw.size ? words : r.name_norm.split(' ').filter(w => w.length >= 3);
        const long = words.length <= rw.size ? rw : new Set(words);
        if (short.length && short.every(w => long.has(w)) && short.join('').length >= 5) hit(r, `похожее название «${r.name}» ↔ «${n}»`);
      }
    }
    return [...out.values()].slice(0, 12);
  }
  /** Предложения результата проверки по каждому загруженному реестру. */
  function suggestions(type, id) {
    const I = idx(), ms = matches(type, id), out = [];
    for (const { r, how } of ms) out.push({ registry: r.registry, status: r.list_kind === 'warning' ? 'warning' : /микрофинанс|ломбард|кредитное товарищ/i.test(r.activity || '') ? 'activity_mismatch' : 'found_licensed', subject: r.name, license: r.license || null,
      details: `Автосверка со списком «${r.source_file || S.REGISTRIES[r.registry][0]}»: ${how}${r.activity ? '; вид деятельности: ' + r.activity : ''}`, source_url: r.url || S.REGISTRIES[r.registry][2] || null, how, exact: !how.startsWith('похожее') });
    for (const reg of new Set([...I.loaded].filter(x => x.endsWith(':licensed')).map(x => x.split(':')[0]))) {
      if (!ms.some(m => m.r.registry === reg && m.r.list_kind === 'licensed')) {
        const sub = subjectOf(type, id);
        if (sub.names.length || sub.bins.length) out.push({ registry: reg, status: 'not_found', subject: sub.names[0] || sub.bins[0], license: null,
          details: `Автосверка: в загруженном списке «${[...new Set(I.list.filter(r => r.registry === reg && r.list_kind === 'licensed').map(r => r.source_file))].join(', ')}» совпадений нет (искали: ${[...sub.names, ...sub.bins, ...sub.domains].join(', ')})`,
          source_url: S.REGISTRIES[reg][2] || null, how: 'нет в списке', exact: true });
      }
    }
    return out;
  }
  const already = (type, id, s) => S.checksOf(type, id).some(c => c.registry === s.registry && c.status === s.status && (c.details || '').startsWith('Автосверка'))
    || S.checksOf(type, id).some(c => c.registry === s.registry && c.status === 'unknown' && (c.details || '').startsWith('Отклонено'));

  /** Чего не хватает: списки АРРФР программа скачать не может. */
  const I_ARRFR = () => { const has = idx().loaded, no = sources.filter(s => !s.auto && !has.has(s.key)); return no.length ? `<div class="small muted" style="margin-top:6px">${no.length > 1 ? 'Списки АРРФР не загружены' : `Не загружен список АРРФР «${esc(no[0].title)}»`}, по нему проверки нет. <a href="#registries/lists">Как загрузить</a></div>` : ''; };
  function sourcesCard() {
    if (!LOCAL || !sources.length) return '';
    const has = idx().loaded;
    return `<div class="card section"><div class="card-head"><div><h2>Источники списков</h2><div class="sub">Реестры АФМ и МФЦА программа загружает сама раз в сутки и сверяет с ними все досье</div></div>
        <button class="btn sm" data-rg="refresh">${icon('refresh')} Обновить сейчас</button></div>
      <div class="table-wrap"><table><thead><tr><th>Список</th><th>Как загружается</th><th>Состояние</th><th></th></tr></thead><tbody>${sources.map(s => `<tr><td>${esc((s.auto ? '' : 'АРРФР: ') + s.title)}</td>
        <td>${s.auto ? 'Сама программа' : 'Скачайте файл и положите в папку reestry — программа загрузит его сама'}</td>
        <td>${s.auto ? (s.ok_at ? `<span class="chip success">загружен</span> <span class="small">${num(s.rows)} записей · ${fmtDT(parseDate(s.ok_at))}</span>` : '<span class="chip">загружается</span>') + (s.error ? `<div class="small muted">Последняя попытка: ${esc(s.error)}</div>` : '')
          : `<span class="chip ${has.has(s.key) ? 'success' : 'warning'}">${has.has(s.key) ? 'загружен' : 'не загружен'}</span>${s.site_updated ? ` <span class="small">${s.rows && has.has(s.key) ? num(s.rows) + ' записей · ' : ''}на сайте обновлён ${esc(s.site_updated)}</span>` : ''}${s.loaded_version && s.site_updated && s.loaded_version !== s.site_updated ? ' <span class="chip warning">скачайте новый файл</span>' : ''}${s.file_error ? `<div class="small muted">Не загружено: ${esc(s.file_error)}</div>` : ''}`}</td>
        <td><a class="btn sm" href="${esc(s.page)}" target="_blank" rel="noopener noreferrer">${icon('external')} Открыть</a></td></tr>`).join('')}</tbody></table></div></div>`;
  }

  S.registryHints = (type, id) => {
    if (entries === null) { load(); return '<div class="hint-box">Загружаю списки реестров для автосверки…</div>'; }
    if (!all().length && LOCAL) return `<div class="hint-box">${sources.some(s => s.auto && s.error) ? `Списки пока не загрузились: ${esc(sources.filter(s => s.auto && s.error).map(s => s.error).join('; '))}. Программа повторит сама.` : 'Официальные списки загружаются — проверка появится здесь сама через минуту-две.'}</div>`;
    if (!all().length) return `<div class="hint-box">Автосверка недоступна: списки реестров не загружены. ${S.D.role === 'admin' ? '<a href="#registries/import">Загрузить список</a>' : 'Попросите администратора загрузить их в разделе «Реестры».'}</div>`;
    const list = suggestions(type, id);
    if (LOCAL) {  // точные совпадения и «нет в списке» программа уже записала сама — остаётся то, что решает человек
      const left = list.map((s, i) => [s, i]).filter(([s]) => !already(type, id, s) && s.status !== 'not_found');
      const ok = sources.filter(s => s.auto && s.ok_at);
      return `<div class="hint-box"><b>Сверка идёт сама</b> <span class="small muted">раз в сутки: ${esc(ok.map(s => `${s.title} (${num(s.rows)}, ${fmtDT(parseDate(s.ok_at))})`).join(' · ') || 'списки загружаются')}</span>
        ${left.map(([s, i]) => `<div class="row"><span><span class="chip warning">Похоже, проверьте</span> <span class="small">${esc(S.REGISTRIES[s.registry][0])}: ${esc(s.how)}</span></span><button class="btn sm" data-rg="apply" data-type="${type}" data-id="${id}" data-i="${i}">Это та же организация</button></div>`).join('')}
        ${sources.filter(s => s.ok_at && s.key.endsWith(':warning') && !S.checksOf(type, id).some(c => c.status === 'warning' && s.key.startsWith(c.registry + ':'))).map(s => `<div class="small" style="margin-top:6px">${esc((s.auto ? '' : 'АРРФР: ') + s.title.split(' (')[0])}: точных совпадений нет</div>`).join('')}
        ${I_ARRFR()}</div>`;
    }
    if (!list.length) return '<div class="hint-box">Автосверка: для этого досье нечего сверять (нет названия, БИН или сайта).</div>';
    return `<div class="hint-box"><b>Автосверка с загруженными списками</b> <span class="small muted">— предложение, запишите после проверки</span>
      ${list.map((s, i) => `<div class="row"><span><span class="chip ${S.REG_STATUS[s.status][1]}">${esc(S.REGISTRIES[s.registry][0])}: ${esc(S.REG_STATUS[s.status][0].toLowerCase())}</span> <span class="small">${esc(s.how)}${s.exact ? '' : ' (проверьте вручную)'}</span></span>
        ${already(type, id, s) ? '<span class="small muted">записано</span>' : `<button class="btn sm" data-rg="apply" data-type="${type}" data-id="${id}" data-i="${i}">Записать</button>`}</div>`).join('')}</div>`;
  };

  /* ---------- чтение Excel (.xlsx) без библиотек: zip + DecompressionStream + DOMParser ---------- */
  async function unzip(buf) {
    const v = new DataView(buf), files = {};
    let eocd = -1;
    for (let i = buf.byteLength - 22; i >= Math.max(0, buf.byteLength - 70000); i--) if (v.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    if (eocd < 0) throw new Error('файл не похож на Excel (.xlsx)');
    let p = v.getUint32(eocd + 16, true);
    const n = v.getUint16(eocd + 10, true);
    for (let k = 0; k < n; k++) {
      const method = v.getUint16(p + 10, true), size = v.getUint32(p + 20, true), nameLen = v.getUint16(p + 28, true), extra = v.getUint16(p + 30, true), comment = v.getUint16(p + 32, true), off = v.getUint32(p + 42, true);
      const name = new TextDecoder().decode(new Uint8Array(buf, p + 46, nameLen));
      files[name] = { method, size, off };
      p += 46 + nameLen + extra + comment;
    }
    return async name => {
      const f = files[name];
      if (!f) return null;
      const start = f.off + 30 + v.getUint16(f.off + 26, true) + v.getUint16(f.off + 28, true), data = new Uint8Array(buf, start, f.size);
      if (f.method === 0) return new TextDecoder().decode(data);
      const out = new Response(new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw')));
      return new TextDecoder().decode(await out.arrayBuffer());
    };
  }
  async function readXlsx(file) {
    const get = await unzip(await file.arrayBuffer()), xml = s => new DOMParser().parseFromString(s, 'application/xml');
    const ss = await get('xl/sharedStrings.xml');
    const strings = ss ? [...xml(ss).getElementsByTagName('si')].map(si => [...si.getElementsByTagName('t')].map(t => t.textContent).join('')) : [];
    const sheet = await get('xl/worksheets/sheet1.xml');
    if (!sheet) throw new Error('в файле нет первого листа');
    const col = ref => { let n = 0; for (const ch of ref.replace(/\d+/g, '')) n = n * 26 + ch.charCodeAt(0) - 64; return n - 1; };
    return [...xml(sheet).getElementsByTagName('row')].map(r => {
      const out = [];
      for (const c of r.getElementsByTagName('c')) {
        const t = c.getAttribute('t'), vv = c.getElementsByTagName('v')[0]?.textContent ?? [...c.getElementsByTagName('t')].map(x => x.textContent).join('');
        out[col(c.getAttribute('r') || 'A')] = t === 's' ? strings[Number(vv)] : vv;
      }
      return Array.from(out, x => (x == null ? '' : String(x).trim()));
    });
  }
  function readCsv(text) {
    const first = text.split(/\r?\n/, 1)[0], d = [';', '\t', ','].sort((a, b) => first.split(b).length - first.split(a).length)[0];
    const rows = [];
    let row = [], cell = '', q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) { if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (ch === '"') q = false; else cell += ch; continue; }
      if (ch === '"') q = true; else if (ch === d) { row.push(cell.trim()); cell = ''; } else if (ch === '\n') { row.push(cell.trim()); rows.push(row); row = []; cell = ''; } else if (ch !== '\r') cell += ch;
    }
    if (cell || row.length) { row.push(cell.trim()); rows.push(row); }
    return rows.filter(r => r.some(Boolean));
  }
  const COLS = { name: /наимен|назван|name|организац|компан|юр.*лиц|атауы|субъект/i, bin: /бин|bin|иин|рнн/i, license: /лиценз|license|номер|№/i, activity: /вид|деятельн|activity|услуг|қызмет/i, domain: /сайт|домен|site|url|web|интернет/i };
  function mapHeader(rows) {
    // строка заголовка — первая, где нашлось «наименование»
    const hi = Math.max(0, rows.slice(0, 15).findIndex(r => r.some(c => COLS.name.test(c))));
    const head = rows[hi] || [], map = {};
    for (const [k, rx] of Object.entries(COLS)) { const i = head.findIndex((c, j) => rx.test(c) && !Object.values(map).includes(j)); if (i >= 0) map[k] = i; }
    if (map.name == null) map.name = 0;
    return { hi, head, map };
  }

  /* ---------- страница ---------- */
  let draft = null;  // разобранный файл до загрузки
  S.page('registries', 'Реестры', (M, id, sub) => {
    if (entries === null) load();
    const tab = sub || 'lists', I = idx(), admin = S.D.role === 'admin';
    const files = new Map();
    for (const r of I.list) { const k = [r.registry, r.list_kind, r.source_file || '—'].join('|'); if (!files.has(k)) files.set(k, { r, n: 0 }); files.get(k).n++; }
    let body = '';
    if (tab === 'lists') {
      body = `<div class="card">${files.size ? `<div class="table-wrap"><table><thead><tr><th>Реестр</th><th>Список</th><th>Файл</th><th class="num">Строк</th><th>Загрузил</th><th></th></tr></thead><tbody>
        ${[...files.entries()].map(([k, { r, n }]) => `<tr><td>${esc(S.REGISTRIES[r.registry][0])}</td><td>${esc(KIND[r.list_kind])}</td><td>${esc(r.source_file || '—')}${r._test ? ' <span class="chip warning">тест</span>' : ''}</td><td class="num">${num(n)}</td>
          <td class="small">${esc(r.created_by || '')}<br>${fmtDT(parseDate(r.created_at))}</td><td>${admin ? `<button class="btn sm ghost" data-rg="drop" data-key="${esc(k)}" title="Удалить список">${icon('trash')}</button>` : ''}</td></tr>`).join('')}</tbody></table></div>`
        : `<div class="empty">${entries === null ? 'Загрузка…' : 'Списков ещё нет.'} ${admin ? '<a href="#registries/import">Загрузить файл</a>' : ''}</div>`}</div>
        <div class="card section"><div class="card-head"><h2>Где взять списки</h2></div><div class="card-body"><ul class="list-plain">${Object.entries(S.REGISTRIES).filter(([, r]) => r[2]).map(([, [n, d, u]]) =>
          `<li><span><b>${esc(n)}</b> — ${esc(d)}</span><a href="${u}" target="_blank" rel="noopener noreferrer">${icon('external')} открыть</a></li>`).join('')}</ul>
          <p class="small muted">Скачайте перечень на официальном сайте (Excel или CSV) и загрузите во вкладке «Загрузка». Повторная загрузка того же файла заменит прежнюю.</p></div></div>`;
    } else if (tab === 'check') {
      const objs = [...C().projects.map(p => ['project', Number(p.id)]), ...[...M.channels.values()].filter(c => c.suspCount).map(c => ['channel', c.id]), ...C().social_sources.map(s => ['social', Number(s.id)])];
      const rows = I.list.length ? objs.map(([t, i]) => ({ t, i, s: suggestions(t, i) })).filter(x => x.s.length) : [];
      const pending = rows.flatMap(x => x.s.filter(s => s.exact && !already(x.t, x.i, s)).map(s => [x.t, x.i, s]));
      body = `<div class="card"><div class="card-head"><div><h2>Автосверка всех досье</h2><div class="sub">Проекты, каналы с признаками, страницы соцсетей против загруженных списков. Точные совпадения (БИН, сайт, название) и «нет в списке» можно записать разом; похожие названия — только по одной, после проверки.</div></div>
          ${pending.length ? `<button class="btn primary" data-rg="apply-all">${icon('check')} Записать точные (${num(pending.length)})</button>` : ''}</div>
        ${!I.list.length ? '<div class="empty">Сначала загрузите списки реестров.</div>' : rows.length ? `<div class="table-wrap"><table><thead><tr><th>Досье</th><th>Предложение</th></tr></thead><tbody>
          ${rows.map(x => `<tr><td><a href="${S.hrefOf(x.t, x.i)}">${esc(S.titleOf(x.t, x.i))}</a><div class="small muted">${esc(S.TYPE_NAME[x.t])}</div></td><td>${x.s.map((s, k) => `<div class="row" style="display:flex;justify-content:space-between;gap:8px;padding:2px 0">
            <span><span class="chip ${S.REG_STATUS[s.status][1]}">${esc(S.REGISTRIES[s.registry][0])}: ${esc(S.REG_STATUS[s.status][0].toLowerCase())}</span> <span class="small">${esc(s.how)}</span></span>
            ${already(x.t, x.i, s) ? '<span class="small muted">записано</span>' : `<button class="btn sm" data-rg="apply" data-type="${x.t}" data-id="${x.i}" data-i="${k}">Записать</button>`}</div>`).join('')}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">Нечего сверять.</div>'}</div>`;
    } else {
      body = !admin ? '<div class="card empty">Загружать списки может только администратор.</div>' : `<div class="card"><div class="card-head"><div><h2>Загрузка списка</h2><div class="sub">Excel (.xlsx, первый лист) или CSV. Нужен столбец с наименованием; БИН, номер лицензии, вид деятельности и сайт — если есть.</div></div></div>
        <form class="card-body form-grid" data-rg-form>
          ${S.sel('registry', 'Реестр', Object.fromEntries(Object.entries(S.REGISTRIES).map(([k, v]) => [k, v[0]])), draft?.registry || 'ARRFR')}
          ${S.sel('list_kind', 'Что это за список', { licensed: 'Лицензии и разрешения (организация легальна)', warning: 'Предупреждения: нелегальная деятельность, пирамиды' }, draft?.list_kind || 'licensed')}
          <label class="field full">Файл<input type="file" accept=".xlsx,.csv,.txt" data-rg-file></label>
          ${draft ? `<div class="field full"><b>${esc(draft.file)}</b>: строк ${num(draft.rows.length)}. Столбцы: ${Object.entries(draft.map).map(([k, i]) => `${{ name: 'наименование', bin: 'БИН', license: 'лицензия', activity: 'вид деятельности', domain: 'сайт' }[k]} ← «${esc(draft.head[i] || 'столбец ' + (i + 1))}»`).join(', ')}
            <div class="table-wrap" style="margin-top:8px"><table><thead><tr><th>Наименование</th><th>БИН</th><th>Лицензия</th><th>Вид деятельности</th><th>Сайт</th></tr></thead><tbody>
            ${draft.rows.slice(0, 5).map(r => `<tr><td>${esc(r.name)}</td><td class="mono">${esc(r.bin || '')}</td><td>${esc(r.license || '')}</td><td>${esc(r.activity || '')}</td><td>${esc(r.domain || '')}</td></tr>`).join('')}</tbody></table></div></div>
            <div class="toolbar full"><button class="btn primary" type="submit">${icon('upload')} Загрузить ${num(draft.rows.length)} строк</button>${S.testMode() ? '<span class="small muted">Тестовый режим: список будет только в этой вкладке</span>' : ''}</div>` : ''}
        </form></div>`;
    }
    return `<div class="page-head"><div><div class="eyebrow">Модуль проверки легальности</div><h1>Реестры</h1>
        <p class="desc">Перечни АРРФР, МФЦА, ЦБ РФ и других регуляторов для автоматической сверки досье: лицензия, предупреждения, совпадение БИН и сайта. Отсутствие в списке — признак, а не доказательство.</p></div></div>
      <div class="card section"><div class="card-head"><div><h2>Официальные реестры и сайты</h2><div class="sub">Откройте, найдите организацию по названию или БИН и запишите результат в досье. Загруженные ниже списки сверяются со всеми досье автоматически</div></div></div>
        <div class="card-body">${S.officialLinks()}</div></div>
      ${sourcesCard()}
      <div class="tabs"><a href="#registries/lists" class="${tab === 'lists' ? 'on' : ''}">Загруженные списки <span class="count">${num(I.list.length)}</span></a>
        <a href="#registries/check" class="${tab === 'check' ? 'on' : ''}">Автосверка досье</a>${admin ? `<a href="#registries/import" class="${tab === 'import' ? 'on' : ''}">Загрузка</a>` : ''}</div>${body}`;
  });

  /* ---------- события ---------- */
  document.addEventListener('change', async e => {
    const f = e.target.closest('[data-rg-file]');
    if (!f || !f.files.length) return;
    const file = f.files[0], form = f.closest('form');
    try {
      const raw = /\.xlsx$/i.test(file.name) ? await readXlsx(file) : readCsv(await file.text());
      const about = raw.slice(0, 15).flat().join(' ').toLowerCase();
      if (about.includes('коллекторск')) throw new Error('это реестр коллекторских агентств, для проверки на пирамиды он не подходит');
      if (about.includes('неактуальн')) throw new Error('в самом файле написано, что реестр неактуален');
      const { hi, head, map } = mapHeader(raw);
      const rows = raw.slice(hi + 1).map(r => ({ name: r[map.name], bin: map.bin != null ? normBin(r[map.bin]) : null, license: map.license != null ? r[map.license] || null : null,
        activity: map.activity != null ? r[map.activity] || null : null, domain: map.domain != null && r[map.domain] ? S.hostOf(r[map.domain]) : null })).filter(r => r.name && normName(r.name).length >= 2);
      if (!rows.length) throw new Error('не нашлось строк с наименованием');
      draft = { file: file.name, head, map, rows, registry: form.registry.value, list_kind: form.list_kind.value };
    } catch (err) { toast('Не удалось прочитать файл: ' + err.message, true); draft = null; }
    S.render();
  });
  document.addEventListener('submit', async e => {
    const f = e.target.closest('[data-rg-form]');
    if (!f) return;
    e.preventDefault();
    if (!draft) return;
    const reg = f.registry.value, kind = f.list_kind.value, file = draft.file;
    const rows = draft.rows.map(r => ({ registry: reg, list_kind: kind, name: r.name.slice(0, 500), name_norm: normName(r.name), bin: r.bin, license: r.license, activity: r.activity, domain: r.domain, source_file: file }));
    f.querySelector('button[type=submit]').disabled = true;
    try {
      if (S.testMode()) {
        testRows = testRows.filter(r => !(r.registry === reg && r.list_kind === kind && r.source_file === file))
          .concat(rows.map((r, i) => prep({ ...r, id: -1e6 - testRows.length - i, _test: true, created_by: (S.session?.email || '') + ' (тест)', created_at: new Date().toISOString() })));
      } else {
        await S.restWrite('DELETE', 'registry_entries', undefined, `registry=eq.${reg}&list_kind=eq.${kind}&source_file=eq.${encodeURIComponent(file)}`).catch(() => null);  // замена прежней загрузки
        for (let i = 0; i < rows.length; i += 500) await S.restWrite('POST', 'registry_entries', rows.slice(i, i + 500));
        await S.logAction('import_registry', `Загружен список «${file}» (${S.REGISTRIES[reg][0]}, ${KIND[kind]}): ${rows.length} строк`, null, 'registry_entries');
        await load(true);
      }
      toast(`${S.testMode() ? 'Тест: ' : ''}загружено строк: ${rows.length}`);
      draft = null;
      location.hash = '#registries/check';
    } catch (err) { toast('Не загрузилось: ' + err.message, true); f.querySelector('button[type=submit]').disabled = false; }
    S.render();
  });
  const record = (type, id, s) => S.write('POST', 'registry_checks', { target_type: type, target_id: id, registry: s.registry, status: s.status, subject: s.subject, license: s.license, details: s.details, source_url: s.source_url });
  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-rg]');
    if (!b) return;
    const act = b.dataset.rg;
    if (act === 'apply') {
      const type = b.dataset.type, id = Number(b.dataset.id), s = suggestions(type, id)[Number(b.dataset.i)];
      if (s) await S.control(() => record(type, id, s), 'Результат проверки записан');
    }
    if (act === 'refresh') {
      try { await S.restWrite('POST', 'registry_sources', {}); toast('Списки обновляются, это займёт около минуты'); } catch (err) { toast(err.message, true); }
    }
    if (act === 'confirm' || act === 'reject') {
      const r = C().registry_checks.find(x => String(x.id) === b.dataset.id);
      if (r) await S.control(() => S.write('PATCH', 'registry_checks', act === 'confirm' ? { details: r.details.replace(/\. Совпало только название.*$/, '') + '. Подтверждено сотрудником' }
        : { status: 'unknown', details: 'Отклонено сотрудником, это другая организация. ' + r.details }, 'id=eq.' + r.id), act === 'confirm' ? 'Совпадение подтверждено' : 'Совпадение отклонено');
    }
    if (act === 'apply-all') {
      const M = S.D.m, objs = [...C().projects.map(p => ['project', Number(p.id)]), ...[...M.channels.values()].filter(c => c.suspCount).map(c => ['channel', c.id]), ...C().social_sources.map(s => ['social', Number(s.id)])];
      const todo = objs.flatMap(([t, i]) => suggestions(t, i).filter(s => s.exact && !already(t, i, s)).map(s => [t, i, s]));
      if (!confirm(`Записать ${todo.length} результатов автосверки? Каждый попадёт в досье и журнал аудита от вашего имени.`)) return;
      await S.control(async () => { for (const [t, i, s] of todo) await record(t, i, s); }, `Записано проверок: ${todo.length}`);
    }
    if (act === 'drop') {
      const [reg, kind, file] = b.dataset.key.split('|');
      if (!confirm(`Удалить список «${file}» (${S.REGISTRIES[reg][0]})? Уже записанные проверки в досье останутся.`)) return;
      if (testRows.some(r => r.source_file === file && r.registry === reg)) testRows = testRows.filter(r => !(r.source_file === file && r.registry === reg && r.list_kind === kind));
      else if (S.testMode()) toast('В тестовом режиме загруженные в БД списки не удаляются', true);
      else {
        try {
          await S.restWrite('DELETE', 'registry_entries', undefined, `registry=eq.${reg}&list_kind=eq.${kind}&source_file=eq.${encodeURIComponent(file)}`);
          await S.logAction('delete_registry', `Удалён список «${file}» (${S.REGISTRIES[reg][0]})`, null, 'registry_entries');
          await load(true);
        } catch (err) { toast(err.message, true); }
      }
      S.render();
    }
  });
  S.registryMatches = (type, id) => matches(type, Number(id));
  /** Текст первого подходящего файла из zip-архива (выгрузка чата WhatsApp). */
  S.unzipText = async (file, pick) => {
    const buf = await file.arrayBuffer(), v = new DataView(buf);
    let eocd = -1;
    for (let i = buf.byteLength - 22; i >= Math.max(0, buf.byteLength - 70000); i--) if (v.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    if (eocd < 0) throw new Error('это не zip-архив');
    let p = v.getUint32(eocd + 16, true);
    for (let k = 0; k < v.getUint16(eocd + 10, true); k++) {
      const nameLen = v.getUint16(p + 28, true), name = new TextDecoder().decode(new Uint8Array(buf, p + 46, nameLen));
      p += 46 + nameLen + v.getUint16(p + 30, true) + v.getUint16(p + 32, true);
      if (pick(name)) return (await unzip(buf))(name);
    }
    throw new Error('в архиве нет текстового файла чата');
  };
})();
