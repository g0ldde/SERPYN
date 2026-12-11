/* Анализ поверх собранных данных — всё скриптом, без AI:
   риск проекта (модель B по всему составу) и динамика риска с причинами (ТЗ п. 4.4);
   похожие тексты и одинаковые картинки в разных чатах, связанные проекты, группы каналов «возможно одна схема» (п. 4.3);
   сайты проектов: снимки, изменения, возраст домена (п. 2.6, фактор R10). */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, fmtDT, fmtDate, parseDate, riskBadge, icon, toast } = S;
  const C = () => S.D.ctrl;
  const DAY = 864e5;
  const STRONG = ['wallet', 'phone', 'card', 'referral_link', 'referral_code', 'domain', 'url', 'email', 'bin', 'bot'];
  const keySign = c => !!(S.SIGNS[c] || [])[1];
  const levelOf = (score, codes) => (score >= 60 && codes.length >= 3 && codes.some(keySign) ? 'HIGH' : score >= 30 ? 'MEDIUM' : 'LOW');
  const cache = (fn) => { const w = new WeakMap(); return (M, ...a) => { const k = a.join('|'); let m = w.get(M); if (!m) w.set(M, m = new Map()); if (!m.has(k)) m.set(k, fn(M, ...a)); return m.get(k); }; };

  /* ================= риск проекта ================= */
  function projectRisk(pid, asOf) { return projRisk(S.D.m, Number(pid), asOf || 0); }
  const projRisk = cache((M, pid, asOf) => {
    const ctx = M.ctx, at = asOf || null;
    // каналы проекта — весь нынешний состав (история риска — это история самих каналов); R7 — по составу на дату
    const L = ctx.linksOf.get(pid) || [];
    const chIds = L.filter(l => l.target_type === 'channel').map(l => Number(l.target_id)).filter(id => M.channels.has(id));
    const chans = chIds.map(id => (at ? { id, ...S.channelRisk(M, id, at) } : M.channels.get(id)));
    const parts = [];
    const add = (code, pts, text, evidence = []) => { if (pts) parts.push({ code, pts, text, evidence }); };
    const signs = {};
    for (const c of chans) for (const k of c.signCodes) if (!(k in signs)) signs[k] = c.signs[k];
    const codes = Object.keys(signs).sort((a, b) => S.signOrder(a) - S.signOrder(b));
    add('R1', Math.min(50, codes.reduce((s, c) => s + (keySign(c) ? 10 : 5), 0)), `признаки ${codes.join(', ')}`);
    const checks = S.lastChecks(ctx.checks.filter(r => (r.target_type === 'project' && Number(r.target_id) === pid) || (r.target_type === 'channel' && chIds.includes(Number(r.target_id)))), at);
    const v = Object.values(checks);
    if (v.some(r => r.status === 'warning')) add('R3', 25, 'в списке предупреждений регулятора');
    else if (v.some(r => r.status === 'activity_mismatch')) add('R4', 10, 'лицензия есть, но вид деятельности не совпадает');
    else if (v.some(r => r.status === 'found_licensed')) add('R5', -25, 'лицензия найдена и деятельность совпадает — проверить вручную');
    else if (checks.ARRFR?.status === 'not_found' && checks.AIFC?.status === 'not_found') add('R2', 15, 'лицензия АРРФР не найдена и нет в реестре МФЦА');
    const grow = chans.filter(c => c.growth && c.growth.rate >= 0.3);
    if (grow.length) add('R6', 10, `рост участников ≥30% за 7 дней: ${grow.map(c => M.channels.get(c.id)?.title).join(', ')}`);
    const places = L.filter(l => (l.target_type === 'channel' || l.target_type === 'social') && (!at || parseDate(l.created_at) <= at));
    const types = new Set(places.map(l => (l.target_type === 'channel' ? S.platOf(M.channels.get(Number(l.target_id))) : ctx.social.get(Number(l.target_id))?.platform)).filter(Boolean));
    if (places.length >= 3 || types.size >= 2) add('R7', 5, types.size >= 2 ? `на ${types.size} типах площадок` : `${places.length} каналов и страниц`);
    const people = new Set(L.filter(l => l.target_type === 'person').map(l => Number(l.target_id)));
    for (const id of chIds) for (const x of M.membersByChannel.get(id) || []) people.add(x.person_id);
    const hi = [...people].filter(id => M.high && M.high.has(id));
    if (hi.length >= 2) add('R8', 10, `участников с высоким риском: ${hi.length}`);
    const victims = chans.reduce((s, c) => s + (c.victims || 0), 0);
    if (victims >= 2) add('R9', 10, `жалобы пострадавших (${victims})`);
    const p = C().projects.find(x => Number(x.id) === pid);
    const young = new Set(chans.flatMap(c => (c.parts || []).filter(x => x.code === 'R10').map(x => x.text)));
    const h = p && p.domain && S.hostOf(p.domain), age = h && ctx.domainAge.get(h);
    if (age && (!at || age[1] <= at) && ((at || Date.now()) - age[0]) / DAY < 180) young.add(`домен ${h} моложе 180 дней`);
    if (young.size) add('R10', 5, [...young].join('; '));
    const score = Math.max(0, Math.min(100, parts.reduce((s, x) => s + x.pts, 0)));
    return { points: score, score: score / 100, level: levelOf(score, codes), parts, signCodes: codes, chIds, people, factors: parts.map(x => `${x.code} ${x.pts > 0 ? '+' : ''}${x.pts}: ${x.text}`) };
  });

  /* ================= динамика риска (ТЗ п. 4.4) ================= */
  const asParts = reasons => reasons.map(r => { const m = r.match(/^(\S+) ([+-]?\d+): (.*)$/); return m ? { code: m[1], pts: Number(m[2]), text: m[3] } : null; }).filter(Boolean);
  function riskAt(M, type, id, t) {
    if (type === 'channel') return S.channelRisk(M, id, t);
    if (type === 'person') { const r = S.personProfile(M, id, t); return { points: r.points, level: r.level, parts: asParts(r.reasons) }; }
    return projRisk(M, id, t);
  }
  /** Дни, когда что-то могло изменить риск: публикации с признаками, снимки, проверки реестров, состав проекта. */
  function moments(M, type, id) {
    const out = [];
    const msgs = type === 'person' ? M.bySender.get(id) || [] : type === 'channel' ? M.byChannel.get(id) || [] : projRisk(M, id, 0).chIds.flatMap(c => M.byChannel.get(c) || []);
    for (const m of msgs) if (m.d && (m.susp || m.service_action)) out.push(m.d);
    const chIds = type === 'channel' ? [id] : type === 'project' ? projRisk(M, id, 0).chIds : [];
    for (const c of chIds) for (const s of M.snapshots.get(c) || []) out.push(parseDate(s.captured_at));
    for (const r of C().registry_checks) if ((r.target_type === type && Number(r.target_id) === id) || (r.target_type === 'channel' && chIds.includes(Number(r.target_id)))) out.push(parseDate(r.checked_at));
    for (const l of C().project_links) if ((type === 'project' && Number(l.project_id) === id) || (l.target_type === type && Number(l.target_id) === id)) out.push(parseDate(l.created_at));
    if (type === 'person') for (const x of M.membersByPerson.get(id) || []) out.push(parseDate(x.first_seen));
    const days = [...new Set(out.filter(Boolean).map(d => { const x = new Date(d); x.setHours(23, 59, 59, 999); return Math.min(+x, Date.now()); }))].sort((a, b) => a - b);
    return days.slice(-120);
  }
  const timeline = cache((M, type, id) => {
    const steps = [];
    let prev = { points: 0, level: 'LOW', parts: [] };
    for (const t of moments(M, type, id)) {
      const cur = riskAt(M, type, id, t);
      if (cur.points === prev.points && cur.level === prev.level) continue;
      const was = new Map(prev.parts.map(x => [x.code, x])), now = new Map(cur.parts.map(x => [x.code, x]));
      const why = [];
      for (const [code, x] of now) {
        const d = x.pts - (was.get(code)?.pts || 0);
        if (d) why.push(`${d > 0 ? '+' : '−'}${Math.abs(d)} ${code}: ${x.text}`);
        else if (was.get(code).text !== x.text) why.push(`${code} уточнено: ${x.text}`);
      }
      for (const [code, x] of was) if (!now.has(code)) why.push(`−${Math.abs(x.pts)} ${code}: больше не выполняется (${x.text})`);
      steps.push({ t, points: cur.points, level: cur.level, from: prev.level, why });
      prev = cur;
    }
    return steps;
  });
  function chart(steps) {
    if (steps.length < 1) return '';
    const W = 640, H = 120, pad = 24, t0 = steps[0].t, t1 = Math.max(Date.now(), t0 + DAY);
    const x = t => pad + (W - 2 * pad) * (t - t0) / (t1 - t0), y = p => H - pad - (H - 2 * pad) * p / 100;
    let d = `M${x(t0)},${y(0)}`;
    for (const s of steps) d += ` L${x(s.t)},${y(steps.indexOf(s) ? steps[steps.indexOf(s) - 1].points : 0)} L${x(s.t)},${y(s.points)}`;
    d += ` L${x(t1)},${y(steps[steps.length - 1].points)}`;
    const line = (p, cls, label) => `<line x1="${pad}" x2="${W - pad}" y1="${y(p)}" y2="${y(p)}" class="${cls}"/><text x="${W - pad}" y="${y(p) - 3}" text-anchor="end" class="ax">${label}</text>`;
    return `<svg viewBox="0 0 ${W} ${H}" class="chart" role="img" aria-label="Баллы риска во времени">
      ${line(60, 'grid-danger', 'высокий от 60')}${line(30, 'grid-warn', 'средний от 30')}
      <path d="${d}" fill="none" stroke="var(--blue)" stroke-width="2"/>
      ${steps.map(s => `<circle cx="${x(s.t)}" cy="${y(s.points)}" r="3" fill="var(--${s.level === 'HIGH' ? 'danger' : s.level === 'MEDIUM' ? 'warning' : 'success'})"><title>${fmtDate(new Date(s.t))}: ${s.points}</title></circle>`).join('')}
      <text x="${pad}" y="${H - 6}" class="ax">${fmtDate(new Date(t0))}</text><text x="${W - pad}" y="${H - 6}" text-anchor="end" class="ax">сегодня</text></svg>`;
  }
  function timelineBlock(type, id, M) {
    if (!['channel', 'person', 'project'].includes(type)) return '';
    const steps = timeline(M, type, id);
    const list = [...steps].reverse();
    return `<div class="card section"><div class="card-head"><div><h2>Динамика риска</h2><div class="sub">Как менялся уровень и почему — пересчёт модели риска на каждую дату, когда появлялись новые данные (ТЗ п. 4.4)</div></div><span class="auto-note">${icon('info')}Автоматический вывод</span></div>
      <div class="card-body">${steps.length ? chart(steps) + `<ul class="risk-steps">${list.slice(0, 15).map(s => `<li><span class="small muted">${fmtDate(new Date(s.t))}</span>
        <div>${s.from !== s.level ? `<b>${esc(S.LEVEL_RU[s.from])} → ${esc(S.LEVEL_RU[s.level])}</b>` : esc(S.LEVEL_RU[s.level])} · ${num(s.points)} баллов
        <div class="small muted">${s.why.map(esc).join('<br>')}</div></div></li>`).join('')}</ul>` : '<p class="muted" style="margin:0">Риск не менялся: признаков пока не выявлено.</p>'}</div></div>`;
  }

  /* ================= похожие тексты и картинки (ТЗ п. 4.3) ================= */
  const fnv = s => { let h = 0x811c9dc5; for (let i = 0; i < s.length; i++) { h ^= s.charCodeAt(i); h = Math.imul(h, 16777619); } return h >>> 0; };
  const norm = t => t.toLowerCase().replace(/https?:\/\/\S+|t\.me\/\S+|@\w+/g, ' ').replace(/ё/g, 'е').replace(/\d+/g, '0').replace(/[^0-9a-zа-яәғқңөұүһі]+/gi, ' ').trim();
  const K = 24, BANDS = 8, ROWS = 3, SEEDS = Array.from({ length: K }, (_, i) => fnv('seed' + i));
  function shingles(text) {
    const w = norm(text).split(' ').filter(Boolean);
    if (w.length < 8) return null;
    const set = new Set();
    for (let i = 0; i + 5 <= w.length; i++) set.add(fnv(w.slice(i, i + 5).join(' ')));
    return set;
  }
  function jaccard(a, b) { let n = 0; for (const x of a) if (b.has(x)) n++; return n / (a.size + b.size - n); }
  const similar = cache(M => {
    const pool = M.content.filter(m => (m.text || '').length >= 80).sort((a, b) => (b.susp - a.susp) || (b.d - a.d)).slice(0, 5000);
    const sh = new Map(), buckets = new Map();
    for (const m of pool) {
      const s = shingles(m.text);
      if (!s) continue;
      sh.set(m.id, s);
      const sig = SEEDS.map(seed => { let mn = 0xffffffff; for (const x of s) { const v = Math.imul(x ^ seed, 0x9e3779b1) >>> 0; if (v < mn) mn = v; } return mn; });
      for (let b = 0; b < BANDS; b++) { const k = b + ':' + sig.slice(b * ROWS, b * ROWS + ROWS).join(','); if (!buckets.has(k)) buckets.set(k, []); buckets.get(k).push(m.id); }
    }
    const seen = new Set(), pairs = [];
    for (const ids of buckets.values()) {
      if (ids.length < 2) continue;
      const list = ids.slice(0, 40);
      for (let i = 0; i < list.length; i++) for (let j = i + 1; j < list.length; j++) {
        const a = M.messages.get(list[i]), b = M.messages.get(list[j]);
        if (a.channel_id === b.channel_id && (a.sender_person_id === b.sender_person_id)) continue;  // повтор в своём же чате — не связь
        const k = Math.min(a.id, b.id) + '|' + Math.max(a.id, b.id);
        if (seen.has(k)) continue;
        seen.add(k);
        const jv = jaccard(sh.get(a.id), sh.get(b.id));
        if (jv >= 0.5) pairs.push({ a: a.id, b: b.id, j: jv, kind: 'text' });
      }
    }
    // одинаковые картинки: один и тот же файл Telegram или одинаковый отпечаток скачанного файла
    const byImg = new Map();
    for (const m of M.content) {
      const k = m.extra?.media_saved?.sha256 || (m.extra?.photo_id ? 'p' + m.extra.photo_id : null);
      if (k) { if (!byImg.has(k)) byImg.set(k, []); byImg.get(k).push(m); }
    }
    for (const list of byImg.values()) {
      const one = [...new Map(list.map(m => [m.channel_id, m])).values()];
      for (let i = 0; i < one.length; i++) for (let j = i + 1; j < one.length; j++) pairs.push({ a: one[i].id, b: one[j].id, j: 1, kind: 'image' });
    }
    const byMsg = new Map(), chanPairs = new Map(), personPairs = new Map();
    const push = (map, k, v) => { if (!map.has(k)) map.set(k, []); map.get(k).push(v); };
    for (const p of pairs) {
      const a = M.messages.get(p.a), b = M.messages.get(p.b);
      push(byMsg, a.id, { id: b.id, j: p.j, kind: p.kind }); push(byMsg, b.id, { id: a.id, j: p.j, kind: p.kind });
      if (a.channel_id !== b.channel_id) {
        const [x, y] = a.channel_id < b.channel_id ? [a, b] : [b, a], k = x.channel_id + '|' + y.channel_id;
        if (!chanPairs.has(k)) chanPairs.set(k, { a: x.channel_id, b: y.channel_id, text: 0, image: 0, ex: [] });
        const e = chanPairs.get(k); e[p.kind]++; if (e.ex.length < 3) e.ex.push([x.id, y.id, p.j, p.kind]);
      }
      if (p.kind === 'text' && a.sender_person_id && b.sender_person_id && a.sender_person_id !== b.sender_person_id) {
        const [x, y] = [a.sender_person_id, b.sender_person_id].sort((u, v) => u - v), k = x + '|' + y;
        if (!personPairs.has(k)) personPairs.set(k, { a: x, b: y, n: 0, ex: [] });
        const e = personPairs.get(k); e.n++; if (e.ex.length < 3) e.ex.push([a.id, b.id, p.j]);
      }
    }
    return { pairs, byMsg, chanPairs, personPairs };
  });
  S.similar = M => similar(M);

  S.postHooks.push((M, m) => {
    const list = similar(M).byMsg.get(m.id);
    if (!list) return '';
    const other = [...new Map(list.map(x => M.messages.get(x.id)).filter(Boolean).filter(x => x.channel_id !== m.channel_id).map(x => [x.channel_id, x])).values()];
    const same = list.length - other.length;
    return `<div class="chips" style="margin:6px 0"><span class="chip warning">${icon('link')} похожий текст или картинка</span>${other.slice(0, 4).map(x => `<a class="chip" href="#source/${x.channel_id}">в «${esc(M.channels.get(x.channel_id)?.title || '')}»</a>`).join('')}${other.length > 4 ? `<span class="chip">ещё ${other.length - 4}</span>` : ''}${same > 0 ? `<span class="chip">в этом чате от других авторов: ${same}</span>` : ''}</div>`;
  });

  function quote(M, id) { const m = M.messages.get(id); return m ? `<a href="#source/${m.channel_id}">${esc(M.channels.get(m.channel_id)?.title || '')}</a> · ${fmtDate(m.d)}<div class="quote">${esc((m.text || '').slice(0, 220))}${(m.text || '').length > 220 ? '…' : ''}</div>` : ''; }
  function similarBlock(type, id, M) {
    if (type === 'channel') {
      const list = [...similar(M).chanPairs.values()].filter(x => x.a === id || x.b === id).sort((a, b) => (b.text + b.image) - (a.text + a.image));
      if (!list.length) return '';
      return `<div class="card section"><div class="card-head"><div><h2>Похожие публикации в других чатах</h2><div class="sub">Совпадающие тексты (сходство ≥50%) и одинаковые картинки — признак одной схемы или одних распространителей (ТЗ п. 4.3)</div></div></div>
        <div class="card-body">${list.slice(0, 8).map(x => { const o = x.a === id ? x.b : x.a; return `<div class="sim-pair"><b><a href="#source/${o}">${esc(M.channels.get(o)?.title || '')}</a></b>
          <span class="small muted"> · похожих текстов: ${num(x.text)}${x.image ? `, одинаковых картинок: ${num(x.image)}` : ''}</span>
          ${x.ex.slice(0, 1).map(([a, b, j, k]) => `<div class="small">${k === 'image' ? 'одинаковая картинка' : `сходство ${Math.round(j * 100)}%`}</div><div class="grid g-2">${[a, b].map(i => `<div>${quote(M, i)}</div>`).join('')}</div>`).join('')}</div>`; }).join('')}</div></div>`;
    }
    if (type === 'person') {
      const list = [...similar(M).personPairs.values()].filter(x => x.a === id || x.b === id).sort((a, b) => b.n - a.n);
      if (!list.length) return '';
      return `<div class="card section"><div class="card-head"><div><h2>Публикуют похожие тексты</h2><div class="sub">Другие участники с совпадающими текстами (ТЗ п. 4.3)</div></div></div>
        <div class="card-body"><ul class="list-plain">${list.slice(0, 10).map(x => { const o = x.a === id ? x.b : x.a; return `<li><a href="#participant/${o}">${esc(S.personName(M, o))}</a><span class="chip">${num(x.n)}</span></li>`; }).join('')}</ul></div></div>`;
    }
    return '';
  }

  /* ================= связанные проекты и группы каналов ================= */
  function footprint(M, pid) {
    const r = projRisk(M, pid, 0), p = C().projects.find(x => Number(x.id) === pid) || {};
    const idents = new Map(), people = new Set(), domains = new Set();
    for (const c of r.chIds) for (const i of M.identsByChannel.get(c) || []) { const x = M.identifiers.get(i); if (x && STRONG.includes(x.kind) && !S.isCommon(x)) idents.set(i, x); }
    for (const l of C().project_links) if (Number(l.project_id) === pid && l.target_type === 'identifier') { const x = M.identifiers.get(Number(l.target_id)); if (x) idents.set(x.id, x); }
    for (const c of r.chIds) for (const x of M.membersByChannel.get(c) || []) { const pp = M.persons.get(x.person_id); if (pp && (x.role !== 'member' || pp.suspCount > 0)) people.add(pp.id); }
    for (const l of C().project_links) if (Number(l.project_id) === pid && l.target_type === 'person') people.add(Number(l.target_id));
    if (p.domain) domains.add(S.hostOf(p.domain));
    for (const x of idents.values()) if (['domain', 'url'].includes(x.kind)) { const h = S.hostOf(x.value_normalized); if (h) domains.add(h); }
    return { chans: new Set(r.chIds), idents, people, domains };
  }
  const related = cache((M, pid) => {
    const me = footprint(M, pid), sim = similar(M).chanPairs, out = [];
    for (const q of C().projects) {
      const qid = Number(q.id);
      if (qid === pid) continue;
      const f = footprint(M, qid), why = [];
      let w = 0;
      const shCh = [...me.chans].filter(c => f.chans.has(c));
      if (shCh.length) { why.push(`общие каналы: ${shCh.map(c => M.channels.get(c)?.title).join(', ')}`); w += 5 * shCh.length; }
      const shI = [...me.idents.values()].filter(x => f.idents.has(x.id));
      if (shI.length) { why.push(`одинаковые реквизиты: ${shI.slice(0, 5).map(x => `${S.KINDS[x.kind] || x.kind} ${x.value_normalized}`).join(', ')}${shI.length > 5 ? '…' : ''}`); w += 4 * shI.length; }
      const shD = [...me.domains].filter(d => d && f.domains.has(d));
      if (shD.length) { why.push(`один сайт: ${shD.join(', ')}`); w += 5; }
      const shP = [...me.people].filter(x => f.people.has(x));
      if (shP.length) { why.push(`общие администраторы и распространители: ${shP.slice(0, 4).map(x => S.personName(M, x)).join(', ')}${shP.length > 4 ? '…' : ''}`); w += 3 * shP.length; }
      let t = 0, im = 0;
      for (const a of me.chans) for (const b of f.chans) { const e = sim.get(Math.min(a, b) + '|' + Math.max(a, b)); if (e && a !== b) { t += e.text; im += e.image; } }
      if (t) { why.push(`совпадающие тексты: ${t}`); w += Math.min(t, 10); }
      if (im) { why.push(`одинаковые картинки: ${im}`); w += Math.min(im * 2, 10); }
      if (why.length) out.push({ q, why, w });
    }
    return out.sort((a, b) => b.w - a.w);
  });
  function relatedBlock(type, id, M) {
    if (type !== 'project') return '';
    const list = related(M, id);
    return `<div class="card section"><div class="card-head"><div><h2>Связанные проекты</h2><div class="sub">Совпадения по реквизитам, доменам, телефонам, кошелькам, реферальным ссылкам, администраторам, текстам и картинкам (ТЗ п. 4.3)</div></div><span class="auto-note">${icon('info')}Автоматический вывод</span></div>
      <div class="card-body">${list.length ? `<ul class="list-plain">${list.map(x => `<li><span><a href="#project/${x.q.id}">${esc(x.q.name)}</a><div class="small muted">${x.why.map(esc).join('<br>')}</div></span><span class="chip ${x.w >= 10 ? 'danger' : 'warning'}">связь ${x.w >= 10 ? 'сильная' : 'слабая'}</span></li>`).join('')}</ul>`
        : '<p class="muted" style="margin:0">Совпадений с другими проектами не найдено.</p>'}</div></div>`;
  }
  /** Каналы вне проектов, связанные сильными совпадениями, — кандидаты в один проект. */
  const clusters = cache(M => {
    const inProject = new Set(C().project_links.filter(l => l.target_type === 'channel').map(l => Number(l.target_id)));
    const free = [...M.channels.values()].filter(c => !inProject.has(c.id) && c.suspCount > 0).map(c => c.id);
    const freeSet = new Set(free), parent = new Map(free.map(id => [id, id])), why = new Map();
    const find = x => { while (parent.get(x) !== x) { parent.set(x, parent.get(parent.get(x))); x = parent.get(x); } return x; };
    const join = (a, b, reason) => { if (!freeSet.has(a) || !freeSet.has(b) || a === b) return; parent.set(find(a), find(b)); const k = Math.min(a, b) + '|' + Math.max(a, b); if (!why.has(k)) why.set(k, new Set()); why.get(k).add(reason); };
    for (const [iid, occ] of M.occByIdent) {
      const x = M.identifiers.get(iid);
      if (!x || !STRONG.includes(x.kind) || S.isCommon(x)) continue;
      const cs = [...new Set(occ.map(o => o.channel_id || M.messages.get(o.message_id)?.channel_id).filter(Boolean))];
      for (let i = 1; i < cs.length; i++) join(cs[0], cs[i], `${S.KINDS[x.kind] || x.kind} ${x.value_normalized}`);
    }
    for (const e of similar(M).chanPairs.values()) join(e.a, e.b, e.text ? `похожие тексты (${e.text})` : `одинаковые картинки (${e.image})`);
    for (const [cid, mem] of M.membersByChannel) for (const x of mem) if (x.role !== 'member') for (const [cid2, mem2] of M.membersByChannel) if (cid2 > cid && mem2.some(y => y.person_id === x.person_id && y.role !== 'member')) join(cid, cid2, `общий администратор ${S.personName(M, x.person_id)}`);
    const groups = new Map();
    for (const id of free) { const r = find(id); if (!groups.has(r)) groups.set(r, []); groups.get(r).push(id); }
    return [...groups.values()].filter(g => g.length >= 2).map(g => ({ ids: g, why: [...new Set([...why].filter(([k]) => { const [a, b] = k.split('|').map(Number); return g.includes(a) && g.includes(b); }).flatMap(([, v]) => [...v]))] }));
  });
  const baseDossiers = S.pages.dossiers;
  S.pages.dossiers = (M, id, sub) => {
    const html = baseDossiers(M, id, sub);
    if ((sub || 'projects') !== 'projects') return html;
    const list = clusters(M);
    if (!list.length) return html;
    const card = `<div class="card section" style="margin-top:0"><div class="card-head"><div><h2>Возможно, одна схема</h2><div class="sub">Каналы вне проектов, связанные общими реквизитами, администраторами или одинаковыми текстами. Проверьте и объедините в проект.</div></div><span class="auto-note">${icon('info')}Автоматический вывод</span></div>
      <div class="card-body"><ul class="list-plain">${list.map(g => `<li><span>${g.ids.map(c => `<a href="#source/${c}">${esc(M.channels.get(c)?.title || '')}</a>`).join(', ')}
        <div class="small muted">${esc(g.why.slice(0, 5).join('; '))}${g.why.length > 5 ? '…' : ''}</div></span>
        <button class="btn sm" data-ins="cluster" data-ids="${g.ids.join(',')}">${icon('plus')} Создать проект</button></li>`).join('')}</ul></div></div>`;
    const i = html.indexOf('<div class="tabs">');
    return i < 0 ? html + card : html.slice(0, i) + card + html.slice(i);
  };

  /* ================= сайты проектов ================= */
  const snapsBy = () => { const m = new Map(); for (const s of C().site_snapshots) { if (!m.has(s.domain)) m.set(s.domain, []); m.get(s.domain).push(s); } return m; };  // уже по убыванию даты
  const ageDays = d => (d ? Math.floor((Date.now() - parseDate(d)) / DAY) : null);
  function domainsOf(type, id, M) {
    const out = new Set(), chIds = type === 'channel' ? [id] : type === 'project' ? projRisk(M, id, 0).chIds : [];
    for (const c of chIds) for (const i of M.identsByChannel.get(c) || []) { const x = M.identifiers.get(i); if (x && ['domain', 'url', 'referral_link'].includes(x.kind)) { const h = S.hostOf(x.value_normalized); if (h) out.add(h); } }
    if (type === 'project') { const p = C().projects.find(x => Number(x.id) === id); if (p?.domain) out.add(S.hostOf(p.domain)); }
    if (type === 'social') { const s = C().social_sources.find(x => Number(x.id) === id); if (s?.platform === 'website' && s.url) out.add(S.hostOf(s.url)); }
    return [...out].filter(Boolean);
  }
  const ageChip = s => { const a = ageDays(s?.domain_created); return a == null ? '<span class="chip">возраст неизвестен</span>' : `<span class="chip ${a < 180 ? 'danger' : ''}">${a < 180 ? 'молодой домен · ' : ''}${fmtDate(parseDate(s.domain_created))} (${num(a)} дн.)</span>`; };
  const statusChip = s => (s.error ? `<span class="chip warning" title="${esc(s.error)}">${esc(s.http_status ? 'ответ ' + s.http_status : 'нет ответа')}</span>` : `<span class="chip success">доступен</span>`);
  function sitesBlock(type, id, M) {
    const ds = domainsOf(type, id, M);
    if (!ds.length) return '';
    const by = snapsBy();
    return `<div class="card section"><div class="card-head"><div><h2>Сайты</h2><div class="sub">Снимки делает сборщик раз в ${12} ч: текст страницы, изменения, дата регистрации домена (R10 — моложе 180 дней)</div></div><a href="#sites">Все сайты →</a></div>
      <div class="table-wrap"><table><thead><tr><th>Домен</th><th>Заголовок</th><th>Домен зарегистрирован</th><th>Последний снимок</th><th>Изменений</th></tr></thead><tbody>
      ${ds.map(d => { const l = by.get(d) || [], s = l[0]; return `<tr class="click" data-href="#sites/${esc(d)}"><td class="mono">${esc(d)}</td><td>${s ? esc(s.title || '—') : '<span class="muted">ещё не снимался</span>'}</td>
        <td>${s ? ageChip(s) : '—'}</td><td>${s ? fmtDT(parseDate(s.captured_at)) + ' ' + statusChip(s) : '—'}</td><td class="num">${num(l.filter(x => x.changed).length)}</td></tr>`; }).join('')}</tbody></table></div></div>`;
  }
  function mentions(M, d) {
    const out = [];
    for (const p of C().projects) if (p.domain && S.hostOf(p.domain) === d) out.push(`<a class="chip info" href="#project/${p.id}">${esc(p.name)}</a>`);
    const ch = new Set();
    for (const x of M.identifiers.values()) if (['domain', 'url', 'referral_link'].includes(x.kind) && S.hostOf(x.value_normalized) === d) for (const o of M.occByIdent.get(x.id) || []) { const c = o.channel_id || M.messages.get(o.message_id)?.channel_id; if (c) ch.add(c); }
    for (const c of ch) out.push(`<a class="chip" href="#source/${c}">${esc(M.channels.get(c)?.title || '')}</a>`);
    return out.join('');
  }
  S.page('sites', 'Сайты проектов', (M, id, sub) => {
    const by = snapsBy();
    if (sub && by.has(sub)) {
      const l = by.get(sub), s = l[0];
      return `<div class="page-head"><div><div class="eyebrow">Сайт проекта</div><h1 class="mono">${esc(sub)}</h1>
          <p class="desc">${esc(s.title || '')} · регистратор: ${esc(s.registrar || 'неизвестен')}</p></div>
          <div class="toolbar">${ageChip(s)}<a class="btn sm" href="${esc(s.url || 'https://' + sub)}" target="_blank" rel="noopener noreferrer nofollow">${icon('external')} Открыть сайт</a></div></div>
        <div class="chips" style="margin-bottom:16px">${mentions(M, sub) || '<span class="muted small">Упоминаний в каналах и досье нет</span>'}</div>
        <div class="card"><div class="card-head"><div><h2>История снимков</h2><div class="sub">Сохраняется видимый текст главной страницы; изменения — по сравнению с предыдущим снимком</div></div></div>
          <div class="card-body"><ul class="timeline">${l.map(x => `<li><span class="small muted">${fmtDT(parseDate(x.captured_at))}</span><div>${statusChip(x)} ${x.changed ? '<span class="chip warning">изменился</span>' : ''} ${esc(x.title || '')}
            ${x.diff_summary ? `<div class="diff">${esc(x.diff_summary)}</div>` : ''}${x.error ? `<div class="small muted">${esc(x.error)}</div>` : ''}
            ${x.text_hash ? `<div><button class="btn sm ghost" data-ins="site-text" data-id="${x.id}">Показать сохранённый текст</button><div id="site-text-${x.id}"></div></div>` : ''}</div></li>`).join('')}</ul></div></div>`;
    }
    const rows = [...by.entries()].map(([d, l]) => ({ d, s: l[0], n: l.length, ch: l.filter(x => x.changed).length, age: ageDays(l[0].domain_created) }));
    return `<div class="page-head"><div><div class="eyebrow">Цифровые ресурсы</div><h1>Сайты проектов</h1>
        <p class="desc">Домены из публикаций с признаками и из досье. Сборщик раз в 12 часов сохраняет текст главной страницы, отмечает изменения и узнаёт дату регистрации домена.
        Снять сейчас: <span class="mono">py -3.11 tg.py sites --force</span>.</p></div></div>
      <div class="card">${rows.length ? S.sortTable('sites', [
        { key: 'd', label: 'Домен', html: r => `<a class="mono" href="#sites/${esc(r.d)}">${esc(r.d)}</a><div class="small muted">${esc(r.s.title || '')}</div>` },
        { key: 'age', label: 'Возраст домена', num: true, sort: r => (r.age == null ? 1e9 : r.age), html: r => ageChip(r.s) },
        { key: 'st', label: 'Состояние', sort: r => (r.s.error ? 1 : 0), html: r => statusChip(r.s) },
        { key: 'ch', label: 'Изменений', num: true, html: r => num(r.ch) },
        { key: 'n', label: 'Снимков', num: true, html: r => num(r.n) },
        { key: 'at', label: 'Последний снимок', sort: r => r.s.captured_at, html: r => fmtDT(parseDate(r.s.captured_at)) },
      ], rows, { sortKey: 'age', sortDir: 1, href: r => '#sites/' + r.d }) : '<div class="empty">Снимков ещё нет. Они появятся после запуска сборщика (collect или watch) или команды tg.py sites.</div>'}</div>`;
  });

  /* ================= выгрузка и события ================= */
  S.dossierBlocks.push(timelineBlock, relatedBlock, similarBlock, sitesBlock);
  S.docBlocks.push((type, id, M) => {
    let out = '';
    if (['channel', 'person', 'project'].includes(type)) {
      const st = [...timeline(M, type, id)].reverse();
      out += `<h2>Динамика риска</h2>${st.length ? `<table><tr><th>Дата</th><th>Уровень</th><th>Баллы</th><th>Причины изменения</th></tr>${st.map(s => `<tr><td>${fmtDate(new Date(s.t))}</td><td>${esc(S.LEVEL_RU[s.from])} → ${esc(S.LEVEL_RU[s.level])}</td><td>${s.points}</td><td>${s.why.map(esc).join('<br>')}</td></tr>`).join('')}</table>` : '<p>Риск не менялся.</p>'}`;
    }
    if (type === 'project') {
      const r = projRisk(M, id, 0), rel = related(M, id);
      out += `<h2>Профиль риска проекта</h2><ul>${r.factors.map(f => `<li>${esc(f)}</li>`).join('') || '<li>Факторов риска не выявлено</li>'}</ul>`;
      out += `<h2>Связанные проекты</h2>${rel.length ? `<ul>${rel.map(x => `<li>${esc(x.q.name)}: ${x.why.map(esc).join('; ')}</li>`).join('')}</ul>` : '<p>Не выявлено.</p>'}`;
    }
    const ds = domainsOf(type, id, M), by = snapsBy();
    if (ds.length) out += `<h2>Сайты</h2><table><tr><th>Домен</th><th>Заголовок</th><th>Зарегистрирован</th><th>Последний снимок</th><th>Изменений</th></tr>${ds.map(d => { const l = by.get(d) || [], s = l[0]; return `<tr><td>${esc(d)}</td><td>${esc(s?.title || '')}</td><td>${s?.domain_created ? fmtDate(parseDate(s.domain_created)) : '—'}</td><td>${s ? fmtDT(parseDate(s.captured_at)) : 'не снимался'}</td><td>${l.filter(x => x.changed).length}</td></tr>`; }).join('')}</table>`;
    return out;
  });

  document.addEventListener('click', async e => {
    const b = e.target.closest('[data-ins]');
    if (!b) return;
    if (b.dataset.ins === 'site-text') {
      const box = document.getElementById('site-text-' + b.dataset.id);
      try {
        const [row] = await S.rest('site_snapshots', `select=text&id=eq.${Number(b.dataset.id)}`);
        box.innerHTML = `<div class="diff">${esc((row && row.text) || 'текст пуст')}</div>`;
        b.remove();
      } catch (err) { toast('Не загрузилось: ' + err.message, true); }
    }
    if (b.dataset.ins === 'cluster') {
      const M = S.D.m, ids = b.dataset.ids.split(',').map(Number);
      const name = prompt('Название проекта', M.channels.get(ids[0])?.title || 'Новый проект');
      if (!name) return;
      const g = clusters(M).find(x => x.ids.join(',') === b.dataset.ids);
      let created;
      await S.control(async () => {
        created = (await S.write('POST', 'projects', { name, status: 'active', description: 'Создан из группы связанных каналов: ' + (g ? g.why.slice(0, 6).join('; ') : '') }))[0];
        for (const id of ids) await S.write('POST', 'project_links', { project_id: created.id, target_type: 'channel', target_id: id, note: 'автоматически найденная связь' });
      }, 'Проект создан');
      if (created) location.hash = '#project/' + created.id;
    }
  });

  Object.assign(S, { projectRisk, riskTimeline: (type, id) => timeline(S.D.m, type, id), relatedProjects: pid => related(S.D.m, Number(pid)), clusters: () => clusters(S.D.m), domainsOf });
})();
