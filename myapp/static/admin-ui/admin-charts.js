/* Make My Hamper admin - chart helpers on top of Chart.js.
 *
 * Charts are declared with MMH.chart(canvasId, buildFn). buildFn(theme) returns a Chart.js config;
 * every chart is rebuilt when the light/dark theme changes so colours always come from CSS tokens.
 * Any card with a [data-table-toggle] button gets a "view as table" mode built from the chart data.
 */
(function () {
  'use strict';

  const registry = [];
  const inr = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 });
  const inr2 = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', minimumFractionDigits: 0, maximumFractionDigits: 2 });
  const compact = new Intl.NumberFormat('en-IN', { notation: 'compact', maximumFractionDigits: 1 });
  const num = new Intl.NumberFormat('en-IN');

  const fmt = {
    money: v => inr.format(v || 0),
    money2: v => inr2.format(v || 0),
    moneyShort: v => '₹' + compact.format(v || 0),
    num: v => num.format(v || 0),
    short: v => compact.format(v || 0),
  };

  function theme() {
    const css = getComputedStyle(document.documentElement);
    const v = name => css.getPropertyValue(name).trim();
    return {
      primary: v('--viz-1'), primarySoft: v('--viz-1-soft'), prev: v('--viz-prev'), grid: v('--viz-grid'),
      axis: v('--viz-axis'), ink: v('--mmh-ink'), text: v('--mmh-text'), muted: v('--mmh-muted'),
      surface: v('--mmh-surface'), heat0: v('--viz-heat-0'), heat1: v('--viz-heat-1'),
      good: v('--tone-good-fg'), warning: v('--tone-warning-fg'), critical: v('--tone-critical-fg'),
      font: v('--mmh-font') || 'system-ui',
    };
  }

  function applyDefaults(t) {
    if (!window.Chart) return;
    const d = Chart.defaults;
    d.font.family = t.font;
    d.font.size = 12;
    d.color = t.muted;
    d.borderColor = t.grid;
    d.animation.duration = 500;
    d.maintainAspectRatio = false;
    d.responsive = true;
    d.plugins.legend.display = false;
    const tip = d.plugins.tooltip;
    tip.backgroundColor = t.ink;
    tip.titleColor = t.surface;
    tip.bodyColor = t.surface;
    tip.footerColor = t.surface;
    tip.padding = 10;
    tip.cornerRadius = 9;
    tip.titleFont = { weight: '600', size: 12.5 };
    tip.bodyFont = { size: 12.5 };
    tip.boxPadding = 4;
    tip.usePointStyle = true;
    tip.displayColors = true;
  }

  /* vertical hairline that follows the hovered index on line charts */
  const crosshair = {
    id: 'mmhCrosshair',
    afterDatasetsDraw(chart) {
      const active = chart.tooltip && chart.tooltip.getActiveElements();
      if (!active || !active.length || chart.config.type !== 'line') return;
      const x = active[0].element.x;
      const { top, bottom } = chart.chartArea;
      const ctx = chart.ctx;
      ctx.save();
      ctx.beginPath();
      ctx.moveTo(x, top);
      ctx.lineTo(x, bottom);
      ctx.lineWidth = 1;
      ctx.strokeStyle = theme().axis;
      ctx.globalAlpha = 0.5;
      ctx.stroke();
      ctx.restore();
    },
  };

  function axes(t, { money = false, horizontal = false, stacked = false, maxTicks = 8 } = {}) {
    const valueAxis = {
      beginAtZero: true, stacked,
      grid: { color: t.grid, drawTicks: false },
      border: { display: false },
      ticks: { color: t.axis, padding: 8, maxTicksLimit: 6, callback: v => (money ? fmt.moneyShort(v) : fmt.short(v)), precision: 0 },
    };
    const catAxis = {
      stacked,
      grid: { display: false },
      border: { color: t.grid },
      ticks: { color: t.axis, padding: 6, autoSkip: true, maxRotation: 0, maxTicksLimit: maxTicks },
    };
    if (horizontal) {
      catAxis.ticks = { color: t.text, padding: 8, autoSkip: false, callback(value) {
        const label = this.getLabelForValue(value) || '';
        return label.length > 26 ? label.slice(0, 25) + '…' : label;
      } };
      catAxis.border = { display: false };
      return { x: valueAxis, y: catAxis };
    }
    return { x: catAxis, y: valueAxis };
  }

  function gradient(chart, color, soft) {
    const { ctx, chartArea } = chart;
    if (!chartArea) return soft;
    const g = ctx.createLinearGradient(0, chartArea.top, 0, chartArea.bottom);
    g.addColorStop(0, soft);
    g.addColorStop(1, 'rgba(0,0,0,0)');
    return g;
  }

  /* ---------------- chart builders ---------------- */
  function line({ labels, series, money = false, fill = true, maxTicks }) {
    return t => ({
      type: 'line',
      data: {
        labels,
        datasets: series.map((s, i) => ({
          label: s.label,
          data: s.data,
          borderColor: s.muted ? t.prev : t.primary,
          backgroundColor: s.muted ? 'transparent' : (ctx => gradient(ctx.chart, t.primary, t.primarySoft)),
          fill: fill && !s.muted ? 'origin' : false,
          borderWidth: s.muted ? 1.5 : 2,
          tension: 0.35, cubicInterpolationMode: 'monotone',
          pointRadius: 0,
          pointHoverRadius: 5,
          pointHoverBorderWidth: 2,
          pointHoverBackgroundColor: s.muted ? t.prev : t.primary,
          pointHoverBorderColor: t.surface,
          order: s.muted ? 2 : 1,
        })),
      },
      options: {
        interaction: { mode: 'index', intersect: false },
        scales: axes(t, { money, maxTicks }),
        plugins: { tooltip: { callbacks: { label: c => ` ${c.dataset.label}: ${money ? fmt.money2(c.parsed.y) : fmt.num(c.parsed.y)}` } } },
      },
      plugins: [crosshair],
    });
  }

  function bar({ labels, data, label = 'Value', money = false, horizontal = false, maxTicks, highlightMax = false }) {
    return t => {
      const max = Math.max(...data, 0);
      return {
        type: 'bar',
        data: {
          labels,
          datasets: [{
            label, data,
            backgroundColor: data.map(v => (highlightMax && v !== max ? t.primarySoft.replace(/[\d.]+\)$/, '0.55)') : t.primary)),
            hoverBackgroundColor: t.primary,
            borderRadius: 4, borderSkipped: false,
            maxBarThickness: horizontal ? 18 : 28,
            categoryPercentage: 0.78, barPercentage: 0.9,
          }],
        },
        options: {
          indexAxis: horizontal ? 'y' : 'x',
          interaction: { mode: 'index', intersect: false, axis: horizontal ? 'y' : 'x' },
          scales: axes(t, { money, horizontal, maxTicks }),
          plugins: { tooltip: { callbacks: { label: c => ` ${label}: ${money ? fmt.money2(c.parsed[horizontal ? 'x' : 'y']) : fmt.num(c.parsed[horizontal ? 'x' : 'y'])}` } } },
        },
      };
    };
  }

  function spark({ labels, data, money = false, label = '' }) {
    return t => ({
      type: 'line',
      data: { labels, datasets: [{ label, data, borderColor: t.primary, borderWidth: 2, tension: 0.4, cubicInterpolationMode: 'monotone', pointRadius: 0, pointHoverRadius: 4,
        pointHoverBackgroundColor: t.primary, pointHoverBorderColor: t.surface, pointHoverBorderWidth: 2,
        fill: 'origin', backgroundColor: ctx => gradient(ctx.chart, t.primary, t.primarySoft) }] },
      options: {
        animation: { duration: 700 },
        interaction: { mode: 'index', intersect: false },
        layout: { padding: { top: 4, bottom: 2 } },
        scales: { x: { display: false }, y: { display: false, beginAtZero: true } },
        plugins: { tooltip: { displayColors: false, callbacks: { label: c => (money ? fmt.money2(c.parsed.y) : fmt.num(c.parsed.y)) } } },
      },
    });
  }

  /* ---------------- registry ---------------- */
  function chart(id, build, table) {
    const canvas = document.getElementById(id);
    if (!canvas || !window.Chart) return;
    const entry = { id, canvas, build, table, instance: null };
    registry.push(entry);
    render(entry, theme());
  }

  function render(entry, t) {
    if (entry.instance) entry.instance.destroy();
    entry.instance = new Chart(entry.canvas, entry.build(t));
  }

  function rerenderAll() {
    const t = theme();
    applyDefaults(t);
    registry.forEach(e => render(e, t));
  }

  /* ---------------- table view ---------------- */
  function tableHtml(entry) {
    if (entry.table) return entry.table();
    const cfg = entry.instance && entry.instance.config;
    if (!cfg) return '';
    const sets = cfg.data.datasets;
    let html = '<table class="mmh-table"><thead><tr><th></th>' + sets.map(s => `<th class="is-num">${escape(s.label)}</th>`).join('') + '</tr></thead><tbody>';
    cfg.data.labels.forEach((l, i) => {
      html += `<tr><td>${escape(l)}</td>` + sets.map(s => `<td class="is-num">${fmt.num(s.data[i])}</td>`).join('') + '</tr>';
    });
    return html + '</tbody></table>';
  }
  function escape(s) { return String(s == null ? '' : s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }

  document.addEventListener('click', e => {
    const btn = e.target.closest('[data-table-toggle]');
    if (!btn) return;
    const card = btn.closest('.mmh-card');
    const on = !card.classList.contains('mmh-show-table');
    card.classList.toggle('mmh-show-table', on);
    btn.setAttribute('aria-pressed', String(on));
    if (on) {
      const host = card.querySelector('.mmh-viz-table');
      const ids = Array.from(card.querySelectorAll('canvas')).map(c => c.id);
      host.innerHTML = registry.filter(r => ids.includes(r.id)).map(tableHtml).join('');
    }
  });

  /* ---------------- theme changes ---------------- */
  new MutationObserver(() => requestAnimationFrame(rerenderAll))
    .observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  if (window.matchMedia) {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    (mq.addEventListener ? mq.addEventListener.bind(mq, 'change') : mq.addListener.bind(mq))(rerenderAll);
  }

  applyDefaults(theme());
  window.MMH = { chart, line, bar, spark, fmt, theme, rerenderAll };
})();
