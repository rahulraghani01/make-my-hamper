/* Make My Hamper admin - shell behaviour: sidebar, dropdowns, command palette, toasts, quick actions. */
(function () {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const body = document.body;

  function csrfToken() {
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    if (m) return decodeURIComponent(m[1]);
    const input = $('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : '';
  }

  function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  // ------------------------------------------------------------------ toasts
  function toast(message, kind = 'good') {
    const host = $('#mmh-toasts');
    if (!host) return;
    const el = document.createElement('div');
    el.className = `mmh-toast mmh-toast--${kind}`;
    el.setAttribute('role', kind === 'error' ? 'alert' : 'status');
    const icon = kind === 'error' ? 'fa-circle-exclamation' : 'fa-circle-check';
    el.innerHTML = `<i class="fa-solid ${icon}"></i><span>${escapeHtml(message)}</span><button type="button" aria-label="Dismiss"><i class="fa-regular fa-xmark"></i></button>`;
    const close = () => { el.classList.add('is-leaving'); setTimeout(() => el.remove(), 200); };
    el.querySelector('button').addEventListener('click', close);
    host.appendChild(el);
    setTimeout(close, kind === 'error' ? 7000 : 4200);
  }
  window.mmhToast = toast;

  async function postJSON(url, data) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken(), 'X-Requested-With': 'XMLHttpRequest' },
      credentials: 'same-origin',
      body: JSON.stringify(data || {}),
    });
    let payload = {};
    try { payload = await res.json(); } catch (e) { /* non-JSON error page */ }
    if (!res.ok || payload.ok === false) {
      const msg = payload.error || payload.message || (res.status === 403 ? 'You do not have permission to do that.' : 'Something went wrong. Please try again.');
      throw Object.assign(new Error(msg), { payload });
    }
    return payload;
  }
  window.mmhPost = postJSON;

  // ------------------------------------------------------------------ sidebar
  $$('[data-nav-toggle]').forEach(btn => btn.addEventListener('click', () => body.classList.toggle('mmh-nav-open')));
  $$('[data-nav-close]').forEach(el => el.addEventListener('click', () => body.classList.remove('mmh-nav-open')));
  $$('[data-collapse-toggle]').forEach(btn => btn.addEventListener('click', () => {
    const collapsed = body.classList.toggle('mmh-collapsed');
    try { localStorage.setItem('mmh-sidebar', collapsed ? 'collapsed' : 'open'); } catch (e) { /* private mode */ }
    window.dispatchEvent(new Event('resize'));
  }));
  const activeLink = $('.mmh-nav__link.is-active');
  if (activeLink) activeLink.scrollIntoView({ block: 'nearest' });

  // ------------------------------------------------------------------ dropdowns
  function closeDropdowns(except) {
    $$('[data-dropdown].is-open').forEach(dd => {
      if (dd === except) return;
      dd.classList.remove('is-open');
      const t = $('[data-dropdown-toggle]', dd);
      if (t) t.setAttribute('aria-expanded', 'false');
    });
  }
  $$('[data-dropdown]').forEach(dd => {
    const toggle = $('[data-dropdown-toggle]', dd);
    if (!toggle) return;
    toggle.addEventListener('click', e => {
      e.stopPropagation();
      const open = !dd.classList.contains('is-open');
      closeDropdowns(dd);
      dd.classList.toggle('is-open', open);
      toggle.setAttribute('aria-expanded', String(open));
    });
  });
  document.addEventListener('click', e => { if (!e.target.closest('[data-dropdown]')) closeDropdowns(); });

  // ------------------------------------------------------------------ command palette
  const palette = $('#mmh-palette');
  if (palette) {
    const input = $('input', palette);
    const list = $('.mmh-palette__results', palette);
    const searchUrl = palette.dataset.searchUrl;
    let commands = [];
    try { commands = JSON.parse($('#mmh-commands').textContent); } catch (e) { commands = []; }
    $$('.mmh-nav__link[data-palette-label]').forEach(a => {
      if (!commands.some(c => c.url === a.getAttribute('href'))) {
        commands.push({ title: a.dataset.paletteLabel, url: a.getAttribute('href'), icon: a.dataset.paletteIcon || 'fa-arrow-right', meta: 'Go to page' });
      }
    });
    $$('.mmh-nav__add[data-palette-add]').forEach(a => {
      commands.push({ title: `Add ${a.dataset.paletteAdd.toLowerCase()}`, url: a.getAttribute('href'), icon: 'fa-plus', meta: 'Create new' });
    });

    let items = [], active = 0, timer = null, seq = 0;

    function render(groups) {
      items = [];
      let html = '';
      groups.forEach(g => {
        if (!g.items.length) return;
        html += `<div class="mmh-palette__group">${escapeHtml(g.title)}</div>`;
        g.items.forEach(it => {
          const i = items.length;
          items.push(it);
          const icon = it.image ? `<img src="${escapeHtml(it.image)}" alt="">` : `<i class="fa-regular ${escapeHtml(it.icon || 'fa-arrow-right')}"></i>`;
          html += `<a class="mmh-palette__item" role="option" href="${escapeHtml(it.url)}" data-i="${i}">
            <span class="mmh-palette__icon">${icon}</span>
            <span class="mmh-palette__text"><strong>${escapeHtml(it.title)}</strong>${it.meta ? `<small>${escapeHtml(it.meta)}</small>` : ''}</span>
            <i class="fa-solid fa-arrow-turn-down-left"></i></a>`;
        });
      });
      list.innerHTML = html || `<div class="mmh-palette__empty"><i class="fa-regular fa-face-thinking" style="font-size:22px;display:block;margin-bottom:8px"></i>No matches. Try an order number, a phone number or a hamper name.</div>`;
      active = 0;
      highlight();
    }

    function highlight() {
      $$('.mmh-palette__item', list).forEach(el => el.classList.toggle('is-active', Number(el.dataset.i) === active));
      const el = $(`.mmh-palette__item[data-i="${active}"]`, list);
      if (el) el.scrollIntoView({ block: 'nearest' });
    }

    function localMatches(q) {
      const needle = q.toLowerCase();
      return commands.filter(c => !needle || c.title.toLowerCase().includes(needle)).slice(0, needle ? 8 : 10);
    }

    function update() {
      const q = input.value.trim();
      const local = { title: q ? 'Pages & actions' : 'Jump to', items: localMatches(q) };
      render([local]);
      clearTimeout(timer);
      if (q.length < 2 || !searchUrl) return;
      const mySeq = ++seq;
      timer = setTimeout(async () => {
        try {
          const res = await fetch(`${searchUrl}?q=${encodeURIComponent(q)}`, { credentials: 'same-origin' });
          const data = await res.json();
          if (mySeq !== seq) return;
          const grouped = {};
          (data.results || []).forEach(r => { (grouped[r.group] = grouped[r.group] || []).push(r); });
          render([...Object.keys(grouped).map(k => ({ title: k, items: grouped[k] })), local]);
        } catch (e) { /* keep local results */ }
      }, 160);
    }

    function open() {
      palette.classList.add('is-open');
      input.value = '';
      update();
      setTimeout(() => input.focus(), 10);
    }
    function close() { palette.classList.remove('is-open'); }
    window.mmhOpenPalette = open;

    $$('[data-palette-open]').forEach(b => b.addEventListener('click', open));
    palette.addEventListener('click', e => { if (e.target === palette) close(); });
    input.addEventListener('input', update);
    input.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown') { e.preventDefault(); active = Math.min(active + 1, items.length - 1); highlight(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); active = Math.max(active - 1, 0); highlight(); }
      else if (e.key === 'Enter') {
        e.preventDefault();
        const it = items[active];
        if (it) window.location.href = it.url;
      } else if (e.key === 'Escape') close();
    });
    list.addEventListener('mousemove', e => {
      const el = e.target.closest('.mmh-palette__item');
      if (el && Number(el.dataset.i) !== active) { active = Number(el.dataset.i); highlight(); }
    });
    document.addEventListener('keydown', e => {
      const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName) || document.activeElement.isContentEditable;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); palette.classList.contains('is-open') ? close() : open(); }
      else if (e.key === '/' && !typing && !palette.classList.contains('is-open')) { e.preventDefault(); open(); }
      else if (e.key === 'Escape') { close(); closeDropdowns(); body.classList.remove('mmh-nav-open'); }
    });
  }

  // ------------------------------------------------------------------ order status quick change
  const TONES = { pending: 'warning', confirmed: 'info', processing: 'violet', shipped: 'blue', delivered: 'good', cancelled: 'muted' };
  function setTone(select, status) {
    Object.values(TONES).forEach(t => select.classList.remove(`mmh-tone--${t}`));
    select.classList.add(`mmh-tone--${TONES[status] || 'muted'}`);
  }
  document.addEventListener('change', async e => {
    const select = e.target.closest('select.mmh-status-select');
    if (!select) return;
    const previous = select.dataset.current;
    const next = select.value;
    if (next === previous) return;
    if (next === 'cancelled' && !window.confirm('Cancel this order? Its stock will be returned and the customer will be emailed.')) {
      select.value = previous;
      return;
    }
    select.classList.add('is-saving');
    try {
      const data = await postJSON(select.dataset.url, { status: next });
      select.dataset.current = data.status;
      select.value = data.status;
      setTone(select, data.status);
      toast(data.message);
    } catch (err) {
      select.value = previous;
      setTone(select, previous);
      toast(err.message, 'error');
    } finally {
      select.classList.remove('is-saving');
    }
  });

  // ------------------------------------------------------------------ quick stock update
  document.addEventListener('submit', async e => {
    const form = e.target.closest('form.mmh-stock-form');
    if (!form) return;
    e.preventDefault();
    const input = $('input', form);
    const button = $('button', form);
    button.disabled = true;
    try {
      const data = await postJSON(form.action, { stock: input.value });
      toast(data.message);
      const row = form.closest('[data-stock-row]');
      if (row) {
        const badge = $('[data-stock-badge]', row);
        if (badge) {
          const n = data.stock;
          badge.className = `mmh-badge mmh-badge--${n === 0 ? 'critical' : n <= 5 ? 'warning' : 'good'}`;
          badge.textContent = n === 0 ? 'Out of stock' : `${n} left`;
        }
      }
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      button.disabled = false;
    }
  });

  // ------------------------------------------------------------------ COD collected
  document.addEventListener('click', async e => {
    const btn = e.target.closest('[data-collect-url]');
    if (!btn) return;
    e.preventDefault();
    if (!window.confirm('Record that the cash for this order has been received?')) return;
    btn.disabled = true;
    try {
      const data = await postJSON(btn.dataset.collectUrl, {});
      toast(data.message);
      setTimeout(() => window.location.reload(), 700);
    } catch (err) {
      toast(err.message, 'error');
      btn.disabled = false;
    }
  });

  // ------------------------------------------------------------------ change list niceties
  // Selected-row highlight is handled by Django; make whole rows clickable feel faster on touch.
  $$('#result_list tbody tr').forEach(tr => tr.addEventListener('dblclick', e => {
    if (e.target.closest('a, input, select, button, label')) return;
    const link = $('th a, td a', tr);
    if (link) window.location.href = link.href;
  }));
})();

/* Filters drawer for change lists */
(function () {
  'use strict';
  const filter = document.getElementById('changelist-filter');
  if (!filter) return;
  const active = !!filter.querySelector('#changelist-filter-extra-actions a[href*="?"]:not(.viewlink):not(.hidelink)') ||
    Array.from(new URLSearchParams(location.search).keys()).some(k => !['q', 'o', 'p', '_facets', 'e'].includes(k) && !/__(day|month|year)$/.test(k));
  let open = active;
  try { if (!active && localStorage.getItem('mmh-filters') === 'open') open = true; } catch (e) { /* ignore */ }
  document.body.classList.toggle('mmh-filters-open', open);

  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'button mmh-filter-btn';
  btn.setAttribute('aria-pressed', String(open));
  btn.setAttribute('aria-controls', 'changelist-filter');
  btn.innerHTML = '<i class="fa-regular fa-filter"></i>Filters' + (active ? ' <span class="mmh-filter-dot" title="Filters applied"></span>' : '');
  btn.addEventListener('click', () => {
    const now = document.body.classList.toggle('mmh-filters-open');
    btn.setAttribute('aria-pressed', String(now));
    try { localStorage.setItem('mmh-filters', now ? 'open' : 'closed'); } catch (e) { /* ignore */ }
  });
  const slot = document.querySelector('#changelist-search > div') || document.querySelector('#changelist .actions');
  if (slot) slot.appendChild(btn);
  else {
    const bar = document.createElement('div');
    bar.id = 'toolbar';
    bar.appendChild(btn);
    const host = document.querySelector('#changelist .changelist-form-container > div:not(#changelist-filter)');
    if (host) host.prepend(bar);
  }
})();
