/* Карта Казахстана: контур, города, кружки по числу источников и публикаций с признаками. Чистый SVG, без библиотек. */
(function () {
  'use strict';
  const S = window.SERPIN;

  // контур страны (долгота, широта) — упрощённый, для обзорной карты
  const OUTLINE = [
    [46.5, 48.4], [47.0, 49.9], [48.7, 50.6], [50.8, 51.6], [52.3, 51.8], [55.7, 50.6], [56.5, 51.1], [58.4, 51.1], [59.6, 50.6],
    [61.4, 50.8], [61.6, 51.3], [60.0, 52.0], [61.0, 52.9], [62.1, 53.9], [65.2, 54.3], [68.2, 54.97], [69.1, 55.4], [70.8, 55.3],
    [71.2, 54.1], [73.5, 54.0], [73.4, 53.5], [76.3, 54.2], [76.9, 53.8], [78.4, 52.5], [80.0, 50.9], [81.5, 50.7], [83.4, 51.1],
    [85.2, 49.8], [86.8, 49.8], [87.3, 49.2], [85.7, 48.5], [85.5, 47.1], [83.2, 47.2], [82.3, 45.5], [80.0, 45.0], [80.3, 42.8],
    [79.2, 42.8], [76.0, 43.0], [74.2, 43.3], [73.5, 42.5], [71.8, 42.8], [70.9, 42.2], [69.1, 41.4], [68.6, 40.7], [68.0, 41.0],
    [66.7, 41.2], [66.5, 42.0], [66.0, 42.0], [66.1, 43.0], [64.9, 43.7], [62.0, 43.5], [61.0, 44.4], [58.5, 45.6], [56.0, 45.0],
    [56.0, 41.3], [55.4, 41.3], [54.8, 42.0], [54.0, 42.3], [53.0, 42.1], [52.4, 41.7], [52.8, 42.9], [51.3, 43.2], [50.8, 44.0],
    [50.3, 44.4], [51.3, 44.5], [51.3, 45.2], [52.9, 45.3], [53.2, 46.2], [53.0, 46.9], [51.2, 47.0], [49.9, 46.6], [49.1, 46.4],
    [48.6, 46.6], [48.0, 47.7], [47.3, 47.7],
  ];
  // коды городов — как в сборщике (tagging.CITIES)
  const CITIES = {
    Almaty: ['Алматы', 76.9, 43.25], Astana: ['Астана', 71.45, 51.17], Shymkent: ['Шымкент', 69.6, 42.3], Karaganda: ['Караганда', 73.1, 49.8],
    Aktobe: ['Актобе', 57.2, 50.3], Taraz: ['Тараз', 71.4, 42.9], Pavlodar: ['Павлодар', 76.95, 52.3], 'Ust-Kamenogorsk': ['Усть-Каменогорск', 82.6, 49.95],
    Semey: ['Семей', 80.25, 50.4], Atyrau: ['Атырау', 51.9, 47.1], Kostanay: ['Костанай', 63.6, 53.2], Kyzylorda: ['Кызылорда', 65.5, 44.85],
    Uralsk: ['Уральск', 51.4, 51.2], Petropavl: ['Петропавловск', 69.15, 54.87], Aktau: ['Актау', 51.2, 43.65], Turkistan: ['Туркестан', 68.25, 43.3],
    Taldykorgan: ['Талдыкорган', 78.4, 45.0], Kokshetau: ['Кокшетау', 69.4, 53.3], Ekibastuz: ['Экибастуз', 75.3, 51.7], Balkhash: ['Балхаш', 74.98, 46.85],
    Zhezkazgan: ['Жезказган', 67.7, 47.8], Konaev: ['Конаев', 77.1, 43.87],
  };
  const cityName = c => (CITIES[c] ? CITIES[c][0] : c || 'Не определён');

  const LON0 = 46, LON1 = 87.6, LAT0 = 40.5, LAT1 = 55.6, K = Math.cos((48 * Math.PI) / 180);
  function projector(w, h, pad = 16) {
    const vw = (LON1 - LON0) * K, vh = LAT1 - LAT0, s = Math.min((w - pad * 2) / vw, (h - pad * 2) / vh);
    const ox = (w - vw * s) / 2, oy = (h - vh * s) / 2;
    return (lon, lat) => [ox + (lon - LON0) * K * s, oy + (LAT1 - lat) * s];
  }

  /** Сводка по городам: источники (Telegram с городом + страницы соцсетей + проекты) и публикации с признаками. */
  function cityStats(M) {
    const c = S.D.ctrl, st = new Map();
    const get = city => { if (!st.has(city)) st.set(city, { city, sources: 0, projects: 0, social: 0, posts: 0, susp: 0, risk: 0, high: 0 }); return st.get(city); };
    for (const ch of M.channels.values()) {
      const x = get(ch.city || null);
      x.sources++;
      x.risk = Math.max(x.risk, ch.score);
      if (ch.level === 'HIGH') x.high++;
    }
    for (const s of c.social_sources) { const x = get(s.city || null); x.social++; if (s.risk_level === 'HIGH') x.high++; }
    for (const p of c.projects) { const x = get(p.city || null); x.projects++; if (p.risk_level === 'HIGH') x.high++; }
    for (const m of M.content) {
      const city = m.city || M.channels.get(m.channel_id)?.city || null;
      const x = get(city);
      x.posts++;
      if (m.susp) x.susp++;
    }
    return [...st.values()].sort((a, b) => (b.city ? 1 : 0) - (a.city ? 1 : 0) || b.susp - a.susp || b.sources - a.sources);
  }

  function kzMap(stats, { w = 760, h = 400, onCity = 'city' } = {}) {
    const P = projector(w, h);
    const outline = OUTLINE.map(([lon, lat]) => P(lon, lat).map(v => v.toFixed(1)).join(',')).join(' ');
    const byCity = new Map(stats.filter(s => s.city).map(s => [s.city, s]));
    const max = Math.max(1, ...stats.filter(s => s.city).map(s => s.susp + s.sources + s.social + s.projects));
    // точечная сетка внутри контура — фон «как карта»
    let dots = '', i = 0;
    for (let lon = LON0; lon <= LON1; lon += 0.9) for (let lat = LAT0; lat <= LAT1; lat += 0.6) {
      if (!inside(lon, lat)) continue;
      const [x, y] = P(lon, lat), tw = (i++ * 37) % 9 === 0;  // часть точек мерцает (каждая — со своей задержкой)
      dots += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="1.1"${tw ? ` class="tw" style="animation-delay:${((i * 0.73) % 4).toFixed(2)}s"` : ''}/>`;
    }
    const marks = Object.entries(CITIES).map(([code, [name, lon, lat]]) => {
      const s = byCity.get(code), [x, y] = P(lon, lat);
      if (!s) return `<g class="km-city empty"><circle class="blink" style="animation-delay:${((x + y) % 30 / 10).toFixed(1)}s" cx="${x}" cy="${y}" r="2.5"/><text x="${x + 5}" y="${y + 3}">${S.esc(name)}</text></g>`;
      const total = s.susp + s.sources + s.social + s.projects, r = 6 + Math.sqrt(total / max) * 18;
      const lvl = s.high ? 'HIGH' : s.risk >= 0.5 ? 'MEDIUM' : 'LOW';
      return `<g class="km-city ${lvl}" data-${onCity}="${S.esc(code)}" tabindex="0">
        <title>${S.esc(name)}: источников ${s.sources + s.social}, проектов ${s.projects}, публикаций с признаками ${s.susp}</title>
        <circle class="pulse" cx="${x}" cy="${y}" r="${r}"/><circle class="pulse late" cx="${x}" cy="${y}" r="${r}"/>
        <circle class="halo" cx="${x}" cy="${y}" r="${r + 6}"/><circle cx="${x}" cy="${y}" r="${r}"/>
        <text x="${x + r + 4}" y="${y + 4}"><tspan class="n">${S.esc(name)}</tspan> ${s.susp || ''}</text></g>`;
    }).join('');
    return `<svg class="kz-map" viewBox="0 0 ${w} ${h}" role="img" aria-label="Карта Казахстана: источники и публикации по городам">
      <polygon class="km-land" points="${outline}"/><g class="km-dots">${dots}</g>${marks}</svg>`;
  }

  function inside(lon, lat) {  // точка внутри многоугольника (лучом)
    let r = false;
    for (let i = 0, j = OUTLINE.length - 1; i < OUTLINE.length; j = i++) {
      const [xi, yi] = OUTLINE[i], [xj, yj] = OUTLINE[j];
      if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) r = !r;
    }
    return r;
  }

  const cityOptions = (cur, empty = '— не указан —') => `<option value="">${empty}</option>` +
    Object.entries(CITIES).map(([code, [name]]) => `<option value="${code}" ${cur === code ? 'selected' : ''}>${name}</option>`).join('');

  Object.assign(S, { CITIES, cityName, cityStats, kzMap, cityOptions });
})();
