/*
 * СЕРПІН — сайт. Чистый JS без сборки: данные напрямую из Supabase (REST API, схема serpin_tg).
 *
 * Вход — Supabase Auth (e-mail и пароль). Читать данные могут только учётные записи из serpin_tg.web_access —
 * это проверяет сама БД (правила RLS), а не этот код. Выдать доступ: py -3.11 tg.py web-user <email>.
 *
 * Все баллы считаются здесь же, скриптом, по модели риска из CLAUDE.md (части A и B). Все выводы — «Автоматический вывод».
 */
(function () {
  'use strict';

  const CFG = Object.assign({ supabaseUrl: '', anonKey: '', schema: 'serpin_tg', refreshSeconds: 60 }, window.SERPIN_CONFIG || {});
  const BASE = (CFG.supabaseUrl || '').replace(/\/+$/, '');
  const TABLES = ['channels', 'persons', 'memberships', 'messages', 'identifiers', 'identifier_occurrences', 'join_queue', 'channel_snapshots'];
  // таблицы управления (пишет сайт и сборщик) — небольшие, перечитываются целиком
  const CONTROL = {
    chat_queue: 'order=created_at.desc', chat_settings: 'order=channel_id', reviews: 'order=created_at.desc', worker_state: 'order=key',
    wa_chats: 'order=title',  // группы аккаунта WhatsApp: сборщик присылает список, admin выбирает до 3
    wa_login: 'order=key', wa_commands: 'order=id.desc&limit=50',
    ai_commands: 'order=id.desc&limit=20',  // кнопка «Отправить на анализ»: выполняет сборщик
    osint_runs: 'order=id.desc&limit=200', osint_findings: 'order=id',  // сведения о компаниях из интернета (пока — локальный сайт)
    login_qr: 'order=key', wa_links: 'order=code',  // QR входа в Telegram (видит admin); ссылки-приглашения WhatsApp для графа  // вход по QR (видит admin) и команды сборщику WhatsApp
    projects: 'order=id', project_links: 'order=id', dossier_edits: 'order=target_id', media: 'order=id', graph_edges: 'order=id',
    registry_checks: 'order=checked_at.desc', social_sources: 'order=id', social_posts: 'order=id',
    alerts: 'order=created_at.desc&limit=1000',
    // снимки сайтов без полного текста (текст подгружается по кнопке)
    site_snapshots: 'select=id,domain,url,captured_at,http_status,title,text_hash,changed,diff_summary,domain_created,registrar,error&order=captured_at.desc&limit=3000',
    audit_log: 'order=at.desc&limit=2000',  // журнал — последние записи; полный — в БД
  };
  const PAGE = 1000; // столько строк Supabase отдаёт за один запрос

  // логотип SERPYN вектором: цвет берёт у текста, поэтому виден и на светлой, и на тёмной теме
  const LOGO = '<svg class="logo" viewBox="0 0 953 156" role="img" aria-label="SERPYN" fill="currentColor" fill-rule="evenodd"><path d="M0 26.5V78L26 104H0V130L26 156H131L157 129.5V78L131 52H157V26L131 0H26ZM130.5 26V52H54L79 78H26.5V26ZM26.5 130V104H103L78 78H130.5V130Z"/><path d="M239 30.8L233 33L228 35.7L223.3 40L220.6 44L218.7 50L218.7 55L220.8 61L224 65.1L228 68.4L237 73.1L250 77.4L269 81.9L282 85.6L287 87.5L293 90.6L297 94.3L299.5 98L300.2 102L299.4 107L296 112L293 114.4L289 116.4L278 119.2L268 120.2L256 120.2L240 118.3L229 115.2L220 110.8L219.4 112L219.6 121L234 125.3L251 127.5L275 127.4L286 125.4L295 122.3L299 120.1L303 116.8L306.3 113L308.3 109L309.3 104L309.2 99L307.3 93L304.1 89L297 83.5L286 78.6L276 75.5L251 69.2L242 66.3L238 64.5L234 62.2L229.5 58L227.9 54L227.8 51L228.9 47L232 43L237 39.7L243 37.6L256 35.8L271 35.8L284 37.7L291 39.5L301 43.5L301.1 34L289 30.8L276 28.6L263 28.1L249 28.7ZM348.2 30L348 125L349 126L429 125.9L429.5 124L429.5 119L429 117.8L359 117.7L358 117.5L357.6 116L357.6 81L358 79.5L424 79.3L424.8 78L424.7 72L424 71.1L358 70.8L357.6 69L357.6 41L358 38.2L427 37.9L428 37.8L428.4 37L428.3 30L427 29.6L349 29.6ZM468.4 30L468.2 124L468.2 125L469 125.9L476 126L477 125L477 87L477.5 85L524 84.6L526.4 87L555 125.3L556 126L565.1 126L565.8 125L565.1 124L534.2 84L536 83L542 81.3L548 78.2L553.3 73L556.3 67L557.4 62L557.4 52L555.2 45L551 39.2L548 36.6L543 33.9L537 31.8L531 30.6L517 29.6L469 29.6ZM599.5 33L599.5 124L600 126L607 126L608.4 125L608.4 91L609 89.2L652 89L664 88.4L670 87.3L677 85.2L684 81.4L688.4 77L691.3 72L693.2 66L693.5 63L693.4 54L692.3 49L690 44L688 41.2L684 37.4L680 34.9L671 31.6L657 29.7L600 29.6ZM718.3 30L762.8 85L763.2 87L763.2 125L764 125.9L771 126L771.9 125L771.8 88L772.2 85L816.8 30L814 29.6L807 29.6L806.5 30L768 77.4L766.7 77L729 30.5L728 29.7L719 29.6ZM850.2 31L850.2 124L851 126L858 126L858.8 125L859 42.2L861 43.3L942 125.3L945 126.1L952 125.7L952.4 122L952.3 30L947 29.6L943.7 30L943.6 111L943 114.1L861 30.8L859 29.6L851 29.6ZM506 37.9L526 38.5L534 39.7L540 41.7L543 43.6L546.3 47L548.2 52L548.5 61L547.2 66L545.3 69L541 72.4L532 75.3L522 76.4L478 76.5L477 76L477 39L477.8 38ZM650 37.9L663 38.6L673 40.7L678.8 44L682.3 48L684.3 54L684.4 64L683.3 68L680.3 73L675 77.4L670 79.2L664 80.4L609 80.6L608.4 80L608.4 39L609 38Z"/></svg>';

  /* ================= справочники ================= */
  const SUSPICIOUS = ['invest_call', 'recruit_call', 'reward_claim', 'referral', 'victim_complaint'];
  const CLASSES = {
    invest_call: 'Призыв вложить средства',
    recruit_call: 'Вербовка участников',
    reward_claim: 'Заявления о выплатах за приглашённых',
    referral: 'Реферальные ссылки и коды',
    victim_complaint: 'Жалобы пострадавших',
    neutral: 'Без признаков',
  };
  const SIGNS = {
    S1: ['Гарантированная или чрезмерно высокая доходность', true], S2: ['Доход «без риска»', false],
    S3: ['Выплаты за привлечение новых участников', true], S4: ['Многоуровневая реферальная система', true],
    S5: ['Нет достоверной информации о реальном бизнесе', false], S6: ['«Пассивный доход», «быстрый заработок»', false],
    S7: ['Призывы срочно вложить', false], S8: ['Ограничение времени на решение', false],
    S9: ['Акцент на привлечении вместо продукта', false], S10: ['Сокрытие юрлица, лицензии, регулятора', false],
  };
  const KINDS = {
    domain: 'Домен', url: 'Ссылка', wallet: 'Криптокошелёк', phone: 'Телефон', card: 'Банковская карта',
    referral_link: 'Реферальная ссылка', referral_code: 'Реферальный код', bot: 'Telegram-бот', tg_username: 'Telegram-аккаунт',
    email: 'E-mail', company_name: 'Организация', bin: 'БИН',
  };
  const STATUS = { pending: 'ждёт фильтра', skipped: 'отсеян фильтром', queued: 'в очереди AI', done: 'проверен AI' };
  // справочники БД (public.categories, public.tags): категория и теги ставятся скриптом сборщика
  const CATEGORIES = {
    PYRAMID: 'Финансовая пирамида', PONZI: 'Схема Понци', MLM_SCAM: 'Сетевой маркетинг (скам)', CRYPTO_PYRAMID: 'Крипто-пирамида',
    INVESTMENT_SCAM: 'Инвестиционное мошенничество', HIGH_YIELD: 'Обещание высокой доходности', REFERRAL_SCHEME: 'Реферальная схема',
  };
  const TAGS = {
    guaranteed_return: 'Гарантированный возврат', passive_income: 'Пассивный доход', referral_bonus: 'Реферальный бонус',
    pressure_tactics: 'Давление (ограниченное время)', no_license: 'Без лицензии', crypto_payment: 'Крипто-платёж',
    fake_state_benefit: 'Фейк гос. выплата', downline: 'Нижняя линия', upline: 'Верхняя линия', first_line: 'Первая линия',
    structure: 'Структура / Матрица', binary_tree: 'Бинарное дерево', team_building: 'Командостроение', personal_volume: 'Личный объём (PV)',
    group_volume: 'Групповой объём (GV)', early_investor: 'Ранний инвестор', entry_fee: 'Взнос за вход', invite_link: 'Пригласительная ссылка',
    ref_link: 'Партнёрская ссылка',
  };
  const Q_STATUS = {
    new: ['ждёт решения', 'warning'], approved: ['одобрен, в очереди', 'info'], joining: ['вступает…', 'cyan'], joined: ['вступил, собирается', 'success'],
    requested: ['заявка отправлена', 'cyan'], failed: ['ошибка', 'danger'], rejected: ['отклонён', ''],
  };
  const PRIORITY = { 1: 'Высокий', 2: 'Обычный', 3: 'Низкий' };
  const VERDICT = { confirm: ['Верно', 'success'], refute: ['Ошибка', 'danger'], unsure: ['Не уверен', 'warning'] };
  const ASPECT = { ai: 'Вывод AI по сообщению', parse: 'Качество сбора источника', profile: 'Профиль участника' };
  const LEVEL_RU = { HIGH: 'Высокий', MEDIUM: 'Средний', LOW: 'Низкий' };
  const ROLE_RU = { admin: 'администратор', creator: 'создатель', member: 'участник' };
  const TYPE_RU = { channel: 'канал', supergroup: 'группа', group: 'группа', private: 'личный' };

  /* ================= утилиты ================= */
  const $ = (sel, root = document) => root.querySelector(sel);
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const num = n => (n == null ? '—' : Number(n).toLocaleString('ru-RU'));
  const pct = x => Math.round((x || 0) * 100) + '%';
  const parseDate = v => (v ? new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(v) ? v : v + 'Z') : null); // в БД время UTC без пояса
  const fmtDate = d => (d ? d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric' }) : '—');
  const fmtDT = d => (d ? d.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—');
  const dayKey = d => d.toISOString().slice(0, 10);
  const json = v => { if (typeof v !== 'string') return v; try { return JSON.parse(v); } catch { return null; } };
  const level = s => (s >= 0.75 ? 'HIGH' : s >= 0.5 ? 'MEDIUM' : 'LOW');
  const riskBadge = (lvl, txt) => `<span class="risk ${lvl}">${esc(LEVEL_RU[lvl])}${txt != null ? ' ' + esc(txt) : ''}</span>`;
  const bar = (v, lvl) => `<div class="bar ${lvl || ''}"><i style="width:${Math.max(2, Math.min(100, v * 100))}%"></i></div>`;
  const signOrder = c => Number(String(c).slice(1)) || 99;
  const store = {
    get(k) { try { return sessionStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { v == null ? sessionStorage.removeItem(k) : sessionStorage.setItem(k, v); } catch { /* приватный режим */ } },
  };

  const local = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { v == null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { /* приватный режим или нет места */ } },
  };

  const ICONS = {
    overview: '<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>',
    monitoring: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    sources: '<path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1.5"/>',
    participants: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7"/><path d="M18 14a6 6 0 0 1 3.5 6"/>',
    identifiers: '<rect x="3" y="6" width="18" height="13" rx="2"/><path d="M3 10h18"/><path d="M7 15h4"/>',
    links: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    account: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
    logout: '<path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3"/><path d="M10 17l5-5-5-5"/><path d="M15 12H3"/>',
    external: '<path d="M14 4h6v6"/><path d="M20 4l-9 9"/><path d="M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"/>',
    play: '<path d="M7 4.5v15l12-7.5z"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 4v7h-7"/>',
    menu: '<path d="M4 7h16M4 12h16M4 17h16"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    download: '<path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M5 20h14"/>',
    check: '<path d="M20 6L9 17l-5-5"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    queue: '<path d="M4 6h11M4 12h11M4 18h7"/><path d="M18 14v6M15 17h6"/>',
    quality: '<path d="M12 3l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.4 6.8 19.1l1-5.8L3.5 9.2l5.9-.9z"/>',
    pause: '<rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/>',
    ai: '<path d="M12 3l1.9 4.9L19 9.5l-5.1 1.6L12 16l-1.9-4.9L5 9.5l5.1-1.6z"/><path d="M19 15l.8 2.1 2.2.9-2.2.9-.8 2.1-.8-2.1-2.2-.9 2.2-.9z"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="M10.9 12.1L20 3"/><path d="M17 6l3 3"/><path d="M14.5 8.5l2 2"/>',
    analytics: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    whatsapp: '<path d="M4 20l1.3-4A8 8 0 1 1 8.4 19z"/><path d="M9 9.5c.3 1.6 2 3.8 4.5 4.5l1-1.2 1.8.8c-.2 1.2-1.2 2-2.4 1.9C10.8 15.2 8.5 12.9 8 10c-.1-1.2.7-2.2 1.9-2.4l.8 1.8z"/>',
    facebook: '<path d="M14 8h3V4h-3a4 4 0 0 0-4 4v3H7v4h3v6h4v-6h3l1-4h-4V8a0 0 0 0 1 0 0z"/>',
    graph: '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="7" r="2.5"/><circle cx="12" cy="18" r="2.5"/><path d="M8.3 7l7.4.5M7.2 8.2l3.8 7.7M16.8 9.2l-3.6 6.6"/>',
    dossiers: '<path d="M4 4h6l2 2h8v14H4z"/><path d="M8 12h8M8 16h5"/>',
    audit: '<path d="M9 4h6v3H9z"/><path d="M7 5H5v16h14V5h-2"/><path d="M8 12l2.5 2.5L16 9"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    moon: '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
    trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
    image: '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/>',
    link: '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4"/>',
    alerts: '<path d="M6 16V11a6 6 0 0 1 12 0v5l2 2H4z"/><path d="M10 21h4"/>',
    priority: '<path d="M5 21V4h11l-2 4 2 4H5"/>',
    registries: '<path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
    sites: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18"/>',
    upload: '<path d="M12 16V4M7 9l5-5 5 5M4 20h16"/>',
  };
  const icon = n => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n] || ''}</svg>`;

  function toast(text, err) {
    let box = document.querySelector('.toasts');
    if (!box) { box = document.createElement('div'); box.className = 'toasts'; document.body.appendChild(box); }
    const el = document.createElement('div');
    el.className = 'toast' + (err ? ' err' : '');
    el.textContent = text;
    box.appendChild(el);  // столбиком, не друг на друге
    setTimeout(() => el.remove(), err ? 7000 : 3500);
  }

  /* ================= тема ================= */
  // светлая — официальная; тёмная — спокойная, как в Obsidian (меньше режет глаза). Выбор хранится в браузере.
  const theme = () => (local.get('serpin.theme') || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
  const applyTheme = () => { document.documentElement.dataset.theme = theme(); };

  /* ================= вход (Supabase Auth) ================= */
  const SESSION_KEY = 'serpin.session';
  let session = json(store.get(SESSION_KEY));

  async function authRequest(path, body, token) {
    let res;
    try {
      res = await fetch(BASE + '/auth/v1' + path, {
        method: 'POST',
        headers: { apikey: CFG.anonKey, 'Content-Type': 'application/json', ...(token ? { Authorization: 'Bearer ' + token } : {}) },
        body: JSON.stringify(body || {}),
      });
    } catch {
      throw new NetworkError('Нет связи с базой данных. Проверьте интернет; если он работает — проект Supabase, возможно, приостановлен: администратору нужно открыть supabase.com и нажать «Restore project».');
    }
    if (res.status >= 500) throw new NetworkError('База данных временно не отвечает. Попробуйте через минуту.');
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const m = data.error_description || data.msg || data.message || res.statusText;
      throw new Error(/invalid login credentials/i.test(m) ? 'Неверный e-mail или пароль' : m);
    }
    return data;
  }
  function saveSession(d) {
    session = { access_token: d.access_token, refresh_token: d.refresh_token, expires_at: Date.now() + (d.expires_in || 3600) * 1000, email: d.user?.email || session?.email };
    store.set(SESSION_KEY, JSON.stringify(session));
  }
  async function signIn(email, password) { saveSession(await authRequest('/token?grant_type=password', { email, password })); }
  async function token() {
    if (!session) throw new AuthError();
    if (Date.now() > session.expires_at - 60000) {
      try { saveSession(await authRequest('/token?grant_type=refresh_token', { refresh_token: session.refresh_token })); }
      catch (e) { if (e instanceof NetworkError) throw e; signOutLocal(); throw new AuthError(); }  // обрыв сети — не выход из системы
    }
    return session.access_token;
  }
  function signOutLocal() { session = null; store.set(SESSION_KEY, null); }
  async function signOut() {
    try { if (session) await fetch(BASE + '/auth/v1/logout', { method: 'POST', headers: { apikey: CFG.anonKey, Authorization: 'Bearer ' + session.access_token } }); } catch { /* сеть */ }
    signOutLocal(); D.reset(); location.hash = '#login'; render();
  }
  async function changePassword(password) {
    const res = await fetch(BASE + '/auth/v1/user', { method: 'PUT', headers: { apikey: CFG.anonKey, Authorization: 'Bearer ' + await token(), 'Content-Type': 'application/json' }, body: JSON.stringify({ password }) });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.msg || data.message || data.error_description || 'Не удалось сменить пароль');
  }
  class NetworkError extends Error {}
  class AuthError extends Error { constructor() { super('Требуется вход'); } }

  /* ================= REST (PostgREST) ================= */
  async function rest(table, query) {
    const rows = [];
    for (let from = 0; ; from += PAGE) {
      // сеть до Supabase бывает нестабильной: сбой соединения или 5xx/429 — повтор с паузой, до 3 попыток
      let res, data;
      for (let attempt = 1; ; attempt++) {
        try {
          res = await fetch(`${BASE}/rest/v1/${table}?${query}`, {
            headers: {
              apikey: CFG.anonKey, Authorization: 'Bearer ' + await token(), 'Accept-Profile': CFG.schema,
              'Range-Unit': 'items', Range: `${from}-${from + PAGE - 1}`,
            },
          });
          if ((res.status >= 500 || res.status === 429) && attempt < 3) throw new Error('HTTP ' + res.status);
          data = await res.json().catch(() => null);
          break;
        } catch (e) {
          if (e instanceof AuthError) throw e;
          if (attempt >= 3) throw new Error(`Нет связи с базой (${table}): ${e.message}. Проверьте интернет и нажмите «Повторить».`);
          await new Promise(r => setTimeout(r, 1000 * attempt));
        }
      }
      if (res.status === 401) { signOutLocal(); throw new AuthError(); }
      if (res.status === 416) return rows;  // запрошено больше строк, чем есть
      if (!res.ok) {
        const m = (data && (data.message || data.hint)) || res.statusText || 'HTTP ' + res.status;
        if (res.status >= 500 || res.status === 429) throw new NetworkError(`Нет связи с базой (${table}): ${m}. Нажмите «Повторить».`);
        if (data && data.code === 'PGRST106') throw new Error(`Схема ${CFG.schema} не открыта для API. Supabase → Project Settings → Data API → Exposed schemas: добавьте ${CFG.schema}.`);
        throw Object.assign(new Error(m), { code: data && data.code });
      }
      rows.push(...data);
      if (data.length < PAGE) return rows;
    }
  }

  /** Запись в таблицы управления. Права проверяет БД (роль admin/analyst), автор записи ставится по сессии. */
  async function restWrite(method, table, body, filter = '') {
    const auth = await token();
    const res = await fetch(`${BASE}/rest/v1/${table}${filter ? '?' + filter : ''}`, {
      method,
      headers: {
        apikey: CFG.anonKey, Authorization: 'Bearer ' + auth, 'Content-Profile': CFG.schema, 'Accept-Profile': CFG.schema,
        'Content-Type': 'application/json',
        Prefer: 'return=representation' + (filter.includes('on_conflict') ? ',resolution=merge-duplicates' : ''),  // вставка-или-обновление
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    }).catch(() => { throw new NetworkError('Нет связи с базой данных: изменение не сохранено.'); });
    if ([502, 503, 504, 540].includes(res.status) || (res.status >= 520 && res.status < 531)) throw new NetworkError('База данных временно не отвечает: изменение не сохранено.');
    if (res.status === 401) { signOutLocal(); throw new AuthError(); }
    const data = await res.json().catch(() => null);
    if (!res.ok) {
      if (data && data.code === '23505') throw new Error({ chat_queue: 'Такой чат уже есть в очереди', ai_commands: 'Анализ уже идёт — дождитесь его окончания' }[table] || 'Такая запись уже есть');
      if (data && data.code === '42501') throw new Error('Недостаточно прав для этого действия');
      throw new Error((data && (data.message || data.hint)) || res.statusText);
    }
    if ((method === 'PATCH' || method === 'DELETE') && Array.isArray(data) && !data.length) throw new Error('Недостаточно прав для этого действия');
    return data;
  }

  /* ================= тестовый режим ================= */
  // Пока режим включён, всё, что сайт записывает (очередь, приоритеты, оценки, досье, проекты, связи графа, реестры,
  // соцсети, медиа), работает как обычно, но хранится только в этом браузере (localStorage) и в БД не уходит.
  // Правила ролей повторены здесь так же, как в БД: удалять и управлять очередью может только admin.
  const TEST_KEY = 'serpin.testmode', SANDBOX_KEY = 'serpin.sandbox.v2';
  const testMode = () => local.get(TEST_KEY) === 'on';   // по умолчанию выключен: работа с БД
  const emptySandbox = () => ({ ins: {}, patch: {}, del: {}, seq: 0 });
  let sandbox = Object.assign(emptySandbox(), json(local.get(SANDBOX_KEY)) || {});
  const saveSandbox = () => local.set(SANDBOX_KEY, JSON.stringify(sandbox));
  // ключ строки: обычно id; у таблиц с составным ключом — свои поля (для вставки-или-обновления)
  const KEYS = { chat_settings: ['channel_id'], dossier_edits: ['target_type', 'target_id'], wa_chats: ['jid'] };
  const rowKey = (table, r) => (KEYS[table] || ['id']).map(k => r[k]).join(':');
  const ADMIN_ONLY = { chat_queue: ['PATCH'], chat_settings: ['POST', 'PATCH'], registry_entries: ['POST'], wa_chats: ['PATCH'], ai_commands: ['POST'] };

  function checkWrite(method, table, body, filter) {
    const admin = D.role === 'admin';
    if ((method === 'DELETE' || (ADMIN_ONLY[table] || []).includes(method)) && !admin) throw new Error('Недостаточно прав для этого действия');
    const id = filterId(filter);
    if (table === 'wa_chats' && method === 'PATCH' && body.selected && D.ctrl.wa_chats.filter(r => r.selected && r.jid !== id).length >= 3)
      throw new Error('Можно выбрать не больше 3 чатов WhatsApp: сначала снимите выбор с другого');
    if (method === 'POST' && table === 'chat_queue' && D.ctrl.chat_queue.some(r => r.target === body.target)) throw new Error('Такой чат уже есть в очереди');
  }
  const filterId = filter => filter && decodeURIComponent((filter.match(/(?:^|&)(?:id|jid)=eq\.([^&]+)/) || [])[1] || '') || undefined;

  /** Изменение — в слой поверх серверных таблиц. mark — пометка строки (_test | _wait), newId — временный id. */
  function layerWrite(layer, method, table, body, filter, { now, who, mark, newId }) {
    const admin = D.role === 'admin', id = filterId(filter);
    const ins = (layer.ins[table] = layer.ins[table] || []);
    let row = null;
    if (method === 'POST') {
      row = { ...body, ...mark };
      if (!KEYS[table]) row.id = newId;
      Object.assign(row, { created_at: now, created_by: who, updated_at: now, updated_by: who, checked_at: now, checked_by: who });
      if (table === 'chat_queue') Object.assign(row, { status: admin && body.status === 'approved' ? 'approved' : 'new', source: 'manual', requested_by: who, attempts: 0 });
      if (table === 'reviews') row.reviewer = who;
      const k = rowKey(table, row);
      const i = ins.findIndex(r => rowKey(table, r) === k);
      if (i >= 0) ins[i] = row; else ins.unshift(row);
      if (KEYS[table]) (layer.patch[table] = layer.patch[table] || {})[k] = { ...body, updated_at: now, updated_by: who, ...mark };
    } else if (method === 'PATCH') {
      (layer.patch[table] = layer.patch[table] || {})[id] = { ...((layer.patch[table] || {})[id] || {}), ...body, updated_at: now, updated_by: who, decided_by: who, ...mark };
    } else if (method === 'DELETE') {
      (layer.del[table] = layer.del[table] || []).push(id);
    }
    return row ? [row] : [];
  }

  function sandboxWrite(method, table, body, filter) {
    checkWrite(method, table, body, filter);
    const out = layerWrite(sandbox, method, table, body, filter, { now: new Date().toISOString(), who: (session?.email || '') + ' (тест)', mark: { _test: true }, newId: -(++sandbox.seq) });
    saveSandbox();
    D.ctrl = applySandbox(D.serverCtrl);
    return out;
  }

  /* ================= изменения, не дошедшие до базы ================= */
  // Нет связи с базой → изменение сохраняется в этом браузере (localStorage), сразу видно на экране с пометкой «ждёт отправки»
  // и уходит само, когда связь вернётся. Очередь общая для вкладок; отправляется только под той учётной записью, что её создала.
  const WAIT_KEY = 'serpin.waiting.v1';
  // не откладываются: команды сборщику и выбор групп (через час они уже не к месту), файлы и массовые загрузки
  const DEFERRABLE = new Set(['projects', 'project_links', 'dossier_edits', 'graph_edges', 'registry_checks', 'social_sources', 'social_posts', 'alerts', 'reviews', 'chat_queue', 'chat_settings']);
  const allWaiting = () => json(local.get(WAIT_KEY)) || [];
  const waiting = () => allWaiting().filter(x => x.email === session?.email);
  function saveWaiting(list) {
    const s = list.length ? JSON.stringify(list) : null;
    local.set(WAIT_KEY, s);
    if (local.get(WAIT_KEY) !== s) throw new Error('Нет связи с базой, и браузер не дал сохранить изменение (приватный режим или нет места). Не закрывайте форму.');
  }
  // временный id: 16 цифр со знаком минус — в тексте очереди не спутать ни с каким настоящим
  let tempLast = 0;
  const tempId = () => -(tempLast = Math.max(tempLast + 1, Date.now() * 1000 + Math.floor(Math.random() * 1000)));
  const usesTemp = (body, filter, list) => { const s = JSON.stringify(body || null) + (filter || ''); return list.some(x => x.tempId && s.includes(String(x.tempId))); };

  function defer(method, table, body, filter) {
    checkWrite(method, table, body, filter);
    const list = allWaiting();
    if (method === 'DELETE' && Number(filterId(filter)) < -1e15) {  // ещё не отправленное просто убираем из очереди вместе со ссылками на него
      const id = filterId(filter);
      saveWaiting(list.filter(x => String(x.tempId) !== id && !(JSON.stringify(x.body || null) + x.filter).includes(id)));
      D.ctrl = compose(D.serverCtrl);
      return [];
    }
    const base = method === 'PATCH' || KEYS[table] ? (D.serverCtrl?.[table] || []).find(r => (method === 'PATCH' ? String(r.id) === filterId(filter) : rowKey(table, r) === rowKey(table, body))) : null;
    const item = { key: crypto.randomUUID ? crypto.randomUUID() : String(Math.random()), email: session?.email, at: new Date().toISOString(), method, table, body, filter,
      tempId: method === 'POST' && !KEYS[table] ? tempId() : null, base: base ? base.updated_at || null : null };
    saveWaiting([...list, item]);
    D.ctrl = compose(D.serverCtrl);
    deferred++;
    return method === 'POST' ? [{ ...body, id: item.tempId, _wait: true }] : [];
  }
  let deferred = 0;  // сколько отложено за текущее действие (для сообщения)

  /** Серверные таблицы + то, что пользователь видит поверх них: тестовый режим или неотправленное. */
  function compose(ctrl) {
    if (testMode()) return applySandbox(ctrl);
    const layer = emptySandbox();
    for (const x of waiting()) layerWrite(layer, x.method, x.table, x.body, x.filter, { now: x.at, who: x.email, mark: { _wait: true }, newId: x.tempId });
    return applyLayer(ctrl, layer);
  }

  // Ответ на запись мог потеряться по дороге, а сама запись — дойти. Перед повтором проверяем, нет ли её уже.
  const SAME = { projects: ['created_at', 'created_by', ['name']], graph_edges: ['created_at', 'created_by', ['src_type', 'src_id', 'dst_type', 'dst_id']],
    registry_checks: ['checked_at', 'checked_by', ['target_type', 'target_id', 'registry', 'status']], social_sources: ['created_at', 'created_by', ['platform', 'name']],
    social_posts: ['created_at', 'created_by', ['source_id', 'text']], alerts: ['created_at', 'created_by', ['title']],
    reviews: ['created_at', 'reviewer', ['target_type', 'target_id', 'aspect', 'verdict', 'stars', 'comment']],
    project_links: ['created_at', 'created_by', ['project_id', 'target_type', 'target_id']], chat_queue: ['created_at', 'requested_by', ['target']] };
  async function already(x) {
    const s = SAME[x.table];
    if (x.method !== 'POST' || !s) return null;
    const since = new Date(new Date(x.at) - 120000).toISOString();
    const got = await rest(x.table, `select=*&${s[0]}=gte.${encodeURIComponent(since)}&${s[1]}=eq.${encodeURIComponent(x.email)}`);
    return got.find(r => s[2].every(k => String(r[k] ?? '') === String(x.body[k] ?? ''))) || null;
  }
  /** Пока связи не было, ту же запись мог изменить другой сотрудник — его правку молча не затираем. */
  async function conflict(x) {
    if (!x.table || !(x.method === 'PATCH' || x.table === 'dossier_edits') || !['projects', 'social_sources', 'dossier_edits', 'alerts'].includes(x.table)) return null;
    const f = x.method === 'PATCH' ? x.filter : KEYS[x.table].map(k => `${k}=eq.${encodeURIComponent(x.body[k])}`).join('&');
    const [r] = await rest(x.table, 'select=updated_at,updated_by&' + f);
    if (!r) return x.method === 'PATCH' ? 'запись удалена другим сотрудником' : null;
    return r.updated_by !== x.email && r.updated_by && parseDate(r.updated_at) > parseDate(x.base || x.at) ? `запись тем временем изменил ${r.updated_by}` : null;
  }

  let flushing = null;
  /** Отправить накопленное по порядку. force — и то, что сервер раньше отклонил. */
  function flushWaiting(force) {
    if (flushing || testMode() || !session || !waiting().some(x => force || !x.error)) return flushing || Promise.resolve(0);
    const job = () => flushNow(force);
    flushing = (navigator.locks ? navigator.locks.request('serpin.waiting', { ifAvailable: true }, l => (l ? job() : 0)) : job()).finally(() => { flushing = null; });
    return flushing;
  }
  async function flushNow(force) {
    let sent = 0, refused = 0;
    const update = (key, fn) => saveWaiting(allWaiting().flatMap(x => (x.key === key ? fn(x) : [x])));
    for (const { key } of waiting()) {
      const x = waiting().find(y => y.key === key);  // временные id могли уже замениться настоящими
      if (!x || (x.error && !force)) continue;
      try {
        if (usesTemp(x.body, x.filter, waiting().filter(y => y.key !== key))) throw new Error('не отправлена запись, к которой это относится');
        const why = x.overwrite ? null : await conflict(x);
        if (why) { refused++; update(key, y => [{ ...y, error: why, overwrite: true }]); continue; }
        const row = await already(x) || (await restWrite(x.method, x.table, x.body, x.filter) || [])[0];
        update(key, () => []);
        if (x.tempId && row) saveWaiting(JSON.parse(JSON.stringify(allWaiting()).split(String(x.tempId)).join(String(row.id))));
        if (x.tempId && row && location.hash.includes(String(x.tempId))) history.replaceState(null, '', location.hash.replace(String(x.tempId), row.id));
        sent++;
      } catch (e) {
        if (e instanceof NetworkError || e instanceof AuthError || /Нет связи с базой/.test(e.message)) break;  // остальное — когда связь вернётся
        refused++;
        update(key, y => [{ ...y, error: e.message }]);
      }
    }
    if (sent) toast(`Связь с базой есть: отправлено изменений — ${sent}`);
    if (refused) toast(`Не принято базой: ${refused}. Откройте «Не отправлено» вверху страницы.`, true);
    return sent + refused;
  }
  const dropWaiting = key => {
    const x = allWaiting().find(y => y.key === key);
    if (!x) return;
    saveWaiting(allWaiting().filter(y => y.key !== key && !(x.tempId && (JSON.stringify(y.body || null) + y.filter).includes(String(x.tempId)))));
    D.ctrl = compose(D.serverCtrl);
  };
  const TABLE_RU = { projects: 'досье проекта', project_links: 'состав проекта', dossier_edits: 'правка досье', graph_edges: 'связь на графе', registry_checks: 'проверка реестра',
    social_sources: 'страница соцсети', social_posts: 'публикация соцсети', alerts: 'уведомление', reviews: 'оценка', chat_queue: 'очередь чатов', chat_settings: 'настройки сбора' };
  const METHOD_RU = { POST: 'добавить', PATCH: 'изменить', DELETE: 'удалить' };
  function waitBar() {
    const w = waiting(), bad = w.filter(x => x.error).length, part = D.failed.length && D.m, all = D.failed.length > 10;
    return (w.length ? `<div class="test-banner"><b>Не отправлено: ${w.length}.</b> ${bad ? `База не приняла: ${bad}. ` : 'Нет связи с базой — изменения сохранены в этом браузере и уйдут сами. Не очищайте данные браузера. '}
        <button class="btn sm" data-action="waiting">Показать</button></div>` : '')
      + (part ? `<div class="test-banner" role="alert">${all ? `<b>Нет связи с базой.</b> Показаны данные, загруженные ${D.loadedAt ? 'в ' + D.loadedAt.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }) : 'раньше'}.` : `<b>Данные загружены не полностью:</b> ${esc(D.failed.map(t => LOAD_RU[t] || t).join(', '))}. Пустой или старый раздел не означает, что данных нет.`} <button class="btn sm" data-action="refresh">Повторить</button></div>` : '');
  }
  const LOAD_RU = { projects: 'проекты', project_links: 'состав проектов', dossier_edits: 'правки досье', media: 'материалы', graph_edges: 'связи графа', registry_checks: 'проверки реестров', social_sources: 'соцсети',
    social_posts: 'публикации соцсетей', alerts: 'уведомления', reviews: 'оценки', chat_queue: 'очередь чатов', chat_settings: 'настройки сбора', site_snapshots: 'снимки сайтов', audit_log: 'журнал',
    worker_state: 'состояние сборщиков', wa_chats: 'группы WhatsApp', wa_login: 'вход WhatsApp', wa_commands: 'команды WhatsApp', ai_commands: 'анализ очереди', osint_runs: 'сбор из интернета', osint_findings: 'находки из интернета', login_qr: 'вход Telegram', wa_links: 'ссылки WhatsApp' };
  function openWaiting() {
    document.querySelector('.modal-back')?.remove();
    const w = waiting(), box = document.createElement('div');
    box.className = 'modal-back';
    const brief = x => Object.entries(x.body || {}).filter(([, v]) => v != null && v !== '' && typeof v !== 'object').map(([, v]) => v).join(' · ') || x.filter;
    box.innerHTML = `<div class="card modal"><div class="card-head"><div><h2>Не отправлено: ${w.length}</h2><div class="sub">Хранится только в этом браузере, пока не уйдёт в базу.</div></div></div>
      <div class="card-body" style="display:grid;gap:12px">${w.map(x => `<div><b>${esc(METHOD_RU[x.method])}: ${esc(TABLE_RU[x.table] || x.table)}</b> <span class="small muted">${fmtDT(new Date(x.at))}</span>
        <div class="small" style="word-break:break-word;white-space:pre-wrap">${esc(String(brief(x)).slice(0, 600))}</div>
        ${x.error ? `<div class="error-box">Не принято: ${esc(x.error)}.${x.overwrite ? ' «Отправить сейчас» запишет ваш вариант поверх.' : ''}</div>` : ''}
        <button class="btn sm ghost" data-wait-drop="${esc(x.key)}">Не отправлять</button></div>`).join('') || '<p class="muted">Всё отправлено.</p>'}
        <div class="toolbar">${w.length ? '<button class="btn primary" data-action="wait-send">Отправить сейчас</button>' : ''}<button class="btn" type="button" data-action="close-modal">Закрыть</button></div></div></div>`;
    document.body.appendChild(box);
  }

  /** Серверные таблицы + тестовые изменения поверх (сервер при этом не меняется). */
  const applySandbox = ctrl => applyLayer(ctrl, testMode() ? sandbox : emptySandbox());
  function applyLayer(ctrl, layer) {
    const out = {};
    for (const t of Object.keys(CONTROL)) out[t] = (ctrl && ctrl[t]) || [];
    for (const t of Object.keys(CONTROL)) {
      const del = new Set((layer.del[t] || []).map(String));
      const patch = layer.patch[t] || {};
      const added = layer.ins[t] || [];
      if (!del.size && !added.length && !Object.keys(patch).length) continue;
      const addedKeys = new Set(added.map(r => rowKey(t, r)));
      out[t] = [...added, ...out[t].filter(r => !addedKeys.has(rowKey(t, r)))]
        .filter(r => !del.has(String(r.id)))
        .map(r => (patch[rowKey(t, r)] ? { ...r, ...patch[rowKey(t, r)] } : r));
    }
    return out;
  }

  function setTestMode(on) {
    local.set(TEST_KEY, on ? 'on' : null);
    if (!on) { sandbox = emptySandbox(); saveSandbox(); }
    D.ctrl = compose(D.serverCtrl);
    toast(on ? 'Тестовый режим включён: изменения не попадут в БД' : 'Тестовый режим выключен: изменения сохраняются в БД, тестовые сброшены');
    render();
  }

  /** Все записи с сайта идут через эту функцию. */
  async function write(method, table, body, filter = '') {
    if (testMode()) return sandboxWrite(method, table, body, filter);
    const can = DEFERRABLE.has(table);
    if (can && usesTemp(body, filter, waiting())) return defer(method, table, body, filter);  // относится к записи, которая ещё не отправлена
    try { return await restWrite(method, table, body, filter); } catch (e) {
      if (!(e instanceof NetworkError)) throw e;
      if (can) return defer(method, table, body, filter);
      throw new Error('Нет связи с базой данных: действие не выполнено, повторите позже.');
    }
  }

  /** Событие в журнал аудита (выгрузка досье, отчёта). В тестовом режиме не пишется. */
  async function logAction(action, note, rowId, table) {
    if (testMode()) return;
    try {
      await fetch(`${BASE}/rest/v1/rpc/log_action`, {
        method: 'POST',
        headers: { apikey: CFG.anonKey, Authorization: 'Bearer ' + await token(), 'Content-Profile': CFG.schema, 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, note, row_id: rowId == null ? null : String(rowId), table_name: table || null }),
      });
    } catch { /* журнал не должен мешать работе */ }
  }

  /* ================= данные и расчёты ================= */
  const D = {
    rows: Object.fromEntries(TABLES.map(t => [t, new Map()])),
    marks: {},
    loadedAt: null, loading: false, error: null, allowed: null, role: null,
    ctrl: Object.fromEntries(Object.keys(CONTROL).map(t => [t, []])),
    reset() { this.rows = Object.fromEntries(TABLES.map(t => [t, new Map()])); this.marks = {}; this.loadedAt = null; this.error = null; this.allowed = null; this.role = null; this.m = null; this.failed = []; },

    failed: [],  // таблицы управления, которые не прочитались: раздел может быть неполным — сайт говорит об этом прямо
    async loadControl() {
      const out = {}, failed = [];
      await Promise.all(Object.entries(CONTROL).map(async ([t, q]) => {
        try { out[t] = await rest(t, q.startsWith('select=') ? q : 'select=*&' + q); }
        catch (e) { if (e instanceof AuthError) throw e; 
          out[t] = (this.serverCtrl && this.serverCtrl[t]) || [];
          if (!['PGRST205', '42P01'].includes(e.code)) failed.push(t);  // таблицы ещё нет (раздел не настроен) — это не ошибка
        }
      }));
      const changed = JSON.stringify(out) !== JSON.stringify(this.serverCtrl) || failed.join() !== this.failed.join();
      this.failed = failed;
      this.serverCtrl = out;
      this.ctrl = compose(out);
      return changed;
    },

    /** Первый раз — всё, дальше — только строки, изменённые после прошлой загрузки (updated_at ставит сборщик). */
    load() {  // одна загрузка за раз: повторный вызов получает ту же, а не пустой ответ
      if (!this.pending) this.pending = this.loadNow().finally(() => { this.pending = null; });
      return this.pending;
    },

    async loadNow() {
      this.loading = true; setStatus();
      let changed = 0;
      try {
        if (this.allowed === null) {
          const me = await rest('web_access', 'select=user_id,role');
          this.allowed = me.length > 0;
          this.role = me.length ? me[0].role : null;
          if (!this.allowed) return false;
        }
        if (await this.loadControl()) changed++;
        await Promise.all(TABLES.map(async t => {
          const mark = this.marks[t];
          const q = 'select=*&order=id' + (mark ? '&updated_at=gte.' + encodeURIComponent(mark) : '');
          for (const r of await rest(t, q)) {
            const prev = this.rows[t].get(r.id);
            if (!prev || prev.updated_at !== r.updated_at) changed++;
            this.rows[t].set(r.id, r);
            if (r.updated_at && (!this.marks[t] || r.updated_at > this.marks[t])) this.marks[t] = r.updated_at;
          }
        }));
        this.error = null;
        if (changed || !this.m) this.m = derive(this.rows);
        this.loadedAt = new Date();
        return changed > 0;
      } catch (e) {
        if (e instanceof AuthError) throw e;
        this.error = e.message; return false;
      } finally { this.loading = false; setStatus(); }
    },
  };

  function derive(rows) {
    const M = { channels: new Map(), persons: new Map(), identifiers: new Map(), messages: new Map() };
    const refuted = refutedSet();
    for (const c of rows.channels.values()) M.channels.set(c.id, { ...c });
    for (const p of rows.persons.values()) M.persons.set(p.id, { ...p });
    for (const i of rows.identifiers.values()) M.identifiers.set(i.id, { ...i });
    for (const raw of rows.messages.values()) {
      const m = { ...raw };
      ['links', 'buttons', 'extra', 'matched_keywords', 'ai_signs', 'tags'].forEach(k => { m[k] = json(m[k]); });
      m.d = parseDate(m.date);
      if (refuted.has(m.id) && m.msg_class) {  // сотрудник отметил «ошибка AI»: в баллах риска, признаках и аналитике вывод не участвует
        Object.assign(m, { refuted: true, auto_class: m.msg_class, auto_signs: m.ai_signs, msg_class: 'neutral', ai_signs: null, category: null });
      }
      m.susp = SUSPICIOUS.includes(m.msg_class);
      m.risk = m.susp ? Math.round((m.class_confidence || 0) * 100) / 100 : 0;
      m.service = !!m.service_action;
      M.messages.set(m.id, m);
    }
    M.memberships = [...rows.memberships.values()];
    M.joinQueue = [...rows.join_queue.values()];
    M.snapshots = new Map();
    for (const s of [...rows.channel_snapshots.values()].sort((a, b) => (a.captured_at > b.captured_at ? 1 : -1))) {
      if (!M.snapshots.has(s.channel_id)) M.snapshots.set(s.channel_id, []);
      M.snapshots.get(s.channel_id).push(s);
    }
    const group = (arr, key) => { const g = new Map(); for (const x of arr) { const k = key(x); if (k == null) continue; if (!g.has(k)) g.set(k, []); g.get(k).push(x); } return g; };
    const msgs = [...M.messages.values()];
    M.byChannel = group(msgs, m => m.channel_id);
    M.bySender = group(msgs, m => m.sender_person_id);
    const occ = [...rows.identifier_occurrences.values()];
    M.occByIdent = group(occ, o => o.identifier_id);
    M.identsByMsg = new Map(); M.identsByChannel = new Map();
    for (const o of occ) {
      if (o.message_id) { if (!M.identsByMsg.has(o.message_id)) M.identsByMsg.set(o.message_id, new Set()); M.identsByMsg.get(o.message_id).add(o.identifier_id); }
      if (o.channel_id) { if (!M.identsByChannel.has(o.channel_id)) M.identsByChannel.set(o.channel_id, new Set()); M.identsByChannel.get(o.channel_id).add(o.identifier_id); }
    }
    M.membersByPerson = group(M.memberships, x => x.person_id);
    M.membersByChannel = group(M.memberships, x => x.channel_id);
    M.content = msgs.filter(m => !m.service);
    M.ctx = riskContext(M);
    // 1-й проход: каналы без R8 → участники без P8; 2-й: с учётом участников высокого риска
    for (let pass = 0; pass < 2; pass++) {
      for (const c of M.channels.values()) Object.assign(c, channelRisk(M, c.id));
      for (const p of M.persons.values()) Object.assign(p, personProfile(M, p.id));
      M.high = new Set([...M.persons.values()].filter(p => p.level === 'HIGH').map(p => p.id));
    }
    return M;
  }

  /** Сообщения, по которым последняя оценка вывода AI — «ошибка». Следующая оценка «верно» возвращает вывод в расчёт. */
  function refutedSet() {
    const last = new Map();
    for (const r of D.ctrl.reviews) {
      if (r.target_type !== 'message' || r.aspect !== 'ai' || !r.verdict) continue;
      const k = Number(r.target_id), p = last.get(k);
      if (!p || parseDate(r.created_at) > parseDate(p.created_at)) last.set(k, r);
    }
    return new Set([...last].filter(([, r]) => r.verdict === 'refute').map(([k]) => k));
  }

  /** Данные сайта для модели риска: проверки реестров, состав проектов, возраст доменов. */
  function riskContext() {
    const c = D.ctrl, projOf = new Map(), linksOf = new Map();
    for (const l of c.project_links) {
      const pid = Number(l.project_id);
      if (!linksOf.has(pid)) linksOf.set(pid, []);
      linksOf.get(pid).push(l);
      if (l.target_type === 'channel') { const k = Number(l.target_id); if (!projOf.has(k)) projOf.set(k, []); projOf.get(k).push(l); }
    }
    const domainAge = new Map();  // домен → [дата регистрации, когда узнали]
    for (const s of c.site_snapshots) if (s.domain_created && !domainAge.has(s.domain)) domainAge.set(s.domain, [parseDate(s.domain_created), parseDate(s.captured_at)]);
    return { projOf, linksOf, domainAge, checks: c.registry_checks, social: new Map(c.social_sources.map(x => [Number(x.id), x])) };
  }
  function hostOf(v) {
    try { return new URL(/^\w+:\/\//.test(v) ? v : 'http://' + v).hostname.toLowerCase().replace(/^www\./, ''); } catch { return null; }
  }

  /** Последний результат по каждому реестру (не позже asOf). Предупреждения регулятора — отдельно от лицензий:
      «лицензии нет» не отменяет «в списке предупреждений» и наоборот. */
  function lastChecks(list, asOf) {
    const out = {};
    for (const r of list) {
      const t = parseDate(r.checked_at);
      if (asOf && t > asOf) continue;
      const k = r.status === 'warning' ? r.registry + ':warning' : r.registry;
      if (!out[k] || parseDate(out[k].checked_at) <= t) out[k] = r;
    }
    return out;
  }
  /** R2–R5 по проверкам реестров. */
  function registryFactors(checks, add) {
    const v = Object.values(checks);
    if (v.some(r => r.status === 'warning')) add('R3', 25, 'в списке предупреждений регулятора', v.filter(r => r.status === 'warning').map(r => ({ registry_check_id: r.id })));
    else if (v.some(r => r.status === 'activity_mismatch')) add('R4', 10, 'лицензия есть, но вид деятельности не совпадает');
    else if (v.some(r => r.status === 'found_licensed')) add('R5', -25, 'лицензия найдена и деятельность совпадает — проверить вручную');
    else if (checks.ARRFR?.status === 'not_found' && checks.AIFC?.status === 'not_found') add('R2', 15, 'лицензия АРРФР не найдена и нет в реестре МФЦА');
  }
  /** Рост участников за 7 дней до даты (R6). */
  function growth7(snaps, asOf) {
    const end = asOf || Date.now();
    const pts = (snaps || []).filter(s => s.participants_count != null && parseDate(s.captured_at) <= end && parseDate(s.captured_at) >= end - 7 * 864e5);
    if (pts.length < 2 || !pts[0].participants_count) return null;
    const a = pts[0].participants_count, b = pts[pts.length - 1].participants_count;
    return { from: a, to: b, rate: (b - a) / a };
  }
  const levelOf = (score, codes) => (score >= 60 && codes.length >= 3 && codes.some(c => (SIGNS[c] || [])[1]) ? 'HIGH' : score >= 30 ? 'MEDIUM' : 'LOW');

  /** Модель B из CLAUDE.md, R1–R10. asOf — расчёт на прошлую дату (динамика риска, ТЗ п. 4.4). */
  function channelRisk(M, cid, asOf) {
    const ctx = M.ctx;
    const msgs = (M.byChannel.get(cid) || []).filter(m => !m.service && (!asOf || (m.d && m.d <= asOf)));
    const signs = {}, signMsg = {};
    for (const m of [...msgs].sort((a, b) => b.risk - a.risk)) for (const [code, q] of Object.entries(m.ai_signs || {})) if (!(code in signs)) { signs[code] = q; signMsg[code] = m.id; }
    const codes = Object.keys(signs).sort((a, b) => signOrder(a) - signOrder(b));
    const parts = [];
    const add = (code, pts, text, evidence = []) => { if (pts) parts.push({ code, pts, text, evidence }); };
    add('R1', Math.min(50, codes.reduce((s, c) => s + ((SIGNS[c] || [])[1] ? 10 : 5), 0)), `признаки ${codes.join(', ')}`, codes.map(c => ({ message_id: signMsg[c] })));
    // проверки реестров самого канала и проектов, в которые он входит
    const projLinks = (ctx.projOf.get(cid) || []).filter(l => !asOf || parseDate(l.created_at) <= asOf);
    const projIds = new Set(projLinks.map(l => Number(l.project_id)));
    registryFactors(lastChecks(ctx.checks.filter(r => (r.target_type === 'channel' && Number(r.target_id) === cid) || (r.target_type === 'project' && projIds.has(Number(r.target_id)))), asOf), add);
    const g = growth7(M.snapshots.get(cid), asOf);
    if (g && g.rate >= 0.3) add('R6', 10, `рост участников ${num(g.from)} → ${num(g.to)} (+${Math.round(g.rate * 100)}%) за 7 дней`);
    // R7: проект на ≥3 площадках или на ≥2 типах площадок
    let maxItems = 0, maxTypes = 0;
    for (const pid of projIds) {
      const L = (ctx.linksOf.get(pid) || []).filter(l => (l.target_type === 'channel' || l.target_type === 'social') && (!asOf || parseDate(l.created_at) <= asOf));
      const types = new Set(L.map(l => (l.target_type === 'channel' ? platOf(M.channels.get(Number(l.target_id))) : ctx.social.get(Number(l.target_id))?.platform)).filter(Boolean));
      maxItems = Math.max(maxItems, L.length); maxTypes = Math.max(maxTypes, types.size);
    }
    if (maxItems >= 3 || maxTypes >= 2) add('R7', 5, maxTypes >= 2 ? `проект на ${maxTypes} типах площадок` : `в проекте ${maxItems} каналов и страниц`);
    if (M.high) {
      const hi = (M.membersByChannel.get(cid) || []).filter(x => M.high.has(x.person_id) && (!asOf || parseDate(x.first_seen) <= asOf));
      if (hi.length >= 2) add('R8', 10, `участников с высоким риском: ${hi.length}`);
    }
    const victims = msgs.filter(m => m.msg_class === 'victim_complaint');
    if (victims.length >= 2) add('R9', 10, `жалобы пострадавших (${victims.length})`, victims.slice(0, 5).map(m => ({ message_id: m.id })));
    // R10: домен моложе 180 дней (по снимкам сайтов)
    const young = new Set();
    for (const i of M.identsByChannel.get(cid) || []) {
      const x = M.identifiers.get(i);
      if (!x || !['domain', 'url', 'referral_link'].includes(x.kind)) continue;
      const h = hostOf(x.value_normalized), a = h && ctx.domainAge.get(h);
      if (a && (!asOf || a[1] <= asOf) && ((asOf || Date.now()) - a[0]) / 864e5 < 180) young.add(h);
    }
    if (young.size) add('R10', 5, `домен моложе 180 дней: ${[...young].join(', ')}`);
    const score = Math.max(0, Math.min(100, parts.reduce((s, x) => s + x.pts, 0)));
    const susp = msgs.filter(m => m.susp);
    const dates = msgs.map(m => m.d).filter(Boolean).sort((a, b) => a - b);
    return {
      score: score / 100, points: score, level: levelOf(score, codes), parts, signs, signCodes: codes,
      factors: parts.map(x => `${x.code} ${x.pts > 0 ? '+' : ''}${x.pts}: ${x.text}`),
      posts: msgs.length, suspCount: susp.length, victims: victims.length, growth: g,
      maxRisk: susp.length ? Math.max(...susp.map(m => m.risk)) : null, category: top(countBy(susp, m => m.msg_class)) || 'neutral',
      pyramidSigns: codes.length >= 3 && codes.some(c => (SIGNS[c] || [])[1]),
      firstDate: dates[0] || null, lastDate: dates[dates.length - 1] || null,
    };
  }

  /** Модель A из CLAUDE.md: P1–P7, P9. Уровень — по совокупности групп факторов, а не по одному. */
  function personProfile(M, pid, asOf) {
    const all = (M.bySender.get(pid) || []).filter(m => !asOf || (m.d && m.d <= asOf));
    const msgs = all.filter(m => !m.service);
    const mem = (M.membersByPerson.get(pid) || []).filter(x => !asOf || parseDate(x.first_seen) <= asOf);
    const cls = countBy(msgs, m => m.msg_class);
    const n = k => cls.get(k) || 0;
    const susp = msgs.filter(m => m.susp);
    const pts = {}, groups = new Set(), reasons = [];
    const add = (code, v, why, isGroup = true) => { if (!v) return; pts[code] = v; reasons.push(`${code} +${v}: ${why}`); if (isGroup) groups.add(code); };
    const risky = mem.filter(x => (M.channels.get(x.channel_id)?.score || 0) >= 0.3).length;
    add('P1', risky === 1 ? 5 : risky >= 4 ? 25 : risky >= 2 ? 15 : 0, `участие в чатах с признаками (${risky})`, false);
    const admins = mem.filter(x => x.role === 'admin' || x.role === 'creator');
    add('P2', (admins.length === 1 ? 15 : admins.length >= 2 ? 25 : 0) + (admins.some(x => x.role === 'creator') ? 5 : 0), `администратор групп: ${admins.length}`);
    const ic = n('invest_call'); add('P3', ic >= 10 ? 15 : ic >= 5 ? 10 : ic >= 1 ? 5 : 0, `призывы вложить (${ic})`);
    const rc = n('recruit_call'); add('P4', rc >= 5 ? 10 : rc >= 1 ? 5 : 0, `вербовка (${rc})`);
    const refs = new Set();
    for (const m of msgs) for (const i of M.identsByMsg.get(m.id) || []) if (['referral_link', 'referral_code'].includes(M.identifiers.get(i)?.kind)) refs.add(i);
    const refN = refs.size + n('referral');
    add('P5', refs.size >= 3 ? 15 : refN ? 10 : 0, `реферальные ссылки/коды (${refN})`);
    const invited = all.filter(m => (m.service_action || '').startsWith('добавил')).length;
    add('P6', invited >= 5 ? 10 : invited >= 1 ? 5 : 0, `добавил участников (${invited})`);
    add('P7', n('reward_claim') ? 10 : 0, `заявления о вознаграждении (${n('reward_claim')})`);
    // P8: устойчивые связи с участниками высокого риска — соадминистраторы одних чатов
    if (M.high) {
      const co = new Set();
      for (const a of admins) for (const x of M.membersByChannel.get(a.channel_id) || []) if (x.person_id !== pid && x.role !== 'member' && M.high.has(x.person_id)) co.add(x.person_id);
      add('P8', co.size >= 3 ? 10 : co.size ? 5 : 0, `соадминистраторы с высоким риском (${co.size})`, false);
    }
    const days = new Set(susp.filter(m => m.d).map(m => dayKey(m.d)));
    if (days.size && susp.length / days.size > 5) add('P9', 5, 'больше 5 сообщений с признаками в активный день', false);
    let score = Math.min(100, Object.values(pts).reduce((a, b) => a + b, 0));
    const g = groups.size;
    let lvl = score >= 60 && g >= 3 ? 'HIGH' : score >= 30 && g >= 2 ? 'MEDIUM' : 'LOW';
    const notes = [];
    if (susp.length && n('victim_complaint') / susp.length > 0.5) { score = Math.min(score, 20); lvl = 'LOW'; notes.push('вероятно вкладчик/пострадавший'); }
    if (pts.P2 && pts.P3) notes.push('признаки организующей активности');
    if (['P4', 'P5', 'P6', 'P7'].filter(c => groups.has(c)).length >= 2) notes.push('признаки вербовочной активности');
    if (susp.length >= 10) notes.push('активный распространитель');
    return {
      points: score, level: lvl, reasons, notes, posts: msgs.length, suspCount: susp.length, groups: mem.length,
      adminGroups: admins.length, recruit: rc, refs: refN, invited, category: top(countBy(susp, m => m.msg_class)) || 'neutral',
    };
  }
  function countBy(arr, f) { const c = new Map(); for (const x of arr) { const k = f(x); c.set(k, (c.get(k) || 0) + 1); } return c; }
  function top(c) { let best = null, n = -1; for (const [k, v] of c) if (v > n) { best = k; n = v; } return best; }

  /* ---------- представления данных ---------- */
  const PLAT_RU = { telegram: 'Telegram', whatsapp: 'WhatsApp' };
  const platOf = c => (c && c.platform) || 'telegram';
  const isTg = c => platOf(c) === 'telegram';
  function link(M, m) {
    const c = M.channels.get(m.channel_id) || {};
    if (!m.tg_message_id || !isTg(c)) return null;  // у WhatsApp нет публичных ссылок на сообщения
    if (c.username) return `https://t.me/${c.username}/${m.tg_message_id}`;
    if (c.tg_id && (c.type === 'channel' || c.type === 'supergroup')) return `https://t.me/c/${c.tg_id}/${m.tg_message_id}`;
    return null;
  }
  const chanUrl = c => c.url || (c.username ? `https://t.me/${c.username}` : null);
  /** Номер в читаемом виде: +7 747 123 45 86 (полностью — доступ к сайту только у сотрудников). */
  function fmtPhone(v) {
    const d = String(v || '').replace(/\D/g, '');
    if (d.length === 11) return `+${d[0]} ${d.slice(1, 4)} ${d.slice(4, 7)} ${d.slice(7, 9)} ${d.slice(9)}`;
    return d.length >= 7 ? '+' + d : '';
  }
  function personName(M, pid) {
    const p = pid && M.persons.get(pid);
    if (!p) return 'канал';
    if (p.username) return '@' + p.username;
    const name = [p.first_name, p.last_name].filter(Boolean).join(' ');
    const phone = fmtPhone(p.phone);
    if (name && phone) return `${name} (${phone})`;
    if (name || phone) return name || phone;
    return Number(p.tg_user_id) < 0 ? 'участник WhatsApp (номер скрыт самим WhatsApp)' : 'id' + p.tg_user_id;
  }
  function highlight(text, quotes) {
    let out = esc(text);
    for (const q of quotes) {
      const e = esc(q).trim();
      if (e.length >= 3 && out.includes(e)) out = out.split(e).join(`<mark>${e}</mark>`);
    }
    return out;
  }

  /* ================= компоненты ================= */
  function postCard(M, m, opts = {}) {
    const c = M.channels.get(m.channel_id) || {};
    const signs = Object.entries(m.ai_signs || {}).sort((a, b) => signOrder(a[0]) - signOrder(b[0]));
    const url = link(M, m);
    const author = m.sender_person_id ? `<a href="#participant/${m.sender_person_id}">${esc(personName(M, m.sender_person_id))}</a>` : esc(m.post_author || 'канал');
    const cls = m.refuted ? `<span class="chip" title="Вывод AI отклонён сотрудником и не влияет на риск">Отклонено: ${esc(CLASSES[m.auto_class] || m.auto_class)}</span>`
      : m.msg_class ? `<span class="chip ${m.susp ? (m.risk >= 0.75 ? 'danger' : 'warning') : ''}">${esc(CLASSES[m.msg_class] || m.msg_class)}</span>` : '';
    const ex = m.extra || {};
    const marks = [
      ex.deleted_at ? `<span class="chip danger">удалено в ${PLAT_RU[platOf(c)]} ${fmtDT(parseDate(ex.deleted_at))}</span>` : '',
      ex.edits ? `<span class="chip warning" title="${esc(ex.edits.map(e => e.text).join('\n---\n'))}">изменено ${ex.edits.length} раз</span>` : '',
      ex.ttl_period ? '<span class="chip warning">самоудаляется</span>' : '',
      ex.fwd_name || m.fwd_from ? `<span class="chip">переслано: ${esc(ex.fwd_name || m.fwd_from)}</span>` : '',
    ].join('');
    const details = [
      ...(ex.hidden_urls || []).map(u => `<div>скрытая ссылка: <span class="mono">${esc(u)}</span></div>`),
      ex.webpage ? `<div>превью: ${esc([ex.webpage.site, ex.webpage.title].filter(Boolean).join(' — '))}</div>` : '',
      ex.file ? `<div>файл: ${esc(ex.file.file_name || ex.file.mime || '')}${ex.file.size ? ' · ' + Math.round(ex.file.size / 1024) + ' КБ' : ''}</div>` : '',
      ex.poll ? `<div>опрос: ${esc(ex.poll.question)} — ${esc((ex.poll.answers || []).join(' / '))}</div>` : '',
      ex.contact ? `<div>контакт: <span class="mono">${esc(ex.contact.phone || '')}</span> ${esc(ex.contact.name || '')}</div>` : '',
      (m.buttons || []).length ? `<div>кнопки: ${m.buttons.map(b => `<span class="mono">${esc(b.text)} → ${esc(b.url || '')}</span>`).join(', ')}</div>` : '',
    ].filter(Boolean).join('');
    const tags = (m.tags || []).map(t => `<span class="chip cyan">${esc(TAGS[t] || t)}</span>`).join('');
    return `<article class="card post">
      <div class="post-head">
        ${opts.noSource ? '' : `${isTg(c) ? '' : '<span class="chip">WhatsApp</span> '}<a class="src" href="#source/${c.id}">${esc(c.title || '—')}</a> ·`}
        <span>${author}</span> · <span>${fmtDT(m.d)}</span>
        <span style="margin-left:auto" class="toolbar">${cls}${m.susp ? `<span class="chip">вероятность ${pct(m.class_confidence)}</span>` : ''}</span>
      </div>
      <div class="post-text ${opts.short ? 'short' : ''}">${highlight(m.text || m.service_action || '', signs.map(s => s[1]))}</div>
      ${signs.length ? `<div class="signs">${signs.map(([code, q]) => `<div class="sign"><b>${esc(code)}</b> · ${esc((SIGNS[code] || [code])[0])}: «${esc(q)}»</div>`).join('')}</div>` : ''}
      ${m.category || tags || marks ? `<div class="chips" style="margin:8px 0">${m.category ? `<span class="chip info">Категория признаков: ${esc(CATEGORIES[m.category] || m.category)}</span>` : ''}${tags}${marks}</div>` : ''}
      ${details ? `<div class="small muted details">${details}</div>` : ''}
      ${attachments(m)}${H.postHooks.map(f => { try { return f(M, m) || ''; } catch { return ''; } }).join('')}
      <div class="post-foot">
        ${m.refuted ? '<span class="chip">Опровергнуто сотрудником</span>' : m.msg_class ? `<span class="auto-note">${icon('info')}Автоматический вывод</span>` : `<span class="chip">${esc(STATUS[m.filter_status] || m.filter_status || '')}</span>`}
        ${(m.matched_keywords || []).length ? `<span class="small muted">словарь: ${esc(m.matched_keywords.join(', '))}</span>` : ''}
        <span style="margin-left:auto"></span>
        ${m.msg_class ? reviewButtons('message', m.id, 'ai') : ''}
        ${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${icon('external')} Открыть в Telegram</a>`
          : isTg(c) ? '<span class="small muted">ссылки нет (обычная группа)</span>'
          : `<span class="small muted" title="У WhatsApp нет ссылок на сообщения: источник — запись в базе СЕРПІН с id сообщения WhatsApp">WhatsApp · запись № ${m.id}${ex.wa_id ? ' · id ' + esc(String(ex.wa_id).slice(0, 12)) : ''}</span>`}
      </div>
    </article>`;
  }

  /** Фото и видео сообщения, которые скачал сборщик (таблица media, target_type = message). */
  function attachments(m) {
    const list = D.ctrl.media.filter(x => x.target_type === 'message' && Number(x.target_id) === m.id);
    if (!list.length) return '';
    return `<div class="thumbs">${list.map(x => x.kind === 'image' ? `<a data-media-open="${x.id}"><img data-media-src="${esc(x.path)}" alt="вложение"></a>`
      : x.kind === 'video' ? `<video data-media-src="${esc(x.path)}" controls preload="metadata"></video>` : `<a class="file" data-media-open="${x.id}">${icon('file')} ${esc(x.name || 'файл')}</a>`).join('')}
      <span class="small muted">сохранено сборщиком</span></div>`;
  }

  /* ---------- оценки сотрудников ---------- */
  const reviewsFor = (type, id, aspect) => D.ctrl.reviews.filter(r => r.target_type === type && r.target_id === id && (!aspect || r.aspect === aspect));
  function reviewSummary(list) {
    if (!list.length) return '';
    const last = list[0];
    const v = last.verdict ? VERDICT[last.verdict] : null;
    return `<span class="chip ${v ? v[1] : 'info'}" title="${esc(list.map(r => `${fmtDT(parseDate(r.created_at))} ${r.reviewer || ''}: ${r.verdict ? VERDICT[r.verdict][0] : ''}${r.stars ? ' ★' + r.stars : ''} ${r.comment || ''}`).join('\n'))}">
      ${v ? 'Оценка: ' + v[0] : ''}${last.stars ? '★ ' + last.stars : ''}${list.length > 1 ? ' · ' + list.length : ''}</span>`;
  }
  function reviewButtons(type, id, aspect) {
    return `${reviewSummary(reviewsFor(type, id, aspect))}<button class="btn sm ghost" data-review="${type}:${id}:${aspect}">${icon('check')} Оценить</button>`;
  }
  function openReview(type, id, aspect) {
    const stars = aspect === 'parse';
    const box = document.createElement('div');
    box.className = 'modal-back';
    box.innerHTML = `<form class="card modal" id="review-form">
      <div class="card-head"><div><h2>${esc(ASPECT[aspect])}</h2><div class="sub">Ответ сохраняется с вашим именем и временем. Изменить его нельзя — можно добавить новый.</div></div></div>
      <div class="card-body" style="display:grid;gap:12px">
        ${stars
          ? `<div class="field">Оценка полноты и точности сбора<div class="stars">${[5, 4, 3, 2, 1].map(n => `<label><input type="radio" name="stars" value="${n}" required><span>★</span></label>`).join('')}</div></div>`
          : `<div class="field">Вывод системы<div class="toolbar">${Object.entries(VERDICT).map(([k, [t]]) => `<label class="chip"><input type="radio" name="verdict" value="${k}" required> ${t}</label>`).join('')}</div></div>`}
        <label class="field">Комментарий${stars ? ' (что упущено, что лишнее)' : ' (почему)'}<textarea name="comment" rows="3" maxlength="2000"></textarea></label>
        <input type="hidden" name="target" value="${type}:${id}:${aspect}">
        <div class="toolbar"><button class="btn primary" type="submit">Сохранить</button><button class="btn" type="button" data-action="close-modal">Отмена</button></div>
      </div></form>`;
    document.body.appendChild(box);
    box.querySelector('input,textarea').focus();
  }

  function kpi(label, value, hint, tone) {
    return `<div class="card kpi ${tone ? 'tone-' + tone : ''}"><div class="label">${esc(label)}</div><div class="value">${value}</div>${hint ? `<div class="hint">${hint}</div>` : ''}</div>`;
  }

  function trendChart(M, days, channelId) {
    const now = new Date(); now.setUTCHours(0, 0, 0, 0);
    const start = new Date(now - (days - 1) * 864e5);
    const tot = new Map(), sus = new Map();
    const src = channelId ? (M.byChannel.get(channelId) || []).filter(m => !m.service) : M.content;
    for (const m of src) {
      if (!m.d || m.d < start) continue;
      const k = dayKey(m.d); tot.set(k, (tot.get(k) || 0) + 1); if (m.susp) sus.set(k, (sus.get(k) || 0) + 1);
    }
    const keys = Array.from({ length: days }, (_, i) => dayKey(new Date(+start + i * 864e5)));
    const max = Math.max(1, ...keys.map(k => tot.get(k) || 0));
    const W = 720, H = 200, L = 34, B = 22, bw = (W - L) / days;
    const y = v => H - B - (v / max) * (H - B - 10);
    let svg = `<svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Публикации по дням">`;
    for (const t of [0, 0.5, 1]) { const v = Math.round(max * t); svg += `<line class="grid-line" x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text class="axis" x="${L - 6}" y="${y(v) + 3}" text-anchor="end">${v}</text>`; }
    keys.forEach((k, i) => {
      const x = L + i * bw + 1, t = tot.get(k) || 0, s = sus.get(k) || 0;
      const label = `${k.slice(8, 10)}.${k.slice(5, 7)}: всего ${t}, с признаками ${s}`;
      svg += `<g><title>${label}</title><rect x="${x}" y="${y(t)}" width="${Math.max(1, bw - 2)}" height="${H - B - y(t)}" fill="var(--cyan)" opacity=".45" rx="1.5"/>`;
      if (s) svg += `<rect x="${x}" y="${y(s)}" width="${Math.max(1, bw - 2)}" height="${H - B - y(s)}" fill="var(--blue)" rx="1.5"/>`;
      svg += '</g>';
      if (i % Math.ceil(days / 8) === 0) svg += `<text class="axis" x="${x + bw / 2}" y="${H - 6}" text-anchor="middle">${k.slice(8, 10)}.${k.slice(5, 7)}</text>`;
    });
    return svg + '</svg>';
  }

  function sortTable(id, cols, rows, opts = {}) {
    const st = state.sort[id] || { key: opts.sortKey || cols[0].key, dir: opts.sortDir || -1 };
    const col = cols.find(c => c.key === st.key) || cols[0];
    const sorted = [...rows].sort((a, b) => {
      const va = col.sort ? col.sort(a) : a[col.key], vb = col.sort ? col.sort(b) : b[col.key];
      return (va > vb ? 1 : va < vb ? -1 : 0) * st.dir;
    });
    const page = state.page[id] || 0, size = opts.pageSize || 50;
    const shown = sorted.slice(page * size, page * size + size);
    const pages = Math.ceil(sorted.length / size);
    return `<div class="table-wrap"><table data-table="${id}">
      <thead><tr>${cols.map(c => `<th class="sort ${c.num ? 'num' : ''}" data-sort="${c.key}">${esc(c.label)}${st.key === c.key ? (st.dir > 0 ? ' ↑' : ' ↓') : ''}</th>`).join('')}</tr></thead>
      <tbody>${shown.map(r => `<tr class="${opts.href ? 'click' : ''}" ${opts.href ? `data-href="${esc(opts.href(r))}"` : ''}>${cols.map(c => `<td class="${c.num ? 'num' : ''}">${c.html ? c.html(r) : esc(r[c.key])}</td>`).join('')}</tr>`).join('')
        || `<tr><td colspan="${cols.length}" class="empty">Нет данных</td></tr>`}</tbody>
    </table></div>
    ${pages > 1 ? `<div class="pager">${page * size + 1}–${Math.min(sorted.length, (page + 1) * size)} из ${num(sorted.length)}
      <button class="btn sm" data-page="${id}:${page - 1}" ${page ? '' : 'disabled'}>Назад</button>
      <button class="btn sm" data-page="${id}:${page + 1}" ${page + 1 < pages ? '' : 'disabled'}>Дальше</button></div>` : ''}`;
  }

  /* ================= страницы ================= */
  const state = {
    sort: {}, page: {},
    mon: { q: '', cls: '', src: '', cat: '', tag: '', city: '', min: '0.5', from: '', to: '', all: false, limit: 30 },
    part: { q: '', lvl: '' },
    srcPosts: 20,
  };

  const pages = {
    overview(M) {
      const susp = M.content.filter(m => m.susp);
      const status = countBy(M.content, m => m.filter_status);
      const persons = [...M.persons.values()];
      const risky = persons.filter(p => p.level !== 'LOW');
      const week = Date.now() - 7 * 864e5;
      const s7 = susp.filter(m => m.d && m.d >= week).length;
      const cats = [...countBy(susp, m => m.msg_class)].sort((a, b) => b[1] - a[1]);
      const maxCat = Math.max(1, ...cats.map(c => c[1]));
      const chans = [...M.channels.values()].sort((a, b) => b.score - a.score || b.suspCount - a.suspCount);
      return `
        <div class="page-head"><div><div class="eyebrow">Единая аналитическая панель</div><h1>Оперативная сводка</h1>
          <p class="desc">Данные сборщика Telegram за последние 30 дней. Обновляются автоматически раз в ${CFG.refreshSeconds} с.</p></div></div>
        <div class="grid g-kpi">
          ${kpi('Публикации с признаками', num(susp.length), `за 7 дней: ${num(s7)} · из ${num(M.content.length)} собранных`, 'danger')}
          ${kpi('Источников', num(M.channels.size), 'каналы и группы Telegram', 'blue')}
          ${kpi('Участники с признаками', num(risky.length), `высокий риск: ${persons.filter(p => p.level === 'HIGH').length} · средний: ${persons.filter(p => p.level === 'MEDIUM').length}`, 'warning')}
          ${kpi('Реквизиты', num(M.identifiers.size), 'ссылки, боты, кошельки, телефоны', 'cyan')}
          ${kpi('Обработка', num(status.get('done') || 0), `проверено AI · отсеяно фильтром ${num(status.get('skipped') || 0)} · в очереди ${num((status.get('queued') || 0) + (status.get('pending') || 0))}`)}
        </div>
        <div class="grid g-2 section">
          <div class="card"><div class="card-head"><div><h2>Динамика</h2><div class="sub">Публикации по дням за 30 дней</div></div>
            <div class="legend"><span><i style="background:var(--cyan);opacity:.45"></i>Всего</span><span><i style="background:var(--blue)"></i>С признаками</span></div></div>
            <div class="card-body">${trendChart(M, 30)}</div></div>
          <div class="card"><div class="card-head"><div><h2>Классы публикаций</h2><div class="sub">Оценка AI, только с признаками</div></div></div>
            <div class="card-body">${cats.map(([k, v]) => `<div class="hbar"><a href="#monitoring" data-cls="${esc(k)}">${esc(CLASSES[k] || k)}</a>${bar(v / maxCat)}<span class="num">${num(v)}</span></div>`).join('') || '<div class="empty">Пока нет</div>'}</div></div>
        </div>
        <div class="card section"><div class="card-head"><h2>Источники по риску</h2><a href="#sources">Все источники →</a></div>
          ${sourcesTable(M, chans.slice(0, 8), 'ov-src')}</div>
        <div class="section"><div class="page-head"><h2>Последние публикации с признаками</h2><a href="#monitoring">Мониторинг →</a></div>
          <div class="posts">${susp.sort((a, b) => b.d - a.d).slice(0, 5).map(m => postCard(M, m, { short: true })).join('') || '<div class="card empty">Пока нет</div>'}</div></div>`;
    },

    monitoring(M) {
      const f = state.mon;
      const q = f.q.trim().toLowerCase();
      const from = f.from ? new Date(f.from + 'T00:00:00') : null, to = f.to ? new Date(f.to + 'T23:59:59') : null;
      const list = M.content.filter(m => (f.all || m.susp) && (f.all || m.risk >= Number(f.min || 0))
        && (!f.cls || m.msg_class === f.cls) && (!f.src || String(m.channel_id) === f.src)
        && (!f.cat || m.category === f.cat) && (!f.tag || (m.tags || []).includes(f.tag))
        && (!f.city || (m.city || M.channels.get(m.channel_id)?.city) === f.city)
        && (!from || (m.d && m.d >= from)) && (!to || (m.d && m.d <= to))
        && (!q || (m.text || '').toLowerCase().includes(q) || personName(M, m.sender_person_id).toLowerCase().includes(q)))
        .sort((a, b) => b.d - a.d);
      const opt = (v, t, cur) => `<option value="${esc(v)}" ${String(cur) === String(v) ? 'selected' : ''}>${esc(t)}</option>`;
      return `
        <div class="page-head"><div><div class="eyebrow">Модуль мониторинга</div><h1>Мониторинг публикаций</h1>
          <p class="desc">Сообщения Telegram и выбранных групп WhatsApp, в которых AI выявил признаки финансовой пирамиды. Цитаты-основания подсвечены в тексте. Публикация Telegram открывается по ссылке, WhatsApp — по записи в базе.</p></div>
          <button class="btn" data-action="export">${icon('download')} Выгрузить CSV</button></div>
        <div class="card"><div class="card-body filters" id="mon-filters">
          <label class="field">Поиск по тексту и автору<input type="search" name="q" value="${esc(f.q)}" placeholder="например: пассивный доход"></label>
          <label class="field">Класс<select name="cls">${opt('', 'Все классы', f.cls)}${Object.entries(CLASSES).map(([k, v]) => opt(k, v, f.cls)).join('')}</select></label>
          <label class="field">Источник<select name="src">${opt('', 'Все источники', f.src)}${[...M.channels.values()].map(c => opt(c.id, c.title, f.src)).join('')}</select></label>
          <button type="button" class="btn sm more-filters ${state.monMore ? 'on' : ''}" data-action="mon-more">Ещё фильтры ${[f.city, f.cat, f.tag, f.from, f.to, f.all].filter(Boolean).length + (String(f.min) !== '0.5' && f.min != null ? 1 : 0) ? '<span class="count">' + ([f.city, f.cat, f.tag, f.from, f.to, f.all].filter(Boolean).length + (String(f.min) !== '0.5' && f.min != null ? 1 : 0)) + '</span>' : ''}</button>
          <div class="filters-more ${state.monMore ? '' : 'hidden'}">
          <label class="field">Город<select name="city">${window.SERPIN && SERPIN.cityOptions ? SERPIN.cityOptions(f.city, 'Все города') : ''}</select></label>
          <label class="field">Категория признаков<select name="cat">${opt('', 'Все категории', f.cat)}${Object.entries(CATEGORIES).map(([k, v]) => opt(k, v, f.cat)).join('')}</select></label>
          <label class="field">Тег<select name="tag">${opt('', 'Все теги', f.tag)}${Object.entries(TAGS).map(([k, v]) => opt(k, v, f.tag)).join('')}</select></label>
          <label class="field">Вероятность от<select name="min">${['0', '0.5', '0.75', '0.9'].map(v => opt(v, pct(v), f.min)).join('')}</select></label>
          <label class="field">Период<span class="toolbar"><input type="date" name="from" value="${esc(f.from)}"><input type="date" name="to" value="${esc(f.to)}"></span></label>
          <label class="small toolbar wide"><input type="checkbox" name="all" ${f.all ? 'checked' : ''}> показывать все собранные сообщения, включая без признаков</label>
          </div>
        </div></div>
        <p class="muted section" style="margin-top:16px">Найдено: <b>${num(list.length)}</b></p>
        <div class="posts">${list.slice(0, f.limit).map(m => postCard(M, m)).join('') || '<div class="card empty">Ничего не найдено. Измените фильтры.</div>'}</div>
        ${list.length > f.limit ? `<div style="text-align:center;margin-top:16px"><button class="btn" data-action="more">Показать ещё (${num(list.length - f.limit)})</button></div>` : ''}`;
    },

    sources(M) {
      return `
        <div class="page-head"><div><div class="eyebrow">Модуль мониторинга</div><h1>Источники</h1>
          <p class="desc">Каналы и группы, которые читает аккаунт мониторинга. Риск источника — сумма признаков пирамиды, найденных в его сообщениях (модель B).</p></div></div>
        <div class="card">${sourcesTable(M, [...M.channels.values()].filter(isTg), 'src', 100)}</div>
        ${M.joinQueue.length ? `<div class="card section"><div class="card-head"><div><h2>Найденные ссылки на другие чаты</h2><div class="sub">Аккаунт сам никуда не вступает — это список для оператора</div></div></div>
          ${sortTable('jq', [
            { key: 'target', label: 'Ссылка', html: r => `<span class="mono">${esc(r.target)}</span>` },
            { key: 'reason', label: 'Почему', html: r => esc(r.reason || '') },
            { key: 'src', label: 'Где найдена', sort: r => r.source_channel_id || 0, html: r => r.source_channel_id ? `<a href="#source/${r.source_channel_id}">${esc(M.channels.get(r.source_channel_id)?.title || '')}</a>` : '—' },
            { key: 'created_at', label: 'Когда', html: r => fmtDate(parseDate(r.created_at)) },
          ], M.joinQueue, { sortKey: 'created_at' })}</div>` : ''}`;
    },

    source(M, id) {
      const c = M.channels.get(id);
      if (!c) return notFound('Источник не найден');
      const posts = (M.byChannel.get(id) || []).filter(m => m.susp).sort((a, b) => b.risk - a.risk || b.d - a.d);
      const mem = M.membersByChannel.get(id) || [];
      const admins = mem.filter(x => x.role !== 'member');
      const idents = [...(M.identsByChannel.get(id) || [])].map(i => M.identifiers.get(i)).filter(Boolean);
      const authors = [...countBy((M.byChannel.get(id) || []).filter(m => m.sender_person_id && !m.service), m => m.sender_person_id)].sort((a, b) => b[1] - a[1]).slice(0, 8);
      const linked = linkedSources(M, id);
      const lvl = c.level;
      const url = chanUrl(c);
      return `
        <div class="page-head"><div><div class="eyebrow">Источник · ${PLAT_RU[platOf(c)]}, ${esc(TYPE_RU[c.type] || c.type)}</div><h1>${esc(c.title)}</h1>
          <p class="desc">${!isTg(c) ? `группа WhatsApp${c.extra?.community ? ' (сообщество)' : ''}${c.extra?.owner ? ' · создатель <span class="mono">' + esc(c.extra.owner) + '</span>' : ''} · ` : c.username ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">@${esc(c.username)}</a> · ` : 'закрытый · '}участников: ${num(c.participants_count)} · последний сбор: ${fmtDT(parseDate(c.last_parsed_at))}</p></div>
          <div class="toolbar">${riskBadge(lvl, Math.round(c.score * 100))}${c.pyramidSigns ? '<span class="chip danger">Признаки финансовой пирамиды выявлены</span>' : ''}
            ${flagChips(c.extra)}${reviewButtons('channel', id, 'parse')}</div></div>
        <div class="grid g-kpi">
          ${kpi('Публикаций', num(c.posts), `${fmtDate(c.firstDate)} — ${fmtDate(c.lastDate)}`, 'blue')}
          ${kpi('С признаками', num(c.suspCount), c.maxRisk != null ? `максимальная вероятность ${pct(c.maxRisk)}` : '', 'danger')}
          ${kpi('Признаков S1–S10', `${c.signCodes.length}<span class="muted" style="font-size:16px"> из 10</span>`, esc(c.signCodes.join(', ')) || 'не выявлено', 'warning')}
          ${kpi('Реквизитов', num(idents.length), `связанных источников: ${linked.length}`, 'cyan')}
        </div>
        <div class="grid g-2 section">
          <div class="card"><div class="card-head"><h2>Активность за 30 дней</h2></div><div class="card-body">${trendChart(M, 30, id)}</div></div>
          <div class="card"><div class="card-head"><div><h2>Профиль риска</h2><div class="sub">Автоматический вывод</div></div></div><div class="card-body">
            ${c.factors.length ? `<ul class="reasons">${c.factors.map(x => `<li>${esc(x)}</li>`).join('')}</ul>` : '<p class="muted">Признаков не выявлено.</p>'}
            ${c.signCodes.length ? `<div class="signs" style="margin-top:12px">${c.signCodes.map(code => `<div class="sign"><b>${code}</b> · ${esc(SIGNS[code]?.[0] || '')}: «${esc(c.signs[code])}»</div>`).join('')}</div>` : ''}
            ${c.description ? `<p class="small muted" style="margin-top:12px;white-space:pre-wrap">${esc(c.description)}</p>` : ''}
            ${channelFacts(c)}
          </div></div>
        </div>
        ${growthChart(M.snapshots.get(id) || [])}
        <div class="grid g-half section">
          <div class="card"><div class="card-head"><h2>Администраторы и активные авторы</h2></div><div class="card-body"><ul class="list-plain">
            ${admins.map(a => `<li><a href="#participant/${a.person_id}">${esc(personName(M, a.person_id))}</a><span class="chip info">${esc(ROLE_RU[a.role] || a.role)}</span></li>`).join('')}
            ${authors.filter(([pid]) => !admins.some(a => a.person_id === pid)).map(([pid, n]) => `<li><a href="#participant/${pid}">${esc(personName(M, pid))}</a><span class="small muted">${num(n)} сообщ.</span></li>`).join('')}
            ${!admins.length && !authors.length ? '<li class="muted">Нет данных</li>' : ''}</ul></div></div>
          <div class="card"><div class="card-head"><h2>Связанные источники</h2><span class="sub">общие реквизиты и участники</span></div><div class="card-body"><ul class="list-plain">
            ${linked.map(l => `<li><span><a href="#source/${l.id}">${esc(l.title)}</a><br><span class="small muted">${esc(l.shared.slice(0, 4).join(', '))}${l.shared.length > 4 ? '…' : ''}</span></span><span class="chip">${l.count}</span></li>`).join('') || '<li class="muted">Не найдено</li>'}</ul></div></div>
        </div>
        ${idents.length ? `<div class="card section"><div class="card-head"><h2>Реквизиты в сообщениях</h2></div>${identTable(M, idents, 'src-id-' + id)}</div>` : ''}
        <div class="section"><div class="page-head"><h2>Публикации с признаками (${num(posts.length)})</h2><a href="#monitoring" data-src="${id}">Открыть в мониторинге →</a></div>
          <div class="posts">${posts.slice(0, state.srcPosts).map(m => postCard(M, m, { noSource: true })).join('') || '<div class="card empty">Нет</div>'}</div>
          ${posts.length > state.srcPosts ? `<div style="text-align:center;margin-top:16px"><button class="btn" data-action="src-more">Показать ещё</button></div>` : ''}</div>`;
    },

    participants(M) {
      const f = state.part, q = f.q.trim().toLowerCase();
      const all = [...M.persons.values()];
      const list = all.filter(p => (!f.lvl || p.level === f.lvl) && (!q || personName(M, p.id).toLowerCase().includes(q)));
      const cnt = l => all.filter(p => p.level === l).length;
      return `
        <div class="page-head"><div><div class="eyebrow">Анализ коммуникаций и оценка риска</div><h1>Участники</h1>
          <p class="desc">Профиль риска по совокупности признаков (модель A): администрирование, призывы вложить, вербовка, реферальные ссылки, привлечённые участники, заявления о выплатах. Один признак уровень не определяет.</p></div></div>
        <div class="grid g-kpi">
          ${kpi('Высокий риск', num(cnt('HIGH')), '≥60 баллов и ≥3 группы признаков', 'danger')}
          ${kpi('Средний риск', num(cnt('MEDIUM')), '≥30 баллов и ≥2 группы признаков', 'warning')}
          ${kpi('Низкий', num(cnt('LOW')), 'единичные признаки или их нет')}
        </div>
        <div class="card section"><div class="card-head"><div class="toolbar" id="part-filters">
            <input type="search" name="q" value="${esc(f.q)}" placeholder="@имя или имя">
            <select name="lvl"><option value="">Все уровни</option>${['HIGH', 'MEDIUM', 'LOW'].map(l => `<option value="${l}" ${f.lvl === l ? 'selected' : ''}>${LEVEL_RU[l]}</option>`).join('')}</select>
          </div><span class="sub">${num(list.length)}</span></div>
          ${sortTable('part', [
            { key: 'name', label: 'Участник', sort: p => personName(M, p.id).toLowerCase(), html: p => `<a href="#participant/${p.id}">${esc(personName(M, p.id))}</a>${p.is_bot ? ' <span class="chip">бот</span>' : ''}${p.notes.length ? `<div class="small muted">${esc(p.notes.join('; '))}</div>` : ''}` },
            { key: 'points', label: 'Риск', num: true, html: p => riskBadge(p.level, p.points) },
            { key: 'suspCount', label: 'С признаками', num: true, html: p => num(p.suspCount) },
            { key: 'posts', label: 'Сообщений', num: true, html: p => num(p.posts) },
            { key: 'groups', label: 'Чатов', num: true, html: p => num(p.groups) },
            { key: 'adminGroups', label: 'Админ', num: true, html: p => num(p.adminGroups) },
            { key: 'recruit', label: 'Вербовка', num: true, html: p => num(p.recruit) },
          ], list, { sortKey: 'points', href: p => '#participant/' + p.id })}</div>`;
    },

    participant(M, id) {
      const p = M.persons.get(id);
      if (!p) return notFound('Участник не найден');
      const msgs = (M.bySender.get(id) || []).filter(m => !m.service).sort((a, b) => b.risk - a.risk || b.d - a.d);
      const mem = M.membersByPerson.get(id) || [];
      const idents = new Map();
      for (const m of msgs) for (const i of M.identsByMsg.get(m.id) || []) idents.set(i, (idents.get(i) || 0) + 1);
      return `
        <div class="page-head"><div><div class="eyebrow">Профиль участника</div><h1>${esc(personName(M, id))}</h1>
          <p class="desc">${esc([p.first_name, p.last_name].filter(Boolean).join(' '))}${p.username ? ` · <a href="https://t.me/${esc(p.username)}" target="_blank" rel="noopener noreferrer">t.me/${esc(p.username)}</a>` : ''}${p.phone ? ` · телефон <span class="mono">${esc(fmtPhone(p.phone))}</span>` : ''}${p.is_bot ? ' · бот' : ''}</p></div>
          <div class="toolbar">${riskBadge(p.level, p.points + ' / 100')}${flagChips(p.extra)}${reviewButtons('person', id, 'profile')}</div></div>
        <div class="grid g-2">
          <div class="card"><div class="card-head"><div><h2>Основания оценки</h2><div class="sub">Автоматический вывод · требует проверки сотрудником</div></div></div><div class="card-body">
            ${p.reasons.length ? `<ul class="reasons">${p.reasons.map(r => `<li>${esc(r)}</li>`).join('')}</ul>` : '<p class="muted">Признаков не выявлено.</p>'}
            ${p.notes.length ? `<div class="chips" style="margin-top:12px">${p.notes.map(n => `<span class="chip warning">${esc(n)}</span>`).join('')}</div>` : ''}
          </div></div>
          <div class="card"><div class="card-head"><h2>Сведения</h2></div><div class="card-body"><dl class="kv">
            <dt>Сообщений</dt><dd>${num(p.posts)} (с признаками ${num(p.suspCount)})</dd>
            <dt>Добавил участников</dt><dd>${num(p.invited)}</dd>
            <dt>Впервые замечен</dt><dd>${fmtDT(parseDate(p.first_seen))}</dd>
            <dt>Последняя активность</dt><dd>${fmtDT(parseDate(p.last_seen))}</dd>
            ${p.bio ? `<dt>О себе</dt><dd>${esc(p.bio)}</dd>` : ''}
          </dl></div></div>
        </div>
        <div class="grid g-half section">
          <div class="card"><div class="card-head"><h2>Чаты (${mem.length})</h2></div><div class="card-body"><ul class="list-plain">
            ${mem.map(x => { const c = M.channels.get(x.channel_id); return c ? `<li><a href="#source/${c.id}">${esc(c.title)}</a><span class="toolbar"><span class="chip ${x.role !== 'member' ? 'info' : ''}">${esc(ROLE_RU[x.role] || x.role)}</span>${riskBadge(c.level)}</span></li>` : ''; }).join('') || '<li class="muted">Нет данных</li>'}</ul></div></div>
          <div class="card"><div class="card-head"><h2>Реквизиты в его сообщениях</h2></div><div class="card-body"><ul class="list-plain">
            ${[...idents].sort((a, b) => b[1] - a[1]).map(([i, n]) => { const x = M.identifiers.get(i); return x ? `<li><a class="mono" href="#identifier/${i}">${esc(x.value_normalized)}</a><span class="small muted">${esc(KINDS[x.kind] || x.kind)} · ${n}</span></li>` : ''; }).join('') || '<li class="muted">Нет</li>'}</ul></div></div>
        </div>
        <div class="section"><div class="page-head"><h2>Сообщения (${num(msgs.length)})</h2></div>
          <div class="posts">${msgs.slice(0, 50).map(m => postCard(M, m, { short: true })).join('') || '<div class="card empty">Нет сообщений</div>'}</div>
          ${msgs.length > 50 ? '<p class="muted">Показаны 50 сообщений с наибольшей вероятностью признаков.</p>' : ''}</div>`;
    },

    identifiers(M) {
      return `
        <div class="page-head"><div><div class="eyebrow">Анализ коммуникаций</div><h1>Реквизиты</h1>
          <p class="desc">Ссылки, боты, кошельки, телефоны и реферальные коды, найденные в сообщениях скриптом. Один реквизит в разных чатах — признак связи между ними.</p></div></div>
        <div class="card">${identTable(M, [...M.identifiers.values()], 'ids', 100)}</div>`;
    },

    identifier(M, id) {
      const x = M.identifiers.get(id);
      if (!x) return notFound('Реквизит не найден');
      const msgs = (M.occByIdent.get(id) || []).map(o => M.messages.get(o.message_id)).filter(Boolean).sort((a, b) => b.risk - a.risk || b.d - a.d);
      const chats = new Set(msgs.map(m => m.channel_id));
      return `
        <div class="page-head"><div><div class="eyebrow">Реквизит · ${esc(KINDS[x.kind] || x.kind)}</div><h1 class="mono" style="font-size:18px">${esc(x.value_normalized)}</h1>
          <p class="desc">Впервые: ${fmtDT(parseDate(x.first_seen))} · упоминаний: ${num(msgs.length)} · чатов: ${chats.size}</p></div></div>
        <div class="posts">${msgs.slice(0, 100).map(m => postCard(M, m, { short: true })).join('') || '<div class="card empty">Нет сообщений</div>'}</div>`;
    },

    queue(M) {
      const admin = D.role === 'admin';
      const w = (D.ctrl.worker_state.find(x => x.key === 'collector') || {});
      const seen = parseDate(w.updated_at);
      const online = seen && Date.now() - seen < 3 * 60e3;
      const val = json(w.value) || {};
      const q = D.ctrl.chat_queue;
      const cnt = s => q.filter(r => r.status === s).length;
      const sets = new Map(D.ctrl.chat_settings.map(s => [s.channel_id, s]));
      const statusAll = countBy(M.content, m => m.channel_id + ':' + m.filter_status);
      const chats = [...M.channels.values()].filter(isTg).map(c => {  // группы WhatsApp выбираются в разделе WhatsApp
        const s = sets.get(c.id) || { priority: 2, enabled: true };
        const snaps = M.snapshots.get(c.id) || [];
        const st = k => statusAll.get(c.id + ':' + k) || 0;
        return { ...c, prio: s.priority, enabled: s.enabled, pending: st('pending'), queued: st('queued'), done: st('done'), skipped: st('skipped'),
          snaps: snaps.length, parse: reviewsFor('channel', c.id, 'parse') };
      });
      const prioSel = (cur, attr) => `<select ${attr} ${admin ? '' : 'disabled'}>${[1, 2, 3].map(p => `<option value="${p}" ${+cur === p ? 'selected' : ''}>${PRIORITY[p]}</option>`).join('')}</select>`;
      const actions = r => !admin ? '' : [
        r.status === 'new' ? `<button class="btn sm primary" data-q="${r.id}:approved">Вступить</button><button class="btn sm" data-q="${r.id}:rejected">Отклонить</button>` : '',
        r.status === 'failed' || r.status === 'rejected' ? `<button class="btn sm" data-q="${r.id}:approved">Повторить</button>` : '',
        r.status === 'approved' ? `<button class="btn sm" data-q="${r.id}:rejected">Отменить</button>` : '',
      ].join(' ');
      return `
        <div class="page-head"><div><div class="eyebrow">Управление сбором</div><h1>Очередь сбора</h1>
          <p class="desc">Добавьте ссылку на открытый или закрытый чат — аккаунт мониторинга вступит в него и начнёт собирать.
          Ссылки на чаты, найденные в сообщениях, попадают сюда сами. Вступления идут по одному с паузой, не больше лимита в сутки — так Telegram не блокирует аккаунт.</p></div></div>
        <div class="grid g-kpi">
          ${kpi('Сборщик', `<span class="dot ${online ? 'ok' : 'err'}"></span>${online ? 'на связи' : 'не на связи'}`, seen ? `последний раз ${fmtDT(seen)}${val.mode ? ' · ' + esc(val.mode) : ''}` : 'ещё не выходил на связь', online ? 'blue' : 'danger')}
          ${kpi('Ждут решения', num(cnt('new')), 'найденные или предложенные аналитиками', 'warning')}
          ${kpi('В очереди на вступление', num(cnt('approved') + cnt('joining')), `вступил: ${num(cnt('joined'))} · заявок: ${num(cnt('requested'))}`, 'cyan')}
          ${kpi('Ошибки', num(cnt('failed')), 'недействительные ссылки, закрытые чаты, лимиты')}
        </div>
        <form class="card section" id="add-chat"><div class="card-head"><div><h2>Добавить чат</h2>
          <div class="sub">${admin ? 'Чат сразу встаёт в очередь на вступление.' : 'Ваша роль — аналитик: чат будет предложен, вступление одобрит администратор.'}</div></div></div>
          <div class="card-body filters" style="grid-template-columns:3fr 1fr 2fr auto">
            <label class="field">Ссылка на чат или канал<input type="text" name="link" required placeholder="https://t.me/имя, @имя или https://t.me/+приглашение"></label>
            <label class="field">Приоритет<select name="priority">${[1, 2, 3].map(p => `<option value="${p}" ${p === 2 ? 'selected' : ''}>${PRIORITY[p]}</option>`).join('')}</select></label>
            <label class="field">Почему (необязательно)<input type="text" name="reason" maxlength="300" placeholder="например: реклама в группе X"></label>
            <button class="btn primary" type="submit">${icon('plus')} Добавить</button>
          </div></form>
        <div class="card section"><div class="card-head"><div><h2>Очередь вступлений</h2><div class="sub">сначала ждущие, затем по приоритету</div></div><span class="sub">${num(q.length)}</span></div>
          ${sortTable('cq', [
            { key: 'target', label: 'Чат', sort: r => r.target, html: r => `<span class="mono">${esc(r.target)}</span>${r._test ? ' <span class="chip warning">тест</span>' : r._wait ? ' <span class="chip warning">ждёт отправки</span>' : ''}${r.title ? `<div>${esc(r.title)}</div>` : ''}${r.reason ? `<div class="small muted">${esc(r.reason)}</div>` : ''}` },
            { key: 'status', label: 'Статус', sort: r => ['new', 'approved', 'joining', 'requested', 'joined', 'failed', 'rejected'].indexOf(r.status),
              html: r => `<span class="chip ${(Q_STATUS[r.status] || ['', ''])[1]}">${esc((Q_STATUS[r.status] || [r.status])[0])}</span>${r.error ? `<div class="small muted">${esc(r.error)}</div>` : ''}` },
            { key: 'priority', label: 'Приоритет', html: r => ['joined', 'rejected'].includes(r.status) ? esc(PRIORITY[r.priority]) : prioSel(r.priority, `data-qprio="${r.id}"`) },
            { key: 'source', label: 'Откуда', html: r => r.source === 'found' ? `найден${r.found_in_channel_id && M.channels.get(r.found_in_channel_id) ? ` в <a href="#source/${r.found_in_channel_id}">${esc(M.channels.get(r.found_in_channel_id).title)}</a>` : ''}` : `добавил ${esc(r.requested_by || '')}` },
            { key: 'created_at', label: 'Когда', html: r => fmtDT(parseDate(r.created_at)) },
            { key: 'act', label: '', sort: () => 0, html: actions },
          ], q, { sortKey: 'status', sortDir: 1 })}</div>
        <div class="card section"><div class="card-head"><div><h2>Сбор по чатам</h2><div class="sub">Приоритет — порядок сбора; пауза — чат не собирается${admin ? '' : ' (меняет администратор)'}</div></div></div>
          ${sortTable('cs', [
            { key: 'title', label: 'Чат', sort: c => (c.title || '').toLowerCase(), html: c => `<a href="#source/${c.id}">${esc(c.title)}</a><div class="small muted">собран ${fmtDT(parseDate(c.last_parsed_at))}</div>` },
            { key: 'prio', label: 'Приоритет', html: c => prioSel(c.prio, `data-cprio="${c.id}"`) },
            { key: 'enabled', label: 'Сбор', html: c => `<label class="toolbar small"><input type="checkbox" data-cen="${c.id}" ${c.enabled ? 'checked' : ''} ${admin ? '' : 'disabled'}> ${c.enabled ? 'идёт' : 'на паузе'}</label>` },
            { key: 'posts', label: 'Сообщений', num: true, html: c => num(c.posts) },
            { key: 'done', label: 'Проверено AI', num: true, html: c => num(c.done) },
            { key: 'queued', label: 'Ждёт AI', num: true, html: c => num(c.queued + c.pending) },
            { key: 'skipped', label: 'Отсеяно', num: true, html: c => num(c.skipped) },
            { key: 'parse', label: 'Качество сбора', sort: c => c.parse.length, html: c => reviewButtons('channel', c.id, 'parse') },
          ], chats, { sortKey: 'prio', sortDir: 1 })}</div>`;
    },

    quality(M) {
      const all = D.ctrl.reviews;
      const ai = all.filter(r => r.aspect === 'ai');
      const conf = ai.filter(r => r.verdict === 'confirm').length, ref = ai.filter(r => r.verdict === 'refute').length;
      const parse = all.filter(r => r.aspect === 'parse' && r.stars);
      const avg = parse.length ? (parse.reduce((s, r) => s + r.stars, 0) / parse.length).toFixed(1) : '—';
      const target = r => {
        if (r.target_type === 'message') { const m = M.messages.get(r.target_id); return m ? `<a href="#source/${m.channel_id}">${esc(M.channels.get(m.channel_id)?.title || '')}</a>: ${esc((m.text || '').slice(0, 120))}${m.msg_class ? `<div class="small muted">AI: ${esc(CLASSES[m.auto_class || m.msg_class] || m.msg_class)}, ${pct(m.class_confidence)}</div>` : ''}` : 'сообщение #' + r.target_id; }
        if (r.target_type === 'channel') return `<a href="#source/${r.target_id}">${esc(M.channels.get(r.target_id)?.title || 'источник #' + r.target_id)}</a>`;
        return `<a href="#participant/${r.target_id}">${esc(personName(M, r.target_id))}</a>`;
      };
      return `
        <div class="page-head"><div><div class="eyebrow">Контроль качества</div><h1>Оценки сотрудников</h1>
          <p class="desc">Ответы сотрудников на выводы AI, профили участников и качество сбора по источникам. Вывод с оценкой «ошибка» не участвует в расчёте риска, признаках и уведомлениях; новая оценка «верно» возвращает его.</p></div></div>
        <div class="grid g-kpi">
          ${kpi('Всего оценок', num(all.length), `сотрудников: ${new Set(all.map(r => r.reviewer)).size}`, 'blue')}
          ${kpi('Выводы AI подтверждены', ai.length ? pct(conf / ai.length) : '—', `верно ${conf} · ошибка ${ref} · не уверен ${ai.length - conf - ref}`, 'cyan')}
          ${kpi('Качество сбора', avg === '—' ? '—' : '★ ' + avg, `оценок источников: ${parse.length}`, 'warning')}
        </div>
        <div class="card section"><div class="card-head"><h2>Ответы</h2></div>
          ${sortTable('rv', [
            { key: 'created_at', label: 'Когда', html: r => fmtDT(parseDate(r.created_at)) },
            { key: 'reviewer', label: 'Сотрудник', html: r => esc(r.reviewer || '') + (r._test ? ' <span class="chip warning">тест</span>' : r._wait ? ' <span class="chip warning">ждёт отправки</span>' : '') },
            { key: 'aspect', label: 'Что оценено', html: r => esc(ASPECT[r.aspect] || r.aspect) },
            { key: 'target', label: 'Объект', sort: r => r.target_id, html: target },
            { key: 'verdict', label: 'Ответ', sort: r => r.verdict || r.stars, html: r => (r.verdict ? `<span class="chip ${VERDICT[r.verdict][1]}">${VERDICT[r.verdict][0]}</span>` : '') + (r.stars ? `<span class="chip">★ ${r.stars}</span>` : '') },
            { key: 'comment', label: 'Комментарий', html: r => esc(r.comment || '') },
          ], all, { sortKey: 'created_at' })}</div>`;
    },

    account() {
      return `
        <div class="page-head"><div><div class="eyebrow">Учётная запись</div><h1>${esc(session?.email || '')}</h1></div></div>
        <div class="grid g-half">
          <form class="card" id="pw-form"><div class="card-head"><h2>Смена пароля</h2></div><div class="card-body" style="display:grid;gap:12px">
            <label class="field">Новый пароль (не короче 10 символов)<input type="password" name="p1" autocomplete="new-password" required minlength="10"></label>
            <label class="field">Повторите<input type="password" name="p2" autocomplete="new-password" required minlength="10"></label>
            <div><button class="btn primary" type="submit">Сменить пароль</button></div></div></form>
          <div class="card"><div class="card-head"><h2>Подключение</h2></div><div class="card-body"><dl class="kv">
            <dt>База</dt><dd class="mono">${esc(BASE.replace(/^https:\/\//, ''))}</dd><dt>Схема</dt><dd class="mono">${esc(CFG.schema)}</dd>
            <dt>Загружено</dt><dd>${fmtDT(D.loadedAt)}</dd><dt>Сообщений</dt><dd>${num(D.rows.messages.size)}</dd></dl>
            <p class="small muted">Тестовый режим: <b>${testMode() ? 'включён' : 'выключен'}</b> — ${testMode() ? 'изменения с сайта не попадают в БД' : 'изменения с сайта сохраняются в БД'}.
              <button class="btn sm" data-action="${testMode() ? 'test-off' : 'test-on'}">${testMode() ? 'Выключить' : 'Включить'}</button></p>
            <p class="small muted">Сессия хранится только в этой вкладке. Доступ к данным даёт администратор командой <span class="mono">tg.py web-user</span>.</p>
            <button class="btn" data-action="logout">${icon('logout')} Выйти</button></div></div>
        </div>`;
    },
  };

  /** Отметки Telegram о чате или человеке: scam и fake ставит сам Telegram по жалобам. */
  function flagChips(extra) {
    const x = json(extra) || {};
    return [x.scam ? '<span class="chip danger">Telegram: SCAM</span>' : '', x.fake ? '<span class="chip danger">Telegram: FAKE</span>' : '',
      x.verified ? '<span class="chip success">подтверждён Telegram</span>' : ''].join('');
  }

  function channelFacts(c) {
    const x = json(c.extra) || {};
    const rows = [
      x.created ? ['Создан', fmtDate(parseDate(x.created))] : null,
      x.online_count ? ['Онлайн при сборе', num(x.online_count)] : null,
      x.admins_count ? ['Администраторов', num(x.admins_count)] : null,
      x.linked_chat_id ? ['Обсуждение', 'есть связанная группа (комментарии)'] : null,
      x.slowmode_seconds ? ['Медленный режим', x.slowmode_seconds + ' с'] : null,
      x.join_request ? ['Вступление', 'по заявке'] : null,
      x.noforwards ? ['Пересылка', 'запрещена'] : null,
      x.usernames ? ['Другие имена', x.usernames.map(u => '@' + u).join(', ')] : null,
    ].filter(Boolean);
    return rows.length ? `<dl class="kv" style="margin-top:12px">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : '';
  }

  function growthChart(snaps) {
    const pts = snaps.filter(s => s.participants_count != null);
    if (pts.length < 2) return pts.length ? `<p class="small muted section">Число участников: ${num(pts[0].participants_count)} на ${fmtDT(parseDate(pts[0].captured_at))}. Динамика появится после следующих проходов сбора.</p>` : '';
    const W = 720, H = 140, L = 46, B = 20;
    const vals = pts.map(s => s.participants_count), min = Math.min(...vals), max = Math.max(...vals), span = Math.max(1, max - min);
    const x = i => L + (i / (pts.length - 1)) * (W - L - 10), y = v => H - B - ((v - min) / span) * (H - B - 12);
    const first = vals[0], last = vals[vals.length - 1], d = first ? ((last - first) / first) * 100 : 0;
    return `<div class="card section"><div class="card-head"><div><h2>Число участников</h2><div class="sub">по проходам сбора · ${num(first)} → ${num(last)} (${d >= 0 ? '+' : ''}${d.toFixed(1)}%)</div></div></div>
      <div class="card-body"><svg class="chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="Число участников по проходам сбора">
        <line class="grid-line" x1="${L}" x2="${W}" y1="${y(min)}" y2="${y(min)}"/><line class="grid-line" x1="${L}" x2="${W}" y1="${y(max)}" y2="${y(max)}"/>
        <text class="axis" x="${L - 6}" y="${y(min) + 3}" text-anchor="end">${num(min)}</text><text class="axis" x="${L - 6}" y="${y(max) + 3}" text-anchor="end">${num(max)}</text>
        <polyline fill="none" stroke="var(--blue)" stroke-width="2" points="${pts.map((s, i) => `${x(i)},${y(s.participants_count)}`).join(' ')}"/>
        ${pts.map((s, i) => `<circle cx="${x(i)}" cy="${y(s.participants_count)}" r="3" fill="var(--blue)"><title>${fmtDT(parseDate(s.captured_at))}: ${num(s.participants_count)}</title></circle>`).join('')}
      </svg></div></div>`;
  }

  function sourcesTable(M, list, id, size) {
    return sortTable(id, [
      { key: 'title', label: 'Источник', sort: c => (c.title || '').toLowerCase(), html: c => `<a href="#source/${c.id}">${esc(c.title)}</a><div class="small muted">${!isTg(c) ? 'WhatsApp' : c.username ? '@' + esc(c.username) : 'закрытый'} · ${esc(TYPE_RU[c.type] || c.type)}</div>` },
      { key: 'score', label: 'Риск', num: true, html: c => riskBadge(c.level, Math.round(c.score * 100)) },
      { key: 'signs', label: 'Признаки', sort: c => c.signCodes.length, html: c => esc(c.signCodes.join(', ') || '—') },
      { key: 'suspCount', label: 'С признаками', num: true, html: c => num(c.suspCount) },
      { key: 'posts', label: 'Публикаций', num: true, html: c => num(c.posts) },
      { key: 'participants_count', label: 'Участников', num: true, sort: c => c.participants_count || 0, html: c => num(c.participants_count) },
      { key: 'category', label: 'Основной класс', html: c => esc(CLASSES[c.category] || c.category) },
    ], list, { sortKey: 'score', href: c => '#source/' + c.id, pageSize: size || 50 });
  }

  function identTable(M, list, id, size) {
    const info = x => {
      const occ = M.occByIdent.get(x.id) || [];
      const msgs = occ.map(o => M.messages.get(o.message_id)).filter(Boolean);
      return { n: occ.length, chats: new Set(occ.map(o => o.channel_id).filter(Boolean)).size, risk: msgs.length ? Math.max(...msgs.map(m => m.risk)) : 0 };
    };
    const rows = list.map(x => Object.assign({}, x, info(x)));
    return sortTable(id, [
      { key: 'value_normalized', label: 'Значение', html: x => `<a class="mono" href="#identifier/${x.id}">${esc(x.value_normalized)}</a>` },
      { key: 'kind', label: 'Тип', html: x => esc(KINDS[x.kind] || x.kind) },
      { key: 'n', label: 'Упоминаний', num: true, html: x => num(x.n) },
      { key: 'chats', label: 'Чатов', num: true, html: x => num(x.chats) },
      { key: 'risk', label: 'Макс. вероятность', num: true, html: x => (x.risk ? pct(x.risk) : '—') },
      { key: 'first_seen', label: 'Впервые', html: x => fmtDate(parseDate(x.first_seen)) },
    ], rows, { sortKey: 'n', href: x => '#identifier/' + x.id, pageSize: size || 50 });
  }

  /** Общие сервисы: ими пользуются все, поэтому одинаковый Zoom или YouTube — не связь между чатами (тот же список — SKIP в tg/serpin_tg/sites.py).
      Конкретная встреча, документ или приглашение (ссылка с адресом после домена) связью остаётся; ролики — нет. */
  const COMMON_HOST = /(^|\.)(t\.me|telegram\.(me|org)|telegra\.ph|wa\.me|whatsapp\.com|youtube\.com|youtu\.be|instagram\.com|facebook\.com|fb\.com|tiktok\.com|vk\.(com|ru)|vkontakte\.ru|ok\.ru|dzen\.ru|x\.com|twitter\.com|google\.[a-z.]+|goo\.gl|bit\.ly|clck\.ru|apple\.com|linktr\.ee|yandex\.[a-z]+|gov\.kz|wikipedia\.org|zoom\.us|discord\.(gg|com)|teams\.microsoft\.com|mail\.ru|binance\.com|bybit\.com|uniswap\.org|metamask\.io|trustwallet\.com|tronscan\.org|etherscan\.io|bscscan\.com|coinmarketcap\.com|capcut(?:share)?\.com)$/i;
  const VIDEO_HOST = /(^|\.)(youtube\.com|youtu\.be|instagram\.com|tiktok\.com)$/i;
  function isCommon(x) {
    if (!x || !['domain', 'url'].includes(x.kind)) return false;
    const v = String(x.value_normalized || ''), h = hostOf(v);
    if (!h || !COMMON_HOST.test(h)) return false;
    return x.kind === 'domain' || VIDEO_HOST.test(h) || v.replace(/^\w+:\/\//, '').replace(/^[^/]*\/?/, '').length < 3;
  }
  function linkedSources(M, id) {
    const mi = new Set([...(M.identsByChannel.get(id) || [])].filter(i => !isCommon(M.identifiers.get(i))));
    const mp = new Set((M.membersByChannel.get(id) || []).map(x => x.person_id));
    const out = [];
    for (const c of M.channels.values()) {
      if (c.id === id) continue;
      const si = [...(M.identsByChannel.get(c.id) || [])].filter(i => mi.has(i));
      const sp = (M.membersByChannel.get(c.id) || []).map(x => x.person_id).filter(p => mp.has(p));
      if (si.length || sp.length) out.push({ id: c.id, title: c.title, count: si.length + sp.length,
        shared: si.map(i => M.identifiers.get(i)?.value_normalized).concat(sp.map(p => personName(M, p))) });
    }
    return out.sort((a, b) => b.count - a.count);
  }

  /** Ручные правки досье (dossier_edits) поверх автоматических данных канала и участника. Исходное хранится в _auto. */
  const OVERRIDABLE = { channel: ['title', 'description', 'city', 'username', 'type'], person: ['first_name', 'last_name', 'username', 'bio', 'phone'] };
  function edits(type, id) { return (D.ctrl.dossier_edits.find(e => e.target_type === type && Number(e.target_id) === Number(id)) || {}).data || {}; }
  function applyOverrides(M) {
    if (!M) return;
    for (const [type, map] of [['channel', M.channels], ['person', M.persons]]) {
      for (const x of map.values()) {
        if (x._auto) { Object.assign(x, x._auto); delete x._auto; delete x.manual; }
        const e = edits(type, x.id);
        const keys = OVERRIDABLE[type].filter(k => e[k] != null && e[k] !== '');
        if (keys.length || e.risk_level) {
          x._auto = Object.fromEntries(keys.map(k => [k, x[k]]));
          keys.forEach(k => { x[k] = e[k]; });
          x.manual = { keys, risk_level: e.risk_level || null, risk_reason: e.risk_reason || null };
        }
      }
    }
  }

  const notFound = t => `<div class="card empty"><h2>${esc(t)}</h2><p><a href="#overview">На сводку</a></p></div>`;

  /* ================= экспорт CSV ================= */
  function exportCsv() {
    const M = D.m, f = state.mon;
    const rows = M.content.filter(m => f.all || m.susp).sort((a, b) => b.d - a.d);
    const head = ['дата', 'источник', 'автор', 'класс', 'вероятность', 'признаки', 'текст', 'ссылка'];
    const q = v => '"' + String(v ?? '').replace(/"/g, '""') + '"';
    const lines = rows.map(m => [m.d ? m.d.toISOString() : '', M.channels.get(m.channel_id)?.title, personName(M, m.sender_person_id), CLASSES[m.msg_class] || m.msg_class || '',
      m.class_confidence ?? '', Object.entries(m.ai_signs || {}).map(([k, v]) => `${k}: ${v}`).join(' | '), m.text, link(M, m) || ''].map(q).join(';'));
    const blob = new Blob(['﻿' + head.map(q).join(';') + '\n' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = `serpin-publications-${dayKey(new Date())}.csv`; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  /* ================= каркас, маршруты, события ================= */
  // меню по модулям ТЗ; новые разделы добавляют файлы js/*.js через SERPIN.page()
  // Меню — 6 разделов; подразделы раздела — кнопками-вкладками вверху страницы. [id раздела, название, иконка, подразделы]
  const NAV = [
    ['overview', 'Главная', 'overview', [['overview', 'Главная']]],
    ['monitoring', 'Telegram', 'monitoring', [['monitoring', 'Публикации с признаками'], ['sources', 'Каналы и группы'], ['queue', 'Очередь чатов']], 'Соцсети'],
    ['whatsapp', 'WhatsApp', 'whatsapp', [['whatsapp', 'WhatsApp']]],
    ['facebook', 'Facebook', 'facebook', [['facebook', 'Facebook']]],
    ['aiqueue', 'Очередь анализа', 'ai', [['aiqueue', 'Очередь на анализ']], 'Анализ'],
    ['graph', 'Связи', 'graph', [['graph', 'Граф связей'], ['participants', 'Участники'], ['identifiers', 'Реквизиты']]],
    ['dossiers', 'Досье', 'dossiers', [['dossiers', 'Проекты и досье'], ['sites', 'Сайты проектов'], ['registries', 'Проверка по реестрам']]],
    ['alerts', 'Уведомления', 'alerts', [['alerts', 'Уведомления'], ['priority', 'Кого проверять первым'], ['analytics', 'Аналитика']]],
    ['accounts', 'Вход в аккаунты', 'key', [['accounts', 'Вход в аккаунты']], 'Управление'],
    ['quality', 'Управление', 'quality', [['quality', 'Оценки сотрудников'], ['audit', 'Журнал действий'], ['account', 'Учётная запись']]],
  ];
  /** Раздел меню, к которому относится страница (досье канала → «Мониторинг» и т.д.). */
  const groupOf = name => NAV.find(g => g[3].some(([id]) => id === (SECTION[name] || name))) || NAV[0];
  const SECTION = { source: 'sources', participant: 'participants', identifier: 'identifiers', project: 'dossiers', social: 'dossiers' };
  const TITLES = { overview: 'Сводка', monitoring: 'Telegram', sources: 'Каналы Telegram', source: 'Досье канала', participants: 'Участники', participant: 'Участник', identifiers: 'Реквизиты', identifier: 'Реквизит', queue: 'Очередь сбора', quality: 'Контроль качества', account: 'Учётная запись' };
  const ROLE_NAME = { admin: 'администратор', analyst: 'аналитик' };

  /** Как в сборщике (control.normalize_target): t.me/имя, @имя → @имя; t.me/+хеш, t.me/joinchat/хеш → +хеш. */
  function normalizeTarget(link) {
    const s = String(link || '').trim();
    let m = s.match(/^(?:https?:\/\/)?(?:t\.me|telegram\.me)\/(?:joinchat\/|\+)([\w-]{8,})\/?$/i);
    if (m) return '+' + m[1];
    m = s.match(/^(?:https?:\/\/)?(?:t\.me|telegram\.me)\/([A-Za-z][A-Za-z0-9_]{3,31})(?:\/\d+)?\/?(?:\?.*)?$/i) || s.match(/^@?([A-Za-z][A-Za-z0-9_]{3,31})$/);
    if (m && !['joinchat', 'addstickers', 'share', 'proxy', 'socks', 'addlist', 'c'].includes(m[1].toLowerCase())) return '@' + m[1].toLowerCase();
    return null;
  }

  /** #имя, #имя/123, #имя/подраздел, #имя/подраздел/123 */
  function route() {
    const [name, a, b] = location.hash.replace(/^#\/?/, '').split('/');
    const isNum = v => v != null && /^-?\d+$/.test(v);
    return { name: name || 'overview', id: isNum(a) ? Number(a) : isNum(b) ? Number(b) : null, sub: isNum(a) ? null : a || null };
  }

  function setStatus() {
    const el = $('#conn');
    if (!el) return;
    const cls = D.loading ? 'busy' : D.error ? 'err' : D.loadedAt ? 'ok' : '';
    const txt = D.loading ? 'Загрузка данных…' : D.error ? 'Ошибка загрузки' : D.loadedAt ? 'Обновлено ' + D.loadedAt.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }) : '—';
    el.innerHTML = `<span class="dot ${cls}"></span>${esc(txt)}`;
  }

  function shell(r, body) {
    const M = D.m;
    const counts = M ? { monitoring: M.content.filter(m => m.susp).length, sources: [...M.channels.values()].filter(isTg).length, participants: [...M.persons.values()].filter(p => p.level !== 'LOW').length, identifiers: M.identifiers.size,
      queue: D.ctrl.chat_queue.filter(r => r.status === 'new' || r.status === 'approved').length || null, quality: D.ctrl.reviews.length || null,
      whatsapp: (D.ctrl.social_sources.filter(x => x.platform === 'whatsapp').length + [...M.channels.values()].filter(x => !isTg(x)).length) || null, facebook: D.ctrl.social_sources.filter(x => x.platform === 'facebook').length || null,
      dossiers: D.ctrl.projects.length || null, alerts: unreadAlerts().length || null } : {};
    const grp = groupOf(r.name), page = SECTION[r.name] || r.name;
    const pageLabel = (grp[3].find(([id]) => id === page) || [])[1] || TITLES[r.name] || '';
    const crumbs = `<a href="#${grp[0]}">${esc(grp[1])}</a>${grp[3].length > 1 ? ` / ${SECTION[r.name] ? `<a href="#${page}">${esc(pageLabel)}</a> / ${esc(TITLES[r.name] || '')}` : esc(pageLabel)}` : ''}`;
    counts.aiqueue = M ? M.content.filter(m => m.filter_status === 'queued').length || null : null;
    const gcount = g => g[3].reduce((s, [id]) => s + (['alerts', 'queue', 'aiqueue', 'whatsapp', 'facebook'].includes(id) ? counts[id] || 0 : 0), 0) || null;
    const tabs = grp[3].length > 1 ? `<nav class="sec-tabs">${grp[3].map(([id, t]) => `<a href="#${id}" class="${page === id ? 'on' : ''}">${icon(id === 'account' ? 'account' : id)}${esc(t)}${counts[id] ? `<span class="count">${num(counts[id])}</span>` : ''}</a>`).join('')}</nav>` : '';
    return `<div class="layout">
      <aside class="side" id="side">
        <a class="brand" href="#overview">${LOGO}<span>Система раннего выявления финансовых пирамид</span></a>
        ${H.accountsButton ? H.accountsButton() : ''}
        <nav class="nav nav-big">${NAV.map(g => `${g[4] ? `<div class="nav-label">${esc(g[4])}</div>` : ''}<a href="#${g[0]}" class="${grp === g ? 'on' : ''}">${icon(g[2])}${esc(g[1])}${gcount(g) ? `<span class="count ${g[0] === 'alerts' ? 'danger' : ''}">${num(gcount(g))}</span>` : ''}</a>`).join('')}
        </nav>
        <div class="side-foot"><div id="conn"></div><div class="for-afm">Разработано для Агентства РК по финансовому мониторингу</div></div>
      </aside>
      <div class="main">
        <header class="top">
          <button class="btn ghost sm menu-btn" data-action="menu" aria-label="Меню">${icon('menu')}</button>
          <div class="crumbs">${crumbs}</div>
          <button class="btn ghost sm" data-action="theme" title="Светлая / тёмная тема">${icon(theme() === 'dark' ? 'sun' : 'moon')}</button>
          <button class="btn ghost sm" data-action="refresh" title="Обновить сейчас">${icon('refresh')}</button>
          <a class="user" href="#account" title="Учётная запись"><span class="avatar">${esc((session?.email || '?')[0].toUpperCase())}</span><span class="who">${esc(session?.email || '')}<br><span class="small muted">${esc(ROLE_NAME[D.role] || '')}</span></span></a>
        </header>
        ${testMode() ? `<div class="test-banner"><b>Тестовый режим.</b> Всё, что вы добавляете и меняете (чаты, очередь, досье, связи, проверки, оценки, файлы), видно только в этом браузере и не попадает в БД. Сборщик это не выполнит. <button class="btn sm" data-action="test-off">Выключить и работать с БД</button></div>` : ''}
        ${CFG.local ? '<div class="test-banner"><b>Локальный режим.</b> Данные с этого компьютера, без Supabase. Внесённое здесь хранится локально и на общий сайт не попадает.</div>' : ''}${waitBar()}${urgentBar()}
        <main class="content">${tabs}${body}</main>
      </div></div>`;
  }

  /** Уведомления, которые этот сотрудник ещё не открывал (закрытые не считаются). */
  function unreadAlerts() {
    const me = (session?.email || '').toLowerCase();
    return D.ctrl.alerts.filter(a => a.status !== 'closed' && !(a.read_by || []).map(x => String(x).toLowerCase()).includes(me));
  }
  /** Срочные (critical) — красная полоса под шапкой до прочтения (CLAUDE.md, «Алерты critical»). */
  function urgentBar() {
    const list = unreadAlerts().filter(a => a.severity === 'critical');
    if (!list.length) return '';
    return `<a class="urgent-bar" href="#alerts/${list[0].id}">${icon('alerts')}<b>Срочно:</b> ${esc(list[0].title)}${list.length > 1 ? ` <span class="count">ещё ${list.length - 1}</span>` : ''}</a>`;
  }

  function loginView(err, email) {
    const noKey = !BASE || !CFG.anonKey;
    return `<div class="login">
      <div class="login-art">
        <a class="brand" href="#login">${LOGO}<span>Система раннего выявления финансовых пирамид</span></a>
        <div><h2>Раннее выявление. Проверяемые выводы.</h2>
          <p>Каждый вывод — признак и вероятность, а не обвинение, и у каждого есть источник: ссылка на исходное сообщение в Telegram.</p></div>
        <p class="small">Разработано для Агентства Республики Казахстан по финансовому мониторингу</p>
      </div>
      <form class="login-form" id="login-form">
        <div class="eyebrow">Для служебного пользования</div>
        <h1>Вход в систему</h1>
        ${noKey ? '<div class="note-box">Сайт не настроен: заполните <span class="mono">supabaseUrl</span> и <span class="mono">anonKey</span> в файле <span class="mono">config.js</span>.</div>' : ''}
        <label class="field">E-mail<input type="email" name="email" autocomplete="username" required value="${esc(email || session?.email || '')}"></label>
        <label class="field">Пароль<input type="password" name="password" autocomplete="current-password" required></label>
        ${err ? `<div class="error-box" role="alert">${esc(err)}</div>` : ''}
        <button class="btn primary" type="submit" ${noKey ? 'disabled' : ''}>Войти</button>
        <p class="small muted">Учётные записи выдаёт администратор. Сессия хранится только в этой вкладке браузера.</p>
      </form></div>`;
  }

  function messageView(title, text) {
    return `<div class="login"><div class="login-art"><a class="brand" href="#login">${LOGO}<span>Система раннего выявления финансовых пирамид</span></a><div></div><div></div></div>
      <div class="login-form"><h1>${esc(title)}</h1><div class="note-box">${text}</div><button class="btn" data-action="logout">${icon('logout')} Выйти</button></div></div>`;
  }

  /** Одна отрисовка за раз. Раньше вход и смена адреса на #overview запускали две сразу: вторая, не дождавшись
   *  загрузки, показывала «Данные не загрузились». Теперь повторный вызов ждёт текущий и перерисовывает после него. */
  let rendering = null, renderAgain = false;
  async function render() {
    if (rendering) { renderAgain = true; return rendering; }
    rendering = renderNow();
    try { await rendering; } finally {
      rendering = null;
      if (renderAgain) { renderAgain = false; render(); }
    }
  }

  async function renderNow() {
    const app = $('#app');
    const r = route();
    if (!session || r.name === 'login') { app.innerHTML = loginView(); return; }
    if (!D.m) {
      app.innerHTML = '<div class="boot">Загрузка данных… Первый раз — до 10–20 секунд.</div>';
      try { await D.load(); } catch (e) { if (e instanceof AuthError) { location.hash = '#login'; app.innerHTML = loginView('Сессия завершена. Войдите снова.'); return; } }
      if (D.allowed === false) { app.innerHTML = messageView('Нет доступа к данным', `Учётная запись <b>${esc(session.email)}</b> не допущена. Администратор выдаёт доступ командой <span class="mono">py -3.11 tg.py web-user ${esc(session.email)}</span>.`); return; }
      if (D.m && !D.error && waiting().some(x => !x.error)) setTimeout(() => flushWaiting().then(async n => { if (n) { await D.loadControl(); D.m = derive(D.rows); render(); } }).catch(() => {}), 0);
      if (!D.m) { app.innerHTML = messageView('Данные не загрузились', esc(D.error || 'Неизвестная ошибка') + '<br><br><button class="btn" data-action="refresh">Повторить</button>'); return; }
    }
    const view = pages[r.name];
    const scroll = window.scrollY;
    const keepScroll = render.last === location.hash;
    let body;
    applyOverrides(D.m);
    try { body = view ? view(D.m, r.id, r.sub) : notFound('Страница не найдена'); } catch (e) {
      console.error(e);  // ошибка в данных не должна ронять весь сайт
      body = `<div class="card empty"><h2>Страница не открылась</h2><div class="error-box" style="text-align:left">${esc(e.message)}</div><p><a href="#overview">На сводку</a></p></div>`;
    }
    app.innerHTML = shell(r, body);
    document.title = (TITLES[r.name] ? TITLES[r.name] + ' · ' : '') + 'СЕРПІН';
    setStatus();
    window.scrollTo(0, keepScroll ? scroll : 0);
    render.last = location.hash;
    for (const f of H.afterRender) { try { f(r); } catch (e) { console.error(e); } }
    for (const h of document.querySelectorAll('.page-head')) {  // длинное пояснение — по кнопке «?»
      const d = h.querySelector('.desc'), h1 = h.querySelector('h1');
      if (!d || !h1 || h1.querySelector('.info-btn') || d.textContent.trim().length < 140) continue;  // короткие сведения (участники, дата) — видны сразу
      d.classList.add('collapsed');
      h1.insertAdjacentHTML('beforeend', ' <button class="info-btn" type="button" title="Что здесь?" aria-label="Что здесь?">?</button>');
    }  // модули: подгрузка картинок, граф на холсте
    if (D.error) toast('Не удалось обновить данные: ' + D.error, true);
  }

  // фильтры: перерисовка с сохранением фокуса
  function rerenderKeepFocus() {
    const a = document.activeElement, name = a && a.name, pos = a && a.selectionStart;
    const box = a && a.closest('[id]') && a.closest('[id]').id;
    render().then(() => {
      if (!name) return;
      const el = document.querySelector(`#${box} [name="${name}"]`);
      if (el) { el.focus(); if (pos != null && el.setSelectionRange) try { el.setSelectionRange(pos, pos); } catch { /* date */ } }
    });
  }
  let typingTimer;
  document.addEventListener('input', e => {
    const box = e.target.closest('#mon-filters, #part-filters');
    if (!box) return;
    const st = box.id === 'mon-filters' ? state.mon : state.part;
    st[e.target.name] = e.target.type === 'checkbox' ? e.target.checked : e.target.value;
    if (box.id === 'mon-filters') state.mon.limit = 30; else state.page.part = 0;
    clearTimeout(typingTimer);
    typingTimer = setTimeout(rerenderKeepFocus, e.target.type === 'search' ? 250 : 0);
  });

  document.addEventListener('click', e => {
    if (e.target.closest('[data-action="mon-more"]')) { state.monMore = !state.monMore; render(); return; }
    const ib = e.target.closest('.info-btn');
    if (ib) { ib.closest('.page-head').querySelector('.desc')?.classList.toggle('collapsed'); ib.classList.toggle('on'); return; }
    const t = e.target;
    const th = t.closest('th[data-sort]');
    if (th) {
      const id = th.closest('table').dataset.table, key = th.dataset.sort;
      const cur = state.sort[id];
      state.sort[id] = { key, dir: cur && cur.key === key ? -cur.dir : -1 };
      state.page[id] = 0; render(); return;
    }
    const pg = t.closest('[data-page]');
    if (pg) { const [id, p] = pg.dataset.page.split(':'); state.page[id] = Number(p); render(); return; }
    const cls = t.closest('[data-cls]');
    if (cls) { state.mon = { ...state.mon, cls: cls.dataset.cls, src: '', limit: 30 }; }
    const src = t.closest('a[data-src]');
    if (src) { state.mon = { ...state.mon, src: src.dataset.src, cls: '', limit: 30 }; }
    const rv = t.closest('[data-review]');
    if (rv) { const [type, id, aspect] = rv.dataset.review.split(':'); openReview(type, Number(id), aspect); return; }
    if (t.classList.contains('modal-back') || t.closest('[data-action="close-modal"]')) { document.querySelector('.modal-back')?.remove(); return; }
    const wd = t.closest('[data-wait-drop]');
    if (wd) { if (confirm('Не отправлять это изменение? Оно будет удалено из браузера.')) { dropWaiting(wd.dataset.waitDrop); if (D.m) D.m = derive(D.rows); openWaiting(); render(); } return; }
    const qb = t.closest('[data-q]');
    if (qb) {
      const [id, status] = qb.dataset.q.split(':');
      qb.disabled = true;
      control(() => write('PATCH', 'chat_queue', { status }, 'id=eq.' + id),
        { approved: 'Чат одобрен: сборщик вступит по очереди', rejected: 'Отклонено' }[status]);
      return;
    }
    const row = t.closest('tr[data-href]');
    if (row && row.dataset.href && !t.closest('a, select, input, button, label')) { location.hash = row.dataset.href; return; }
    const act = t.closest('[data-action]');
    if (!act) { if (!t.closest('#side') && $('#side')) $('#side').classList.remove('open'); return; }
    const a = act.dataset.action;
    if (a === 'menu') $('#side').classList.toggle('open');
    if (a === 'more') { state.mon.limit += 30; render(); }
    if (a === 'src-more') { state.srcPosts += 30; render(); }
    if (a === 'export') exportCsv();
    if (a === 'logout') signOut();
    if (a === 'theme') { local.set('serpin.theme', theme() === 'dark' ? 'light' : 'dark'); applyTheme(); render(); }
    if (a === 'test-on') setTestMode(true);
    if (a === 'test-off' && confirm('Выключить тестовый режим? Дальше добавление чатов, решения по очереди, приоритеты и оценки будут сохраняться в БД, а сборщик — выполнять их (вступать в чаты). Тестовые изменения будут сброшены.')) setTestMode(false);
    if (a === 'waiting') openWaiting();
    if (a === 'wait-send') {
      document.querySelector('.modal-back')?.remove();
      flushWaiting(true).then(async n => { if (!n) toast('Связи с базой всё ещё нет: изменения остаются в этом браузере', true); else { await D.loadControl().catch(() => {}); if (D.m) D.m = derive(D.rows); } render(); });
    }
    if (a === 'refresh') { D.load().then(() => render()).catch(() => render()); }
  });

  document.addEventListener('submit', async e => {
    e.preventDefault();
    const f = e.target, data = Object.fromEntries(new FormData(f));
    if (f.id === 'login-form') {
      const btn = f.querySelector('button[type=submit]');
      btn.disabled = true; btn.textContent = 'Проверка…';
      try { D.reset(); await signIn(String(data.email).trim(), data.password); location.hash = '#overview'; await render(); }
      catch (err) { $('#app').innerHTML = loginView(err.message, data.email); }
    }
    if (f.id === 'review-form') {
      const [target_type, id, aspect] = String(data.target).split(':');
      const body = { target_type, target_id: Number(id), aspect, comment: String(data.comment || '').trim() || null };
      if (data.verdict) body.verdict = data.verdict;
      if (data.stars) body.stars = Number(data.stars);
      f.querySelector('button[type=submit]').disabled = true;
      if (await control(() => write('POST', 'reviews', body), 'Оценка сохранена')) f.closest('.modal-back')?.remove();
    }
    if (f.id === 'add-chat') {
      const target = normalizeTarget(data.link);
      if (!target) { toast('Не похоже на ссылку на чат Telegram: нужна https://t.me/имя, @имя или https://t.me/+приглашение', true); return; }
      await control(() => write('POST', 'chat_queue', {
        target, link: String(data.link).trim(), priority: Number(data.priority), reason: String(data.reason || '').trim() || null,
        status: D.role === 'admin' ? 'approved' : 'new',
      }), D.role === 'admin' ? 'Чат добавлен в очередь: сборщик вступит в него и начнёт собирать' : 'Чат предложен: вступление одобрит администратор');
    }
    if (f.id === 'pw-form') {
      if (data.p1 !== data.p2) { toast('Пароли не совпадают', true); return; }
      try { await changePassword(data.p1); f.reset(); toast('Пароль изменён'); } catch (err) { toast(err.message, true); }
    }
  });

  document.addEventListener('keydown', e => { if (e.key === 'Escape') document.querySelector('.modal-back')?.remove(); });

  // приоритеты и пауза чатов (только admin — проверяет БД)
  document.addEventListener('change', e => {
    const el = e.target, ds = el.dataset;
    if (ds.qprio) control(() => write('PATCH', 'chat_queue', { priority: Number(el.value) }, 'id=eq.' + ds.qprio), 'Приоритет изменён');
    if (ds.cprio || ds.cen) {
      const id = Number(ds.cprio || ds.cen);
      const cur = D.ctrl.chat_settings.find(s => s.channel_id === id) || { priority: 2, enabled: true };
      const body = { channel_id: id, priority: ds.cprio ? Number(el.value) : cur.priority, enabled: ds.cen ? el.checked : cur.enabled };
      control(() => write('POST', 'chat_settings', body, 'on_conflict=channel_id'),
        ds.cen ? (el.checked ? 'Сбор чата возобновлён' : 'Чат поставлен на паузу') : 'Приоритет сбора изменён');
    }
  });

  /** Действие с записью → перечитать таблицы управления → перерисовать. */
  async function control(fn, okText) {
    const form = lastForm;
    let ok = true;
    deferred = 0;
    try {
      await fn();
      toast(testMode() ? 'Тест (в БД не сохранено): ' + okText : deferred ? `Нет связи с базой. ${okText} — сохранено в этом браузере, отправится само` : okText);
    } catch (err) {
      if (err instanceof AuthError) { render(); return false; }
      ok = false;
      toast(err.message, true);
      const f = form && form.isConnected ? form : null;
      if (f) {  // введённое не пропадает: форма остаётся открытой, можно исправить и повторить
        const b = f.querySelector('button[type=submit]');
        if (b) b.disabled = false;
        try { await D.loadControl(); if (D.m) D.m = derive(D.rows); } catch { /* сеть */ }
        return false;
      }
    }
    if (!deferred) { try { await D.loadControl(); } catch { /* сеть */ } }
    if (D.m) D.m = derive(D.rows);  // риск зависит от проектов, проверок, оценок и снимков — пересчитать сразу
    render();
    return ok;
  }
  let lastForm = null;  // форма, которую сейчас отправляют
  document.addEventListener('submit', e => { lastForm = e.target; setTimeout(() => { lastForm = null; }, 0); }, true);

  window.addEventListener('hashchange', () => { state.srcPosts = 20; render(); });

  // фоновое обновление: только изменённое; не мешаем, пока пользователь печатает
  setInterval(async () => {
    if (!session || !D.m || document.hidden) return;
    try {
      const changed = await D.load() || (!D.error && await flushWaiting() && (await D.loadControl(), D.m = derive(D.rows), true));
      const typing = document.activeElement && /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName);
      if (changed && !typing) render();
    } catch (e) { if (e instanceof AuthError) render(); }
  }, Math.max(15, CFG.refreshSeconds) * 1000);

  addEventListener('online', () => { if (session && D.m) D.load().then(() => flushWaiting()).then(n => { if (n) return D.loadControl().then(() => { D.m = derive(D.rows); }); }).then(render).catch(() => {}); });

  /* ================= ядро для модулей js/*.js ================= */
  const H = {
    CFG, BASE, CLASSES, SIGNS, KINDS, STATUS, CATEGORIES, TAGS, LEVEL_RU, ROLE_RU, TYPE_RU, PRIORITY, SUSPICIOUS,
    $, esc, num, pct, parseDate, fmtDate, fmtDT, dayKey, json, level, riskBadge, bar, signOrder, icon, toast, local,
    isCommon, fmtPhone, unreadAlerts, D, derive, channelRisk, personProfile, lastChecks, hostOf, countBy, top, link, chanUrl, personName, highlight, postCard, kpi, trendChart, sortTable, reviewButtons, reviewsFor,
    flagChips, channelFacts, growthChart, sourcesTable, identTable, linkedSources, notFound, edits, applyOverrides,
    platOf, isTg, PLAT_RU,
    write, control, render, logAction, testMode, token, theme, state, pages, NAV, TITLES, SECTION, route,
    get session() { return session; },
    afterRender: [],
    postHooks: [],  // (M, m) => html — доп. строки в карточке публикации
    restWrite, rest, compose, NetworkError,
    /** Новый раздел: SERPIN.page('graph', 'Граф связей', fn, {section}) */
    page(name, title, fn, opts = {}) { pages[name] = fn; if (title) TITLES[name] = title; if (opts.section) SECTION[name] = opts.section; },
    start() { applyTheme(); render(); },
  };
  window.SERPIN = H;
})();
