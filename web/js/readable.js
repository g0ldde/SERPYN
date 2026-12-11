/* Досье читается сверху вниз: «Сводка» обычным языком (что известно и почему такой риск) и строка-оглавление —
   кнопки, которые переносят к нужному блоку (профиль риска, участники, публикации, проверка реестров…). */
(function () {
  'use strict';
  const S = window.SERPIN;
  const { esc, num } = S;
  const C = () => S.D.ctrl;
  const signName = c => (S.SIGNS[c] || [c])[0];
  const LV = { HIGH: 'высокий', MEDIUM: 'средний', LOW: 'низкий' };

  function regLine(type, id) {
    const l = (S.checksOf ? S.checksOf(type, id) : []);
    if (!l.length) return 'Проверка по реестрам АРРФР и МФЦА ещё не проводилась — ниже есть ссылки на официальные реестры.';
    return 'Проверка по реестрам: ' + l.slice(0, 3).map(r => `${S.REGISTRIES[r.registry][0]} — ${S.REG_STATUS[r.status][0].toLowerCase()}`).join('; ') + '.';
  }
  function source(M, id) {
    const c = M.channels.get(id);
    if (!c) return '';
    const tg = S.isTg(c), mem = M.membersByChannel.get(id) || [], admins = mem.filter(x => x.role !== 'member').length;
    const proj = S.projectsOf ? S.projectsOf('channel', id) : [];
    const lead = `${tg ? (c.type === 'channel' ? 'Telegram-канал' : 'Telegram-группа') : 'Группа WhatsApp'} «${esc(c.title)}»: уровень риска <b>${LV[c.level]} (${Math.round(c.score * 100)} из 100)</b>.
      ${c.pyramidSigns ? '<b>Признаки финансовой пирамиды выявлены</b>' : c.signCodes.length ? 'Отдельные признаки финансовой пирамиды' : 'Признаков финансовой пирамиды пока не выявлено'}${c.signCodes.length ? ` — ${c.signCodes.length} из 10` : ''}.`;
    const items = [
      c.signCodes.length ? `Признаки: ${c.signCodes.map(k => `${k} ${signName(k).toLowerCase()}`).join('; ')}.` : '',
      `Публикаций: ${num(c.posts)}, из них с признаками — ${num(c.suspCount)}${c.maxRisk != null ? ` (максимальная вероятность ${Math.round(c.maxRisk * 100)}%)` : ''}.`,
      c.victims ? `Жалобы возможных пострадавших: ${num(c.victims)}.` : '',
      `Участников: ${num(c.participants_count || mem.length)}${admins ? `, администраторов: ${admins}` : ''}.`,
      regLine('channel', id),
      proj.length ? `Входит в проект: ${proj.map(p => `<a href="#project/${p.id}">${esc(p.name)}</a>`).join(', ')}.` : 'В проект пока не включён — кнопка «В проект» вверху.',
    ];
    return { level: c.level, lead, items };
  }
  function project(M, id) {
    const p = C().projects.find(x => Number(x.id) === id);
    if (!p || !S.projectStats) return '';
    const st = S.projectStats(id), r = S.projectRisk ? S.projectRisk(id) : null, lvl = p.risk_level || (r && r.level) || 'LOW';
    const lead = `Проект «${esc(p.name)}»: уровень риска <b>${LV[lvl]}${r ? ` (${r.points} из 100)` : ''}</b>. ${st.pyramid ? '<b>Признаки финансовой пирамиды выявлены</b>' : 'Признаков финансовой пирамиды пока недостаточно'}${st.signs.length ? ` — ${st.signs.length} из 10` : ''}.`;
    const items = [
      st.signs.length ? `Признаки: ${st.signs.map(k => `${k} ${signName(k).toLowerCase()}`).join('; ')}.` : '',
      `Площадки: ${st.platforms.map(x => S.PLATFORM[x] || x).join(', ') || 'не привязаны'} · каналов и страниц: ${num(st.chans.length + st.social.length)} · аудитория: ${num(st.audience)}.`,
      `Публикаций с признаками: ${num(st.posts.length)} · участников: ${num(st.people)}, администраторов: ${num(st.admins)}, распространителей: ${num(st.spreaders)}.`,
      regLine('project', id),
    ];
    return { level: lvl, lead, items };
  }
  function person(M, id) {
    const p = M.persons.get(id);
    if (!p) return '';
    const lead = `Участник ${esc(S.personName(M, id))}: уровень риска <b>${LV[p.level]} (${p.points} из 100)</b>${p.notes && p.notes.length ? ` · ${esc(p.notes.join(', '))}` : ''}.`;
    const items = [`Состоит в ${num(p.groups)} чатах, администрирует ${num(p.adminGroups)}.`, `Сообщений: ${num(p.posts)}, с признаками — ${num(p.suspCount)}.`,
      ...(p.reasons || []).slice(0, 4).map(x => esc(x))];
    return { level: p.level, lead, items };
  }

  S.afterRender.push(r => {
    if (!['source', 'project', 'participant', 'social'].includes(r.name) || r.id == null) return;
    const main = document.querySelector('main.content');
    const head = main && main.querySelector('.page-head');
    if (!head || main.querySelector('.doc-summary')) return;
    const M = S.D.m;
    const sum = r.name === 'source' ? source(M, r.id) : r.name === 'project' ? project(M, r.id) : r.name === 'participant' ? person(M, r.id) : '';
    if (sum) head.insertAdjacentHTML('afterend', `<div class="card doc-summary ${sum.level}"><div class="card-body"><p class="lead">${sum.lead}</p>
      <ul>${sum.items.filter(Boolean).map(x => `<li>${x}</li>`).join('')}</ul>
      <div class="auto-note" style="margin-top:8px">${S.icon('info')}Автоматический вывод — признаки и вероятность, требует проверки сотрудником</div></div></div>`);
    // оглавление: кнопки к блокам досье
    const heads = [...main.querySelectorAll('.card-head h2, .section > .page-head h2')].filter(h => !h.closest('.modal-back') && h.textContent.trim());
    if (heads.length < 3) return;
    const links = heads.map((h, i) => {
      const box = h.closest('.card, .section') || h;
      box.id = box.id || 'doc-' + i;
      return `<a href="#" data-doc-jump="${box.id}">${esc(h.textContent.replace(/\(ТЗ[^)]*\)/g, '').replace(/\s+/g, ' ').trim().slice(0, 40))}</a>`;
    });
    (main.querySelector('.doc-summary') || head).insertAdjacentHTML('afterend', `<nav class="doc-nav section">${links.join('')}</nav>`);
  });
  document.addEventListener('click', e => {
    const a = e.target.closest('[data-doc-jump]');
    if (!a) return;
    e.preventDefault();
    document.getElementById(a.dataset.docJump)?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  });
})();
