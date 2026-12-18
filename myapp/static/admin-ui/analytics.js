/* Analytics page: builds every chart from the JSON the server embeds (#analytics-data). */
(function () {
  'use strict';
  const D = JSON.parse(document.getElementById('analytics-data').textContent);
  const { chart, line, bar, fmt } = window.MMH;
  const s = D.series;

  const table = (head, rows) => () =>
    `<table class="mmh-table"><thead><tr>${head.map((h, i) => `<th${i ? ' class="is-num"' : ''}>${h}</th>`).join('')}</tr></thead><tbody>` +
    rows().map(r => `<tr>${r.map((c, i) => `<td${i ? ' class="is-num"' : ''}>${c}</td>`).join('')}</tr>`).join('') + '</tbody></table>';

  const fitHeight = (el, n) => { if (el) el.style.height = Math.max(180, n * 34 + 50) + 'px'; };

  // ---- trend charts
  chart('c-revenue', line({ labels: s.labels, money: true, series: [
    { label: 'This period', data: s.revenue },
    { label: 'Previous period', data: s.prev_revenue, muted: true },
  ] }), table(['Period', 'Revenue', 'Previous period', 'Orders'], () =>
    s.labels.map((l, i) => [l, fmt.money2(s.revenue[i]), fmt.money2(s.prev_revenue[i]), fmt.num(s.orders[i])])));

  chart('c-orders', bar({ labels: s.labels, data: s.orders, label: 'Orders', maxTicks: 6 }));
  chart('c-aov', line({ labels: s.labels, series: [{ label: 'Avg. order value', data: s.aov }], money: true, maxTicks: 6 }),
    table(['Period', 'Avg. order value'], () => s.labels.map((l, i) => [l, fmt.money2(s.aov[i])])));
  chart('c-signups', bar({ labels: s.labels, data: s.signups, label: 'Sign-ups', maxTicks: 6 }));

  // ---- status
  chart('c-status', bar({ labels: D.status.map(x => x.label), data: D.status.map(x => x.count), label: 'Orders', horizontal: true }),
    table(['Status', 'Orders', 'Value'], () => D.status.map(x => [x.label, fmt.num(x.count), fmt.money2(x.revenue)])));

  // ---- categories (tabbed)
  let cat = 'hamper_types';
  const catWrap = document.getElementById('cat-wrap');
  const catEmpty = document.getElementById('cat-empty');
  const catRows = () => D.categories[cat] || [];
  const buildCat = t => {
    const rows = catRows();
    fitHeight(catWrap, rows.length);
    catEmpty.hidden = rows.length > 0;
    return bar({ labels: rows.map(r => r.label), data: rows.map(r => r.revenue), label: 'Revenue', money: true, horizontal: true })(t);
  };
  chart('c-cat', buildCat, table(['Category', 'Revenue', 'Units'], () => catRows().map(r => [r.label, fmt.money2(r.revenue), fmt.num(r.units)])));
  document.querySelectorAll('[data-cat]').forEach(btn => btn.addEventListener('click', () => {
    cat = btn.dataset.cat;
    document.querySelectorAll('[data-cat]').forEach(b => { b.classList.toggle('is-active', b === btn); b.setAttribute('aria-selected', String(b === btn)); });
    window.MMH.rerenderAll();
    const card = document.getElementById('cat-card');
    if (card.classList.contains('mmh-show-table')) {
      card.querySelector('[data-table-toggle]').click();
      card.querySelector('[data-table-toggle]').click();
    }
  }));

  // ---- geography
  const states = D.geo.states;
  fitHeight(document.getElementById('geo-wrap'), states.length);
  chart('c-states', bar({ labels: states.map(x => x.label), data: states.map(x => x.revenue), label: 'Revenue', money: true, horizontal: true }),
    table(['State', 'Orders', 'Revenue'], () => states.map(x => [x.label, fmt.num(x.orders), fmt.money2(x.revenue)])));

  // ---- basket size (ordered bands -> one colour)
  chart('c-bands', bar({ labels: D.value_bands.map(x => x.label), data: D.value_bands.map(x => x.orders), label: 'Orders' }));

  // ---- heatmap (HTML grid; colour mixes between two theme tokens)
  const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const grid = D.heatmap;
  const max = Math.max(1, ...grid.flat());
  const host = document.getElementById('heatmap');
  let html = '<span></span>';
  for (let h = 0; h < 24; h++) html += `<span class="mmh-heatmap__hour">${h % 3 === 0 ? (h === 0 ? '12a' : h < 12 ? h + 'a' : h === 12 ? '12p' : (h - 12) + 'p') : ''}</span>`;
  let peak = { n: 0 };
  grid.forEach((row, d) => {
    html += `<span class="mmh-heatmap__day">${days[d]}</span>`;
    row.forEach((n, h) => {
      const pct = n ? Math.round(15 + (n / max) * 85) : 0;
      if (n > peak.n) peak = { n, d, h };
      html += `<span class="mmh-heatmap__cell" data-n="${n}" data-d="${d}" data-h="${h}" style="background:color-mix(in srgb, var(--viz-heat-1) ${pct}%, var(--viz-heat-0))"></span>`;
    });
  });
  host.innerHTML = html;
  const hourLabel = h => { const s = h % 12 === 0 ? 12 : h % 12; return `${s}${h < 12 ? 'am' : 'pm'}`; };
  if (peak.n) document.getElementById('heat-peak').innerHTML = `Busiest: <strong style="color:var(--mmh-ink)">${days[peak.d]} ${hourLabel(peak.h)}–${hourLabel((peak.h + 1) % 24)}</strong>`;
  const tip = document.getElementById('mmh-tip');
  host.addEventListener('mousemove', e => {
    const cell = e.target.closest('.mmh-heatmap__cell');
    if (!cell) { tip.style.opacity = 0; return; }
    const d = +cell.dataset.d, h = +cell.dataset.h, n = +cell.dataset.n;
    tip.innerHTML = `<strong>${n} order${n === 1 ? '' : 's'}</strong>${days[d]}, ${hourLabel(h)}–${hourLabel((h + 1) % 24)}`;
    tip.style.left = Math.min(e.clientX + 14, window.innerWidth - 180) + 'px';
    tip.style.top = (e.clientY + 14) + 'px';
    tip.style.opacity = 1;
  });
  host.addEventListener('mouseleave', () => { tip.style.opacity = 0; });
})();
