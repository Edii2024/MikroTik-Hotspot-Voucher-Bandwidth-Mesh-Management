/* SuuLink Voucher Wifi admin panel helpers — developed by SuuLink (https://suulink.com) (AdminLTE 3 + jQuery). */
window.MV = (function () {
  const TOKEN_KEY = 'mv_token';
  const ROLE_KEY = 'mv_role';
  const LEVEL = { reseller: 1, operator: 2, admin: 3, super_admin: 4 };
  let settings = {};
  let cacheSites = null, cachePlans = null;

  function token() { try { return localStorage.getItem(TOKEN_KEY); } catch (e) { return null; } }
  function role() { try { return localStorage.getItem(ROLE_KEY) || 'operator'; } catch (e) { return 'operator'; } }
  function can(min) { return (LEVEL[role()] || 0) >= LEVEL[min]; }
  // Signing out here also signs out the mobile app (same origin, shared session).
  function logout() {
    try { [TOKEN_KEY, ROLE_KEY, 'mv_user', 'mv_mobile_auth'].forEach(k => localStorage.removeItem(k)); } catch (e) {}
    location.href = '/admin/login';
  }

  async function api(method, path, body) {
    const opts = { method, headers: { 'Authorization': 'Bearer ' + token() } };
    if (body instanceof FormData) opts.body = body;  // browser sets the multipart boundary
    else if (body !== undefined) { opts.headers['Content-Type'] = 'application/json'; opts.body = JSON.stringify(body); }
    const r = await fetch(path, opts);
    if (r.status === 401) { logout(); throw new Error('Session expired'); }
    const ct = r.headers.get('content-type') || '';
    const data = ct.includes('json') ? await r.json() : await r.text();
    if (!r.ok) {
      let msg = data && data.detail ? data.detail : r.statusText;
      if (Array.isArray(msg)) msg = msg.map(e => (e.loc || []).slice(-1)[0] + ': ' + e.msg).join('; ');
      else if (typeof msg === 'object') msg = Object.entries(msg).map(([k, v]) => k + ': ' + v).join('; ');
      throw new Error(msg);
    }
    return data;
  }

  function toast(msg, type) {
    $(document).Toasts('create', {
      class: 'bg-' + (type || 'success'), title: type === 'danger' ? 'Error' : 'Done',
      body: esc(msg), autohide: true, delay: type === 'danger' ? 7000 : 3000
    });
  }
  const fail = e => toast(e.message || String(e), 'danger');

  function esc(s) {
    return String(s === null || s === undefined ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  function bytes(n) {
    n = Number(n || 0); const u = ['B', 'KB', 'MB', 'GB', 'TB']; let i = 0;
    while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return (i ? n.toFixed(1) : n) + ' ' + u[i];
  }
  function speed(k) { k = Number(k || 0); return k >= 1024 ? (k / 1024).toFixed(k % 1024 ? 1 : 0) + ' Mbps' : k + ' kbps'; }
  function dt(s) { if (!s) return '<span class="text-muted">-</span>'; const d = new Date(s + (s.endsWith('Z') ? '' : 'Z')); return d.toLocaleString(); }
  function money(v) { return (settings.currency || '') + ' ' + Number(v || 0).toFixed(2); }
  function badge(status) {
    const map = { unused: 'secondary', active: 'success', expired: 'dark', disabled: 'danger', online: 'success',
      offline: 'danger', unknown: 'secondary', gateway: 'primary', node: 'info', standalone: 'purple',
      allow: 'success', block: 'danger', limit: 'warning', super_admin: 'danger', admin: 'primary',
      operator: 'info', reseller: 'warning', critical: 'danger', warning: 'warning', info: 'info',
      open: 'warning', resolved: 'success', hotspot: 'primary', router: 'danger', portal: 'info', panel: 'purple' };
    return `<span class="badge badge-${map[status] || 'light'}">${esc(status)}</span>`;
  }

  /* ---------- theme (light / dark / system) ---------- */
  const THEME_KEY = 'mv_theme';
  const mq = window.matchMedia('(prefers-color-scheme: dark)');
  function themePref() { try { return localStorage.getItem(THEME_KEY) || 'system'; } catch (e) { return 'system'; } }
  function isDark() { return document.documentElement.getAttribute('data-theme') === 'dark'; }
  function applyTheme(pref) {
    const dark = pref === 'dark' || (pref === 'system' && mq.matches);
    document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
    $('#mvThemeIcon').attr('class', pref === 'system' ? 'fas fa-adjust' : dark ? 'far fa-moon' : 'far fa-sun');
    $('.mv-theme').removeClass('active').filter(`[data-theme="${pref}"]`).addClass('active');
    chartDefaults();
    $(document).trigger('mv:theme', [dark]);
  }
  function setTheme(pref) { try { localStorage.setItem(THEME_KEY, pref); } catch (e) {} applyTheme(pref); }
  mq.addEventListener && mq.addEventListener('change', () => { if (themePref() === 'system') applyTheme('system'); });

  /* colours read from CSS tokens so charts match the active theme */
  function cssVar(name) { return getComputedStyle(document.documentElement).getPropertyValue(name).trim(); }
  const PALETTE = ['#22c55e', '#0ea5e9', '#a78bfa', '#f59e0b', '#f43f5e', '#14b8a6', '#eab308', '#64748b'];
  function chartDefaults() {
    if (!window.Chart) return;
    Chart.defaults.font.family = cssVar('--font-sans') || 'sans-serif';
    Chart.defaults.color = cssVar('--fg-muted');
    Chart.defaults.borderColor = cssVar('--border');
    Chart.defaults.plugins.tooltip.backgroundColor = isDark() ? '#0b1220' : '#0f172a';
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 8;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.legend.labels.boxWidth = 8;
  }

  async function sites(force) { if (!cacheSites || force) cacheSites = await api('GET', '/api/v1/sites'); return cacheSites; }
  async function plans(force) { if (!cachePlans || force) cachePlans = await api('GET', '/api/v1/plans'); return cachePlans; }
  async function fillSelect(sel, items, label, value, blank) {
    const $s = $(sel).empty();
    if (blank !== undefined) $s.append(`<option value="">${esc(blank)}</option>`);
    items.forEach(i => $s.append(`<option value="${esc(i[value || 'id'])}">${esc(typeof label === 'function' ? label(i) : i[label || 'name'])}</option>`));
  }

  /* ---------- generic modal form ---------- */
  function fieldHtml(f, val) {
    const id = 'f_' + f.key, col = f.col || 12, req = f.required ? 'required' : '';
    const helpText = f.help || (f.type === 'image' ? 'PNG, JPG, GIF, WebP or ICO, up to 2 MB.' : '');
    const help = helpText ? `<small class="form-text text-muted">${esc(helpText)}</small>` : '';
    if (f.type === 'section') return `<div class="col-12"><h6 class="text-primary border-bottom pb-1 mt-2">${esc(f.label)}</h6></div>`;
    if (f.type === 'checkbox') {
      return `<div class="col-md-${col}"><div class="custom-control custom-switch my-2">
        <input type="checkbox" class="custom-control-input" id="${id}" data-key="${f.key}" ${val ? 'checked' : ''}>
        <label class="custom-control-label" for="${id}">${esc(f.label)}</label>${help}</div></div>`;
    }
    let input;
    if (f.type === 'select') {
      const opts = (f.options || []).map(o => {
        const [v, l] = Array.isArray(o) ? o : (typeof o === 'object' ? [o.value, o.label] : [o, o]);
        const sel = Array.isArray(val) ? val.map(String).includes(String(v)) : String(v) === String(val);
        return `<option value="${esc(v)}" ${sel ? 'selected' : ''}>${esc(l)}</option>`;
      }).join('');
      input = `<select class="form-control" id="${id}" data-key="${f.key}" ${f.multiple ? 'multiple' : ''} ${req}>${opts}</select>`;
    } else if (f.type === 'image') {
      const v = val || '';
      input = `<div class="input-group">
          <input type="text" class="form-control mv-image-url" id="${id}" data-key="${f.key}" value="${esc(v)}" placeholder="Upload an image or paste a URL">
          <div class="input-group-append">
            <label class="btn btn-outline-secondary mb-0" title="Upload image"><i class="fas fa-upload"></i> Upload
              <input type="file" class="d-none mv-upload" data-target="${id}" accept="image/png,image/jpeg,image/gif,image/webp,image/x-icon"></label>
            <button type="button" class="btn btn-outline-secondary mv-image-clear" data-target="${id}" title="Remove image"><i class="fas fa-times"></i></button>
          </div>
        </div>
        <img id="${id}_thumb" class="mv-image-thumb mt-2 ${v ? '' : 'd-none'}" src="${esc(v)}" alt="" style="max-height:56px;max-width:100%;border-radius:6px">`;
    } else if (f.type === 'textarea') {
      input = `<textarea class="form-control ${f.mono ? 'text-monospace' : ''}" rows="${f.rows || 3}" id="${id}" data-key="${f.key}" ${req}>${esc(val)}</textarea>`;
    } else {
      const t = f.type || 'text';
      const v = val === undefined || val === null ? '' : val;
      input = `<input type="${t}" class="form-control" id="${id}" data-key="${f.key}" value="${esc(v)}" ${req}
        ${f.min !== undefined ? 'min="' + f.min + '"' : ''} ${f.step ? 'step="' + f.step + '"' : ''} placeholder="${esc(f.placeholder || '')}">`;
    }
    return `<div class="col-md-${col}"><div class="form-group"><label for="${id}">${esc(f.label)}${f.required ? ' *' : ''}</label>${input}${help}</div></div>`;
  }

  function readForm($root, fields) {
    const out = {};
    fields.forEach(f => {
      if (f.type === 'section') return;
      const $el = $root.find(`[data-key="${f.key}"]`);
      if (!$el.length) return;
      let v;
      if (f.type === 'checkbox') v = $el.is(':checked');
      else if (f.multiple) v = ($el.val() || []).map(x => f.numeric ? Number(x) : x);
      else if (f.type === 'number') v = $el.val() === '' ? 0 : Number($el.val());
      else v = $el.val();
      if (f.type === 'password' && !v) return;
      if (f.numeric && !f.multiple) v = v === '' ? null : Number(v);
      out[f.key] = v;
    });
    return out;
  }

  function form({ title, fields, values, onSubmit, size, submitLabel }) {
    values = values || {};
    const $m = $('#mvModal');
    $m.find('.modal-dialog').attr('class', 'modal-dialog modal-dialog-scrollable ' + (size || 'modal-lg'));
    $m.find('.modal-title').text(title);
    $m.find('.modal-body').html(`<form id="mvForm"><div class="row">${fields.map(f => fieldHtml(f, values[f.key] !== undefined ? values[f.key] : f.default)).join('')}</div></form>`);
    $m.find('#mvSubmit').text(submitLabel || 'Save').off('click').on('click', async function () {
      const el = document.getElementById('mvForm');
      if (!el.reportValidity()) return;
      const btn = $(this).prop('disabled', true);
      try { await onSubmit(readForm($m, fields)); $m.modal('hide'); }
      catch (e) { fail(e); }
      finally { btn.prop('disabled', false); }
    });
    $m.modal('show');
    return $m;
  }

  function confirmBox(msg) { return window.confirm(msg); }

  /* ---------- generic CRUD table ---------- */
  function crud(cfg) {
    const $t = $(cfg.el);
    async function load() {
      try {
        let rows = await api('GET', typeof cfg.endpoint === 'function' ? cfg.endpoint() : cfg.endpoint);
        if (cfg.transform) rows = cfg.transform(rows);
        const head = cfg.columns.map(c => `<th>${esc(c.label)}</th>`).join('') + '<th class="text-right">Actions</th>';
        const body = rows.length ? rows.map(r => {
          const tds = cfg.columns.map(c => `<td>${c.render ? c.render(r[c.key], r) : esc(r[c.key])}</td>`).join('');
          const acts = (cfg.actions || []).filter(a => !a.role || can(a.role)).map((a, i) =>
            `<button class="btn btn-xs btn-${a.btn || 'default'} mr-1 act" data-i="${i}" data-id="${r.id}" title="${esc(a.label)}"><i class="fas ${a.icon}"></i>${a.text ? ' ' + esc(a.label) : ''}</button>`).join('');
          const edit = cfg.fields && can(cfg.editRole || 'admin') ? `<button class="btn btn-xs btn-primary mr-1 edit" data-id="${r.id}" title="Edit"><i class="fas fa-pen"></i></button>` : '';
          const del = cfg.canDelete && can(cfg.deleteRole || 'admin') ? `<button class="btn btn-xs btn-danger del" data-id="${r.id}" title="Delete"><i class="fas fa-trash"></i></button>` : '';
          return `<tr>${tds}<td class="text-right text-nowrap">${acts}${edit}${del}</td></tr>`;
        }).join('') : `<tr><td colspan="${cfg.columns.length + 1}" class="text-center text-muted py-4">${esc(cfg.empty || 'Nothing here yet')}</td></tr>`;
        $t.html(`<table class="table table-hover table-sm mb-0"><thead class="thead-light"><tr>${head}</tr></thead><tbody>${body}</tbody></table>`);
        $t.find('.edit').on('click', function () { open(rows.find(x => x.id == $(this).data('id'))); });
        $t.find('.del').on('click', async function () {
          if (!confirmBox('Delete this item?')) return;
          try { await api('DELETE', cfg.endpointBase + '/' + $(this).data('id')); toast('Deleted'); load(); } catch (e) { fail(e); }
        });
        $t.find('.act').on('click', function () {
          const row = rows.find(x => x.id == $(this).data('id'));
          Promise.resolve(cfg.actions[$(this).data('i')].onClick(row, load)).catch(fail);
        });
        if (cfg.onLoad) cfg.onLoad(rows);
      } catch (e) { fail(e); }
    }
    function open(row) {
      const fields = typeof cfg.fields === 'function' ? cfg.fields(row) : cfg.fields;
      form({
        title: (row ? 'Edit ' : 'New ') + cfg.title, fields, values: row || cfg.defaults || {}, size: cfg.size,
        onSubmit: async (data) => {
          if (cfg.beforeSave) data = cfg.beforeSave(data, row);
          if (row) await api('PUT', cfg.endpointBase + '/' + row.id, data);
          else await api('POST', cfg.endpointBase, data);
          toast(cfg.title + ' saved'); load();
        }
      });
    }
    if (cfg.addBtn) $(cfg.addBtn).on('click', () => open(null));
    load();
    return { load, open };
  }

  /* ---------- package (plan) form, shared by the Plans page and the Portal Designer ---------- */
  function planFields(row, siteList) {
    return [
      { type: 'section', label: 'Package' },
      { key: 'name', label: 'Display name', required: true, col: 6, placeholder: '1 Day · 5 Mbps' },
      { key: 'profile_name', label: 'Router profile name', required: true, col: 3, placeholder: 'day-5m', help: row ? 'Cannot change' : 'Letters, digits, - _ .' },
      { key: 'price', label: 'Price', type: 'number', step: '0.01', min: 0, col: 3 },
      { key: 'description', label: 'Description (shown on portal)', col: 9 },
      { key: 'color', label: 'Colour', type: 'color', col: 3, default: '#22c55e' },
      { type: 'section', label: 'Bandwidth (kbps · 1024 = 1 Mbps)' },
      { key: 'download_kbps', label: 'Download', type: 'number', min: 0, col: 3, default: 2048 },
      { key: 'upload_kbps', label: 'Upload', type: 'number', min: 0, col: 3, default: 1024 },
      { key: 'burst_download_kbps', label: 'Burst download', type: 'number', min: 0, col: 3, default: 0, help: '0 = no burst' },
      { key: 'burst_upload_kbps', label: 'Burst upload', type: 'number', min: 0, col: 3, default: 0 },
      { key: 'burst_threshold_percent', label: 'Burst threshold %', type: 'number', min: 1, col: 3, default: 75 },
      { key: 'burst_time_s', label: 'Burst time (s)', type: 'number', min: 1, col: 3, default: 8 },
      { key: 'min_download_kbps', label: 'Guaranteed download', type: 'number', min: 0, col: 3, default: 0, help: 'limit-at (CIR)' },
      { key: 'min_upload_kbps', label: 'Guaranteed upload', type: 'number', min: 0, col: 3, default: 0 },
      { key: 'priority', label: 'Priority', type: 'select', numeric: true, col: 3, default: 8,
        options: [1, 2, 3, 4, 5, 6, 7, 8].map(n => [n, n + (n === 1 ? ' (highest)' : n === 8 ? ' (lowest/default)' : '')]) },
      { key: 'address_list', label: 'Firewall address-list', col: 3, help: 'For mangle/QoS rules (optional)' },
      { key: 'idle_timeout', label: 'Idle timeout', col: 3, default: '5m' },
      { key: 'shared_users', label: 'Devices at once', type: 'number', min: 1, col: 3, default: 1 },
      { type: 'section', label: 'Quotas & validity' },
      { key: 'validity_hours', label: 'Validity (hours after 1st login)', type: 'number', min: 0, col: 4, default: 24, help: '0 = no expiry' },
      { key: 'time_limit_minutes', label: 'Online time quota (min)', type: 'number', min: 0, col: 4, default: 0, help: '0 = unlimited' },
      { key: 'data_limit_mb', label: 'Data quota (MB)', type: 'number', min: 0, col: 4, default: 0, help: '0 = unlimited' },
      { key: 'lock_to_device', label: 'Lock voucher to first device (MAC)', type: 'checkbox', col: 6, default: true },
      { key: 'is_active', label: 'Active (can be sold)', type: 'checkbox', col: 6, default: true },
      { type: 'section', label: 'Captive portal' },
      { key: 'show_on_portal', label: 'Show on captive portal', type: 'checkbox', col: 4, default: true },
      { key: 'badge', label: 'Highlight badge', col: 4, placeholder: 'Popular / Best value', help: 'Optional, max 30 characters' },
      { key: 'sort_order', label: 'Display order', type: 'number', col: 4, default: 0, help: 'Lower shows first' },
      { key: 'portal_site_ids', label: 'Show only on these sites', type: 'select', multiple: true, numeric: true, col: 12,
        options: (siteList || []).map(s => [s.id, s.name]), help: 'Leave empty to show on every site (Ctrl/⌘-click to pick several)' },
    ];
  }

  /* open critical alerts as a counter on the Security Center menu item */
  async function securityBadge() {
    try {
      const s = await api('GET', '/api/v1/security/summary');
      const $p = $('.nav-sidebar a[href="/admin/security"] p');
      $p.find('.mv-sec-count').remove();
      if (s.open_critical) $p.append(` <span class="right badge badge-danger mv-sec-count" title="Open critical alerts">${s.open_critical}</span>`);
      $(document).trigger('mv:security', [s]);
    } catch (e) { /* non-essential */ }
  }

  async function boot() {
    if (!token()) return logout();
    try {
      const [me, pub] = await Promise.all([api('GET', '/api/v1/auth/me'), fetch('/api/v1/public-settings').then(r => r.json())]);
      settings = pub;
      try { localStorage.setItem(ROLE_KEY, me.role); localStorage.setItem('mv_user', me.username); } catch (e) {}
      const who = me.full_name || me.username || '';
      $('#mvUser').text(who);
      $('#mvAvatar').text(who.split(/\s+/).filter(Boolean).slice(0, 2).map(w => w[0]).join('').toUpperCase() || '?');
      $('#mvRole').html(badge(me.role));
      if (me.role === 'reseller') $('#mvCredit').removeClass('d-none').find('span').text(money(me.credit));
      $('.brand-text').text(pub.company_name || 'SuuLink Voucher Wifi');
      if (pub.company_logo_url) { $('.brand-image').attr('src', pub.company_logo_url).removeClass('d-none'); $('.brand-mark').addClass('d-none'); }
      if (pub.panel_skin === 'light') $('.main-sidebar').removeClass('sidebar-dark-primary').addClass('sidebar-light-primary');
      $('[data-role]').each(function () { if (!can($(this).data('role'))) $(this).remove(); });
      $(document).trigger('mv:ready', [me]);
      if (can('operator')) securityBadge();
    } catch (e) { fail(e); }
  }

  return { fieldHtml, readForm, api, toast, fail, esc, bytes, speed, dt, money, badge, form, crud, sites, plans, fillSelect, can, role,
    token, logout, boot, confirmBox, securityBadge, planFields, setTheme, applyTheme, themePref, isDark, cssVar, chartDefaults, PALETTE,
    get settings() { return settings; } };
})();

$(function () {
  MV.applyTheme(MV.themePref());
  $(document).on('click', '.mv-theme', function (e) { e.preventDefault(); MV.setTheme($(this).data('theme')); });
  if (location.pathname !== '/admin/login') MV.boot();
  $('#mvLogout').on('click', e => { e.preventDefault(); MV.logout(); });

  /* image fields: upload, paste URL, remove (works for any MV.fieldHtml type:'image') */
  function setImage(id, url) {
    $('#' + id).val(url).trigger('change');
    $('#' + id + '_thumb').attr('src', url).toggleClass('d-none', !url);
  }
  $(document).on('change', '.mv-upload', async function () {
    const file = this.files && this.files[0], id = $(this).data('target'), $btn = $(this).closest('label');
    this.value = '';  // allow re-selecting the same file
    if (!file) return;
    const fd = new FormData(); fd.append('file', file);
    $btn.addClass('disabled').find('i').attr('class', 'fas fa-spinner fa-spin');
    try { const r = await MV.api('POST', '/api/v1/uploads/image', fd); setImage(id, r.url); MV.toast('Image uploaded - remember to save'); }
    catch (e) { MV.fail(e); }
    finally { $btn.removeClass('disabled').find('i').attr('class', 'fas fa-upload'); }
  });
  $(document).on('click', '.mv-image-clear', function () { setImage($(this).data('target'), ''); });
  $(document).on('input', '.mv-image-url', function () {
    $('#' + this.id + '_thumb').attr('src', this.value).toggleClass('d-none', !this.value);
  });
});
