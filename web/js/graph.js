/* Граф связей (ТЗ п. 2.2, 4.2, 4.3). Два вида:
   «Каналы» — каналы Telegram, страницы WhatsApp/Facebook и проекты; связи — общие участники и админы, общие реквизиты,
   пересылки, упоминания, состав проектов, ручные связи;
   «Участники» — люди; связи — ответы друг другу, упоминания, пересылки, общие реквизиты, соадминство, ручные связи.
   Холст и раскладка — свои (силовая модель), без библиотек. Связь можно нарисовать руками: «Связать» → два узла. */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num, icon, fmtDT, parseDate } = S;
  const C = () => S.D.ctrl;

  const pos = new Map();          // ключ узла → {x, y} — раскладка переживает обновление данных
  let G = null;                   // текущий граф: {nodes, edges, byKey}
  let autoFit = false, view = { x: 0, y: 0, k: 1 }, sel = null, hover = null, linkFrom = null, picking = false, raf = 0, alpha = 1, dragging = null;
  const opt = { mode: 'channels', q: '', minW: 1, ident: false, social: true, projects: true, admins: false, cross: true };

  const colors = () => {
    const cs = getComputedStyle(document.documentElement), v = n => cs.getPropertyValue(n).trim();
    return { bg: v('--g-bg'), edge: v('--g-edge'), hi: v('--g-accent'), text: v('--g-text'), dim: v('--g-text-dim'), channel: v('--g-tg'), telegram: v('--g-tg'),
      whatsapp: v('--g-wa'), person: v('--g-person'), project: v('--g-project'), identifier: v('--g-ident'), social: v('--g-social'), manual: v('--g-manual'),
      cross: v('--g-cross'), danger: v('--danger'), warning: v('--warning') };
  };

  /* ---------- построение графа из данных ---------- */
  function build(M) {
    const nodes = new Map(), edges = new Map();
    const node = (type, id, label, extra = {}) => {
      const key = type + ':' + id;
      if (!nodes.has(key)) nodes.set(key, { key, type, id, label, risk: 'LOW', deg: 0, w: 0, ...extra });
      return nodes.get(key);
    };
    const edge = (a, b, kind, why, w = 1) => {
      if (!a || !b || a.key === b.key) return;
      const key = a.key < b.key ? a.key + '|' + b.key : b.key + '|' + a.key;
      if (!edges.has(key)) edges.set(key, { key, a: a.key < b.key ? a : b, b: a.key < b.key ? b : a, w: 0, kinds: new Set(), why: new Map() });
      const e = edges.get(key);
      e.w += w; e.kinds.add(kind);
      if (why && (e.why.has(why) || e.why.size < 12)) e.why.set(why, (e.why.get(why) || 0) + 1);  // одинаковые основания — счётчиком
    };
    const chNode = c => node('channel', c.id, c.title, { plat: S.platOf(c), risk: c.manual?.risk_level || c.level, href: '#source/' + c.id,
      sub: S.isTg(c) ? `Telegram · ${c.username ? '@' + c.username : 'закрытый'}` : `WhatsApp · группа${c.participants_count ? ', участников ' + num(c.participants_count) : ''}` });
    const extNode = (plat, id, label, sub, href) => node('ext', plat + ':' + id, label, { plat, ext: true, sub, href });
    const persNode = p => node('person', p.id, S.personName(M, p.id), { risk: p.manual?.risk_level || p.level, sub: `${p.points} баллов · ${p.suspCount} с признаками`, href: '#participant/' + p.id });
    const socNode = s => node('social', s.id, s.name, { risk: s.risk_level || 'LOW', sub: S.PLATFORM[s.platform], href: '#social/' + s.id });
    const projNode = p => node('project', p.id, p.name, { risk: p.risk_level || 'MEDIUM', sub: 'проект', href: '#project/' + p.id });
    const identNode = i => node('identifier', i.id, i.value_normalized, { sub: S.KINDS[i.kind] || i.kind, href: '#identifier/' + i.id });
    const byTg = new Map([...M.channels.values()].map(c => [Number(c.tg_id), c]));
    const byUname = new Map([...M.channels.values()].filter(c => c.username).map(c => ['@' + c.username.toLowerCase(), c]));
    const personByTg = new Map([...M.persons.values()].map(p => [Number(p.tg_user_id), p]));
    const personByUname = new Map([...M.persons.values()].filter(p => p.username).map(p => ['@' + p.username.toLowerCase(), p]));

    if (opt.mode === 'channels') {
      for (const c of M.channels.values()) chNode(c);
      const chans = [...M.channels.values()];
      // общие участники и админы
      for (let i = 0; i < chans.length; i++) for (let j = i + 1; j < chans.length; j++) {
        const a = chans[i], b = chans[j];
        const ma = new Map((M.membersByChannel.get(a.id) || []).map(x => [x.person_id, x.role])), mb = M.membersByChannel.get(b.id) || [];
        const shared = mb.filter(x => ma.has(x.person_id));
        if (!shared.length) continue;
        const adm = shared.filter(x => x.role !== 'member' || ma.get(x.person_id) !== 'member');
        edge(chNode(a), chNode(b), 'members', `общие участники: ${shared.length}${adm.length ? `, из них админы: ${adm.map(x => S.personName(M, x.person_id)).slice(0, 4).join(', ')}` : ''}`, shared.length + adm.length * 5);
      }
      // общие реквизиты
      for (const [iid, occ] of M.occByIdent) {
        const cs = [...new Set(occ.map(o => o.channel_id).filter(Boolean))];
        const ident = M.identifiers.get(iid);
        if (S.isCommon(ident)) continue;  // Zoom, YouTube и подобное — не связь
        for (let i = 0; i < cs.length; i++) for (let j = i + 1; j < cs.length; j++) {
          edge(chNode(M.channels.get(cs[i])), chNode(M.channels.get(cs[j])), 'idents', `общий реквизит: ${ident?.value_normalized}`, 3);
        }
        if (opt.ident && cs.length) for (const cid of cs) edge(identNode(ident), chNode(M.channels.get(cid)), 'idents', 'упомянут в чате', 1);
      }
      // пересылки и упоминания других каналов
      for (const m of M.content) {
        const from = M.channels.get(m.channel_id);
        const src = m.extra?.fwd_channel_id && byTg.get(Number(m.extra.fwd_channel_id));
        if (src && src.id !== from.id) edge(chNode(from), chNode(src), 'forward', `пересылка из «${src.title}»`, 2);
      }
      for (const [iid, occ] of M.occByIdent) {
        const ident = M.identifiers.get(iid), target = ident && byUname.get(ident.value_normalized.toLowerCase());
        if (!target) continue;
        for (const o of occ) { const from = M.channels.get(o.channel_id); if (from && from.id !== target.id) edge(chNode(from), chNode(target), 'mention', `упоминание ${ident.value_normalized} в «${from.title}»`, 2); }
      }
      // одинаковые тексты и картинки (ТЗ п. 4.3) — js/insight.js
      if (S.similar) for (const x of S.similar(M).chanPairs.values()) {
        edge(chNode(M.channels.get(x.a)), chNode(M.channels.get(x.b)), 'similar', `${x.text ? `похожие тексты: ${x.text}` : ''}${x.text && x.image ? ', ' : ''}${x.image ? `одинаковые картинки: ${x.image}` : ''}`, 3 + Math.min(x.text + x.image, 10));
      }
      // ссылки на другие чаты: Telegram ↔ WhatsApp (переход аудитории) и внутри площадки — по найденным в сообщениях ссылкам
      if (opt.cross) {
        const qByTarget = new Map((C().chat_queue || []).map(r => [String(r.target).toLowerCase(), r]));
        const QST = { new: 'ждёт решения', approved: 'одобрен к вступлению', joining: 'вступаю', joined: 'вступил', requested: 'заявка отправлена', failed: 'не удалось вступить', rejected: 'отклонён' };
        const link = (from, to, label) => {
          if (!from || !to || from.key === to.key) return;
          const cross = from.plat && to.plat && from.plat !== to.plat;
          edge(from, to, cross ? 'cross' : 'link', `${cross ? 'переход ' + PLAT[from.plat] + ' → ' + PLAT[to.plat] : 'ссылка'}: ${label} в «${from.label}»`, cross ? 5 : 2);
        };
        for (const j of M.joinQueue || []) {  // t.me-ссылки, найденные в сообщениях любого чата (в том числе WhatsApp)
          const src = M.channels.get(Number(j.source_channel_id));
          if (!src) continue;
          const t = String(j.target), q = qByTarget.get(t.toLowerCase());
          const target = (t.startsWith('@') && byUname.get(t.toLowerCase())) || (q && q.channel_tg_id && byTg.get(Number(q.channel_tg_id)));
          link(chNode(src), target ? chNode(target) : extNode('telegram', t.toLowerCase(), q?.title || (t.startsWith('+') ? 'Закрытый чат Telegram' : t),
            `Telegram · ${t.startsWith('+') ? 'приглашение ' + t : t} · ${q ? QST[q.status] || q.status : 'ссылка найдена'}, пока не собирается`, '#queue'), 't.me/' + t.replace(/^@/, ''));
        }
        const links = new Map((C().wa_links || []).map(r => [r.code, r]));
        const waByJid = new Map([...M.channels.values()].filter(c => !S.isTg(c) && c.extra?.jid).map(c => [c.extra.jid, c]));
        const seen = new Set();
        const waLink = (cid, code) => {
          const src = M.channels.get(Number(cid)), k = cid + ':' + code;
          if (!src || seen.has(k)) return;
          seen.add(k);
          const r = links.get(code), target = r && r.jid && waByJid.get(r.jid);
          if (target && target.id === src.id) return;  // группа ссылается сама на себя (приглашение в описании)
          link(chNode(src), target ? chNode(target) : extNode('whatsapp', (r && r.jid) || code, (r && r.title) || 'Группа WhatsApp',
            `WhatsApp · ${r && r.participants ? 'участников ' + num(r.participants) + ' · ' : ''}${r && r.error ? 'ссылка недействительна' : r ? 'найдена по ссылке, не собирается' : 'ссылка ещё не распознана'}`, '#whatsapp'),
          'chat.whatsapp.com/' + code.slice(0, 6) + '…');
        };
        const INV = /chat\.whatsapp\.com\/(?:invite\/)?([A-Za-z0-9]{12,40})/i;
        for (const [iid, occ] of M.occByIdent) {
          const m = (M.identifiers.get(iid)?.value_normalized || '').match(INV);
          if (m) for (const o of occ) waLink(o.channel_id, m[1]);
        }
        for (const c of M.channels.values()) for (const m of (c.description || '').matchAll(new RegExp(INV.source, 'gi'))) waLink(c.id, m[1]);
      }
      if (opt.social) for (const s of C().social_sources) socNode(s);
      if (opt.projects) for (const p of C().projects) {
        const pn = projNode(p);
        for (const l of C().project_links.filter(x => Number(x.project_id) === Number(p.id))) {
          const t = l.target_type === 'channel' ? M.channels.get(Number(l.target_id)) && chNode(M.channels.get(Number(l.target_id)))
            : l.target_type === 'social' && opt.social ? (s => s && socNode(s))(C().social_sources.find(x => Number(x.id) === Number(l.target_id))) : null;
          if (t) edge(pn, t, 'project', `в проекте «${p.name}»${l.note ? ': ' + l.note : ''}`, 4);
        }
      }
    } else {
      // участники: только те, кто проявил себя (есть признаки, админ) или участвует в связях
      const keep = p => p.suspCount > 0 || p.adminGroups > 0;
      const msgByKey = new Map(M.content.map(m => [m.channel_id + ':' + m.tg_message_id, m]));
      for (const m of M.content) {
        const a = m.sender_person_id && M.persons.get(m.sender_person_id);
        if (!a) continue;
        if (m.reply_to_msg_id) {
          const r = msgByKey.get(m.channel_id + ':' + m.reply_to_msg_id), b = r && r.sender_person_id && M.persons.get(r.sender_person_id);
          if (b && b.id !== a.id && (keep(a) || keep(b))) edge(persNode(a), persNode(b), 'reply', `ответ в «${M.channels.get(m.channel_id)?.title}»`, 1);
        }
        for (const uid of m.extra?.mention_ids || []) {
          const b = personByTg.get(Number(uid));
          if (b && b.id !== a.id) edge(persNode(a), persNode(b), 'mention', 'упоминание в сообщении', 2);
        }
        const fwdP = m.extra?.fwd_user_id && personByTg.get(Number(m.extra.fwd_user_id));
        if (fwdP && fwdP.id !== a.id) edge(persNode(a), persNode(fwdP), 'forward', 'пересылает его сообщения', 2);
      }
      // @упоминания по тексту и общие реквизиты
      for (const [iid, occ] of M.occByIdent) {
        const ident = M.identifiers.get(iid);
        const senders = [...new Set(occ.map(o => M.messages.get(o.message_id)?.sender_person_id).filter(Boolean))].map(id => M.persons.get(id)).filter(Boolean);
        const target = ident && personByUname.get(ident.value_normalized.toLowerCase());
        if (target) for (const a of senders) if (a.id !== target.id) edge(persNode(a), persNode(target), 'mention', `упоминает ${ident.value_normalized}`, 2);
        if (['referral_link', 'referral_code', 'wallet', 'phone', 'card', 'url', 'domain', 'bot'].includes(ident?.kind) && !S.isCommon(ident)) {
          for (let i = 0; i < senders.length; i++) for (let j = i + 1; j < senders.length; j++) edge(persNode(senders[i]), persNode(senders[j]), 'idents', `оба публикуют ${ident.value_normalized}`, 4);
          if (opt.ident) for (const a of senders) edge(identNode(ident), persNode(a), 'idents', 'публикует', 1);
        }
      }
      if (S.similar) for (const x of S.similar(M).personPairs.values()) {
        const a = M.persons.get(x.a), b = M.persons.get(x.b);
        if (a && b) edge(persNode(a), persNode(b), 'similar', `публикуют похожие тексты: ${x.n}`, 3 + Math.min(x.n, 8));
      }
      // соадмины одного чата
      for (const [cid, mem] of M.membersByChannel) {
        const adm = mem.filter(x => x.role !== 'member').map(x => M.persons.get(x.person_id)).filter(p => p && !p.is_bot);
        for (let i = 0; i < adm.length; i++) for (let j = i + 1; j < adm.length; j++) edge(persNode(adm[i]), persNode(adm[j]), 'coadmin', `соадмины «${M.channels.get(cid)?.title}»`, 3);
        if (opt.admins) { const c = M.channels.get(cid); for (const p of adm) edge(chNode(c), persNode(p), 'admin', 'администратор', 2); }
      }
      if (opt.projects) for (const p of C().projects) for (const l of C().project_links.filter(x => Number(x.project_id) === Number(p.id) && x.target_type === 'person')) {
        const pp = M.persons.get(Number(l.target_id));
        if (pp) edge(projNode(p), persNode(pp), 'project', `в проекте «${p.name}»`, 4);
      }
    }
    // ручные связи — в любом виде, если оба конца есть или подходят к виду
    for (const g of C().graph_edges) {
      const mk = (t, id) => {
        id = Number(id);
        if (t === 'channel' && M.channels.has(id)) return chNode(M.channels.get(id));
        if (t === 'person' && M.persons.has(id)) return persNode(M.persons.get(id));
        if (t === 'social') { const s = C().social_sources.find(x => Number(x.id) === id); return s && socNode(s); }
        if (t === 'project') { const p = C().projects.find(x => Number(x.id) === id); return p && projNode(p); }
        if (t === 'identifier' && M.identifiers.has(id)) return identNode(M.identifiers.get(id));
        return null;
      };
      const fits = t => (opt.mode === 'channels' ? ['channel', 'social', 'project', 'identifier'] : ['person', 'project', 'identifier', 'channel']).includes(t);
      if (!fits(g.src_type) || !fits(g.dst_type)) continue;
      const a = mk(g.src_type, g.src_id), b = mk(g.dst_type, g.dst_id);
      if (a && b) { edge(a, b, 'manual', `вручную: ${g.label || 'связь'}${g.comment ? ' — ' + g.comment : ''} (${g.created_by || ''})`, 6); edges.get(a.key < b.key ? a.key + '|' + b.key : b.key + '|' + a.key).manual = g; }
    }
    const list = [...edges.values()].filter(e => e.w >= opt.minW || e.kinds.has('manual'));
    for (const e of list) { e.a.deg++; e.b.deg++; e.a.w += e.w; e.b.w += e.w; }
    // в виде «Участники» одиночек не показываем — граф про связи
    const ns = [...nodes.values()].filter(n => n.deg > 0 || opt.mode === 'channels');
    return { nodes: ns, edges: list.filter(e => ns.includes(e.a) && ns.includes(e.b)), byKey: new Map(ns.map(n => [n.key, n])) };
  }

  /* ---------- раскладка: отталкивание, пружины, притяжение к центру ---------- */
  function layoutInit(W, H) {
    for (const n of G.nodes) {
      const p = pos.get(n.key);
      if (p) { n.x = p.x; n.y = p.y; } else { const a = Math.random() * Math.PI * 2, r = 80 + Math.random() * Math.min(W, H) * 0.35; n.x = Math.cos(a) * r; n.y = Math.sin(a) * r; }
      n.vx = 0; n.vy = 0;
      n.r = 4 + Math.min(12, Math.sqrt(n.deg) * 2) + (n.type === 'project' ? 3 : 0) + (n.type === 'channel' ? 2 : 0);
    }
    alpha = G.nodes.some(n => !pos.has(n.key)) ? 1 : 0.15;
    autoFit = alpha === 1;
  }
  function tick() {
    const ns = G.nodes, n = ns.length;
    for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) {
      const a = ns[i], b = ns[j];
      let dx = b.x - a.x, dy = b.y - a.y, d2 = dx * dx + dy * dy || 0.01;
      if (d2 > 250000) continue;
      const f = (2600 / d2) * alpha, d = Math.sqrt(d2);
      dx /= d; dy /= d;
      a.vx -= dx * f; a.vy -= dy * f; b.vx += dx * f; b.vy += dy * f;
    }
    for (const e of G.edges) {
      const a = e.a, b = e.b, dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1;
      const len = 55 + (a.r + b.r) * 1.5, k = 0.015 * Math.min(2.5, 1 + Math.log(e.w)) * alpha, f = (d - len) * k;
      a.vx += (dx / d) * f; a.vy += (dy / d) * f; b.vx -= (dx / d) * f; b.vy -= (dy / d) * f;
    }
    for (const a of ns) {
      if (a === dragging) continue;
      a.vx -= a.x * 0.004 * alpha; a.vy -= a.y * 0.004 * alpha;
      a.vx *= 0.82; a.vy *= 0.82;
      a.x += a.vx; a.y += a.vy;
      pos.set(a.key, { x: a.x, y: a.y });
    }
    alpha = Math.max(0, alpha * 0.985 - 0.0005);
  }

  /* ---------- отрисовка: тёмный холст, мягкие переходы, подсветка соседей, подписи по мере приближения ---------- */
  const PLAT = { telegram: 'Telegram', whatsapp: 'WhatsApp' };
  const lerp = (a, b, t) => a + (b - a) * t;
  const fillOf = (n, col) => (n.type === 'channel' || n.type === 'ext' ? col[n.plat] || col.channel : col[n.type] || col.identifier);
  function draw(cv) {
    const ctx = cv.getContext('2d'), dpr = window.devicePixelRatio || 1, W = cv.clientWidth, H = cv.clientHeight, col = colors();
    if (cv.width !== W * dpr) { cv.width = W * dpr; cv.height = H * dpr; }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = col.bg; ctx.fillRect(0, 0, W, H);
    view.k = lerp(view.k, view.tk || view.k, 0.25);  // плавный масштаб
    ctx.translate(W / 2 + view.x, H / 2 + view.y); ctx.scale(view.k, view.k);
    const focus = hover || sel, t = performance.now() / 1000;
    const near = new Set();
    if (focus) { near.add(focus.key); for (const e of G.edges) if (e.a === focus || e.b === focus) { near.add(e.a.key); near.add(e.b.key); } }
    const q = opt.q.trim().toLowerCase();
    let moving = false;
    // связи
    for (const e of G.edges) {
      const on = focus && (e.a === focus || e.b === focus), cross = e.kinds.has('cross');
      const target = focus ? (on ? 1 : 0.08) : q ? 0.2 : cross ? 0.95 : 0.55;
      e.f = lerp(e.f ?? target, target, 0.18); if (Math.abs(e.f - target) > 0.01) moving = true;
      ctx.globalAlpha = e.f;
      const lw = (on || cross ? 1.6 : 1) * Math.min(2.6, 0.8 + Math.log(e.w + 1) * 0.35) / view.k;
      if (cross) {  // переход между площадками: цвет от одной площадки к другой
        const g = ctx.createLinearGradient(e.a.x, e.a.y, e.b.x, e.b.y);
        g.addColorStop(0, fillOf(e.a, col)); g.addColorStop(1, fillOf(e.b, col));
        ctx.strokeStyle = on ? col.hi : g;
      } else ctx.strokeStyle = e.kinds.has('manual') ? col.manual : on ? col.hi : col.edge;
      ctx.lineWidth = lw;
      ctx.setLineDash(e.kinds.has('manual') ? [5 / view.k, 4 / view.k] : e.kinds.has('link') || (e.b.ext || e.a.ext) ? [2 / view.k, 3 / view.k] : []);
      ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
      if (cross && e.f > 0.3) {  // бегущая точка: направление перехода
        const p = (t * 0.35 + (e.a.x + e.b.y) * 0.001) % 1;
        ctx.setLineDash([]); ctx.fillStyle = col.cross; ctx.globalAlpha = e.f;
        ctx.beginPath(); ctx.arc(lerp(e.a.x, e.b.x, p), lerp(e.a.y, e.b.y, p), 2.6 / Math.sqrt(view.k), 0, Math.PI * 2); ctx.fill();
        moving = true;
      }
    }
    ctx.setLineDash([]);
    // узлы
    for (const n of G.nodes) {
      const match = q && n.label.toLowerCase().includes(q);
      const target = focus ? (near.has(n.key) ? 1 : 0.14) : q ? (match ? 1 : 0.2) : 1;
      n.f = lerp(n.f ?? target, target, 0.18);
      const grow = n === focus ? 1.35 : match ? 1.2 : 1;
      n.g = lerp(n.g ?? 1, grow, 0.2);
      if (Math.abs(n.f - target) > 0.01 || Math.abs(n.g - grow) > 0.01) moving = true;
      const r = n.r * n.g, fill = fillOf(n, col);
      ctx.globalAlpha = n.f;
      if (n === focus || match) { ctx.shadowColor = fill; ctx.shadowBlur = 18; }
      if (n.ext) {  // найден по ссылке, но не собирается — кольцо
        ctx.strokeStyle = fill; ctx.lineWidth = 2 / view.k; ctx.fillStyle = col.bg;
        ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      } else {
        ctx.fillStyle = fill; ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, Math.PI * 2); ctx.fill();
      }
      ctx.shadowBlur = 0;
      if (n.risk === 'HIGH' || n.risk === 'MEDIUM') {  // уровень риска — тонкое кольцо вокруг узла
        ctx.strokeStyle = n.risk === 'HIGH' ? col.danger : col.warning; ctx.lineWidth = 1.6 / view.k;
        ctx.beginPath(); ctx.arc(n.x, n.y, r + 3 / view.k + 1, 0, Math.PI * 2); ctx.stroke();
      }
      if (n === sel || n === linkFrom) { ctx.strokeStyle = n === linkFrom ? col.manual : col.text; ctx.lineWidth = 1.5 / view.k; ctx.beginPath(); ctx.arc(n.x, n.y, r + 6 / view.k + 1, 0, Math.PI * 2); ctx.stroke(); }
      // подписи: у соседей фокуса и найденных — всегда, у остальных — проявляются при приближении
      const zoomA = Math.max(0, Math.min(1, (view.k * (n.r + 4) - 9) / 7));
      const la = focus ? (near.has(n.key) ? 1 : 0) : match ? 1 : zoomA;
      if (la * n.f > 0.03) {
        ctx.globalAlpha = la * n.f;
        ctx.font = `${n === focus ? 600 : 400} ${12 / view.k}px Inter, system-ui, sans-serif`;
        ctx.fillStyle = n === focus ? col.text : col.dim; ctx.textAlign = 'center'; ctx.textBaseline = 'top';
        ctx.fillText(n.label.length > 34 ? n.label.slice(0, 33) + '…' : n.label, n.x, n.y + r + 5 / view.k);
      }
    }
    ctx.globalAlpha = 1;
    return moving || Math.abs(view.k - (view.tk || view.k)) > 0.001;
  }

  function loop(cv) {
    cancelAnimationFrame(raf);
    const step = () => {
      if (!document.body.contains(cv)) return;  // ушли со страницы
      if (alpha > 0.002 || dragging) for (let i = 0; i < 2; i++) tick();
      if (autoFit && alpha < 0.08) { autoFit = false; fit(); }  // раскладка устоялась — показать весь граф
      draw(cv);
      raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
  }

  /* ---------- взаимодействие ---------- */
  function at(cv, ev) {
    const r = cv.getBoundingClientRect();
    const x = (ev.clientX - r.left - r.width / 2 - view.x) / view.k, y = (ev.clientY - r.top - r.height / 2 - view.y) / view.k;
    let best = null, bd = Infinity;
    for (const n of G.nodes) { const d = Math.hypot(n.x - x, n.y - y); if (d < n.r * (n.g || 1) + 5 / view.k && d < bd) { best = n; bd = d; } }
    return { node: best, x, y };
  }
  // окно слушаем один раз; холст пересоздаётся при каждой отрисовке страницы
  let cvCur = null, pan = null, moved = false, winBound = false;
  function bind(cv) {
    cvCur = cv;
    cv.addEventListener('mousedown', ev => {
      const h = at(cv, ev); moved = false; autoFit = false;
      if (h.node) { dragging = h.node; alpha = Math.max(alpha, 0.3); } else pan = { x: ev.clientX - view.x, y: ev.clientY - view.y };
    });
    cv.addEventListener('wheel', ev => {
      ev.preventDefault();
      const r = cv.getBoundingClientRect(), k0 = view.tk || view.k, k = Math.min(5, Math.max(0.15, k0 * (ev.deltaY < 0 ? 1.15 : 0.87)));
      const mx = ev.clientX - r.left - r.width / 2, my = ev.clientY - r.top - r.height / 2;
      view.x = mx - ((mx - view.x) / k0) * k; view.y = my - ((my - view.y) / k0) * k; view.k = k0; view.tk = k;
    }, { passive: false });
    cv.addEventListener('mouseleave', () => { hover = null; });
    if (winBound) return;
    winBound = true;
    window.addEventListener('mousemove', ev => {
      const c = cvCur;
      if (!c || !document.body.contains(c)) return;
      if (dragging) { const h = at(c, ev); dragging.x = h.x; dragging.y = h.y; dragging.vx = dragging.vy = 0; moved = true; return; }
      if (pan) { view.x = ev.clientX - pan.x; view.y = ev.clientY - pan.y; moved = true; return; }
      if (ev.target !== c) return;
      const h = at(c, ev);
      if (h.node !== hover) { hover = h.node; c.style.cursor = hover ? 'pointer' : 'grab'; }
    });
    window.addEventListener('mouseup', ev => {
      const c = cvCur;
      if (!c || !document.body.contains(c)) return;
      const wasDrag = dragging; dragging = null; pan = null;
      if (wasDrag) pos.set(wasDrag.key, { x: wasDrag.x, y: wasDrag.y });
      if (moved || ev.target !== c) return;
      const h = at(c, ev);
      if (linkFrom && h.node && h.node !== linkFrom) { const a = linkFrom; linkFrom = null; openManual(a, h.node); S.render(); return; }
      if (picking && h.node) { picking = false; linkFrom = h.node; S.render(); return; }
      sel = h.node || null; panel();
    });
  }

  const TYPE_RU = { channel: 'Канал или группа', person: 'Участник', project: 'Проект', social: 'Страница соцсети', identifier: 'Реквизит', ext: 'Найден по ссылке (не собирается)' };
  const KIND_RU = { members: 'общие участники', idents: 'общие реквизиты', forward: 'пересылки', mention: 'упоминания', project: 'проект', manual: 'вручную',
    reply: 'ответы', coadmin: 'соадмины', admin: 'админ', similar: 'похожие тексты и картинки', cross: 'переход между площадками', link: 'ссылка на чат' };
  function panel() {
    const el = document.getElementById('g-panel');
    if (!el) return;
    if (!sel) {
      const nCross = G.edges.filter(e => e.kinds.has('cross')).length;
      el.innerHTML = `<h3>Как читать граф</h3><ul class="reasons small"><li>Размер узла — сколько у него связей.</li><li>Кольцо вокруг узла: красное — высокий риск, жёлтое — средний.</li>
        <li><b>Переход Telegram ↔ WhatsApp</b> — цветная линия с бегущей точкой: в чате одной площадки найдена ссылка на чат другой (точка бежит от чата со ссылкой).</li>
        <li>Пустое кольцо — чат найден по ссылке, но пока не собирается. Мелкий пунктир — ссылка на чат той же площадки, крупный — связь, проведённая сотрудником.</li>
        <li>Наведите на узел — подсветятся соседи; щёлкните — подробности. Колесо — масштаб (подписи проявляются при приближении), фон и узлы можно перетаскивать.</li></ul>
        ${nCross ? `<div class="hint-box small">Переходов между площадками: <b>${nCross}</b></div>` : ''}
        <h3>Цвета</h3><div class="g-legend">
          <span><i class="g-dot tg"></i>Telegram — канал или группа</span><span><i class="g-dot wa"></i>WhatsApp — группа</span>
          <span><i class="g-dot ext"></i>Найден по ссылке, не собирается</span><span><i class="g-line cross"></i>Переход между площадками</span>
          ${['person', 'social', 'project', 'identifier'].map(t => `<span><i class="g-dot ${t}"></i>${TYPE_RU[t]}</span>`).join('')}</div>`;
      return;
    }
    const es = G.edges.filter(e => e.a === sel || e.b === sel).sort((a, b) => b.w - a.w);
    el.innerHTML = `<div class="eyebrow">${esc(TYPE_RU[sel.type])}</div><h3 style="margin:2px 0 4px">${esc(sel.label)}</h3>
      <div class="small muted">${esc(sel.sub || '')}</div>
      <div class="chips" style="margin:10px 0">${sel.risk !== 'LOW' ? S.riskBadge(sel.risk) : ''}<span class="chip">связей: ${es.length}</span></div>
      <div class="toolbar"><a class="btn sm primary" href="${sel.href}">${icon(sel.ext ? 'external' : 'dossiers')} ${sel.ext ? (sel.plat === 'whatsapp' ? 'Раздел WhatsApp' : 'Очередь сбора') : 'Досье'}</a>${sel.ext ? '' : `<button class="btn sm" data-g="link-start">${icon('link')} Связать с…</button>`}</div>
      <h3>Связи</h3><ul class="g-links">${es.map(e => { const o = e.a === sel ? e.b : e.a; return `<li><a href="#" data-g="focus" data-key="${esc(o.key)}">${esc(o.label)}</a>
        <span class="small muted">${[...e.kinds].map(k => KIND_RU[k] || k).join(', ')} · вес ${e.w}</span>
        <div class="small">${[...e.why].map(([t, n]) => esc(t) + (n > 1 ? ` <span class="muted">× ${n}</span>` : '')).join('<br>')}</div>
        ${e.manual && S.D.role === 'admin' ? `<button class="btn sm ghost" data-g="del-edge" data-id="${e.manual.id}">${icon('trash')} удалить ручную связь</button>` : ''}</li>`; }).join('') || '<li class="muted">Связей нет</li>'}</ul>`;
  }

  function openManual(a, b) {
    S.modal('Новая связь', `<p class="full" style="margin:0"><b>${esc(a.label)}</b> ↔ <b>${esc(b.label)}</b></p>
      <label class="field">Тип связи<input type="text" name="label" list="g-labels" required placeholder="например: общий администратор">
      <datalist id="g-labels">${['общий администратор', 'один владелец', 'общие реквизиты', 'реклама друг друга', 'один проект', 'родственники', 'общий телефон', 'переход аудитории'].map(x => `<option value="${x}">`).join('')}</datalist></label>
      ${S.area('comment', 'Основание: откуда известно, ссылки на источники', '', 3)}`, 'g-edge', { a: a.key, b: b.key });
  }

  /* ---------- страница ---------- */
  S.page('graph', 'Граф связей', (M, id, sub) => {
    opt.mode = sub === 'people' ? 'people' : 'channels';
    G = build(M);
    const ch = opt.mode === 'channels';
    return `
      <div class="page-head"><div><div class="eyebrow">Анализ коммуникаций и связей</div><h1>Граф связей</h1>
        <p class="desc">${ch ? 'Каналы и группы Telegram и WhatsApp, страницы соцсетей и проекты. Связь — общие участники и администраторы, общие реквизиты, пересылки, упоминания, ссылки с одной площадки на другую, состав проекта.'
          : 'Участники с признаками и администраторы. Связь — ответы друг другу, упоминания, пересылки, общие реквизиты, соадминство.'} Связи, проведённые сотрудником, — пунктиром.</p></div>
        <div class="toolbar"><button class="btn ${linkFrom ? 'primary' : ''}" data-g="link-mode">${icon('link')} ${linkFrom ? 'Выберите второй узел…' : picking ? 'Выберите первый узел…' : 'Связать вручную'}</button></div></div>
      <div class="tabs"><a href="#graph/channels" class="${ch ? 'on' : ''}">Каналы ↔ каналы</a><a href="#graph/people" class="${!ch ? 'on' : ''}">Участники ↔ участники</a></div>
      <div class="g-wrap">
        <div class="g-main">
          <div class="g-tools">
            <input type="search" data-g-opt="q" value="${esc(opt.q)}" placeholder="Найти узел…">
            <label>Связь от<select data-g-opt="minW">${[1, 2, 3, 5, 10].map(v => `<option value="${v}" ${opt.minW === v ? 'selected' : ''}>${v}</option>`).join('')}</select></label>
            <label><input type="checkbox" data-g-opt="ident" ${opt.ident ? 'checked' : ''}> реквизиты</label>
            ${ch ? `<label><input type="checkbox" data-g-opt="social" ${opt.social ? 'checked' : ''}> соцсети</label>` : `<label><input type="checkbox" data-g-opt="admins" ${opt.admins ? 'checked' : ''}> их чаты</label>`}
            <label><input type="checkbox" data-g-opt="projects" ${opt.projects ? 'checked' : ''}> проекты</label>
            ${ch ? `<label><input type="checkbox" data-g-opt="cross" ${opt.cross ? 'checked' : ''}> ссылки и переходы TG ↔ WA</label>` : ''}
            <span class="small muted">${num(G.nodes.length)} узлов · ${num(G.edges.length)} связей</span>
            <button class="btn sm ghost" data-g="fit" title="Показать всё">⤢</button>
          </div>
          <canvas id="g-canvas" aria-label="Граф связей"></canvas>
          ${linkFrom ? `<div class="g-hint">Связь от «${esc(linkFrom.label)}»: щёлкните второй узел. <button class="btn sm" data-g="link-cancel">Отмена</button></div>` : ''}
        </div>
        <aside class="g-panel" id="g-panel"></aside>
      </div>`;
  });

  S.graphState = () => ({ G, view, sel, linkFrom });  // для отладки и проверки

  S.afterRender.push(r => {
    if (r.name !== 'graph') return;
    const cv = document.getElementById('g-canvas');
    if (!cv) return;
    if (sel && !G.byKey.has(sel.key)) sel = null; else if (sel) sel = G.byKey.get(sel.key);
    layoutInit(cv.clientWidth, cv.clientHeight);
    bind(cv); panel(); loop(cv);
  });

  function fit() {
    const cv = document.getElementById('g-canvas');
    if (!cv || !G.nodes.length) return;
    const xs = G.nodes.map(n => n.x), ys = G.nodes.map(n => n.y);
    const w = Math.max(...xs) - Math.min(...xs) + 80, h = Math.max(...ys) - Math.min(...ys) + 80;
    view.k = view.tk = Math.min(2, Math.max(0.2, Math.min(cv.clientWidth / w, cv.clientHeight / h)));
    view.x = -((Math.max(...xs) + Math.min(...xs)) / 2) * view.k; view.y = -((Math.max(...ys) + Math.min(...ys)) / 2) * view.k;
  }

  document.addEventListener('click', e => {
    const b = e.target.closest('[data-g]');
    if (!b) return;
    const a = b.dataset.g;
    if (a === 'link-start') { linkFrom = sel; S.render(); }
    if (a === 'link-mode') { if (linkFrom || picking) { linkFrom = null; picking = false; } else if (sel) linkFrom = sel; else { picking = true; S.toast('Щёлкните узел, от которого провести связь, затем — второй'); } S.render(); }
    if (a === 'link-cancel') { linkFrom = null; picking = false; S.render(); }
    if (a === 'fit') fit();
    if (a === 'focus') { e.preventDefault(); sel = G.byKey.get(b.dataset.key) || null; if (sel) { view.x = -sel.x * view.k; view.y = -sel.y * view.k; } panel(); }
    if (a === 'del-edge' && confirm('Удалить ручную связь?')) S.control(() => S.write('DELETE', 'graph_edges', undefined, 'id=eq.' + b.dataset.id), 'Связь удалена');
  });
  document.addEventListener('input', e => {
    const k = e.target.dataset && e.target.dataset.gOpt;
    if (!k) return;
    if (k === 'q') { opt.q = e.target.value; const hit = opt.q && G.nodes.find(n => n.label.toLowerCase().includes(opt.q.toLowerCase())); if (hit) { view.x = -hit.x * view.k; view.y = -hit.y * view.k; } return; }
    opt[k] = e.target.type === 'checkbox' ? e.target.checked : Number(e.target.value);
    S.render();
  });
  document.addEventListener('submit', async e => {
    const f = e.target;
    if (!(f.dataset && f.dataset.dzForm === 'g-edge')) return;
    e.preventDefault(); e.stopImmediatePropagation();
    const d = Object.fromEntries(new FormData(f));
    const [at_, ai] = f.dataset.a.split(':'), [bt, bi] = f.dataset.b.split(':');
    const ok = await S.control(() => S.write('POST', 'graph_edges', { src_type: at_, src_id: Number(ai), dst_type: bt, dst_id: Number(bi), label: d.label.trim(), comment: d.comment.trim() || null }), 'Связь добавлена');
    if (ok) f.closest('.modal-back')?.remove();
  }, true);
})();
