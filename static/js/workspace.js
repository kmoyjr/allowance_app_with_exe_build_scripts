/* workspace.js
 * Shared client helpers for the Allowance App.
 * - Recompute button -> POST /api/workspaces/<ws_id>/recompute
 * - Refresh Entry table (rate/amount) after recompute
 * - Small utilities with safe fallbacks
 *
 * Usage (in template):
 *   <script src="{{ url_for('static', filename='js/workspace.js') }}"></script>
 * or include this file at the end of <body>:
 *   <script src="/static/js/workspace.js"></script>
 * Make sure it's loaded after your base utilities (el(), toast(), getWsId()).
 */
(function () {
  'use strict';

  // ---------- Small utilities (safe fallbacks) ----------
  function $(sel, root) { return (root || document).querySelector(sel); }
  function $all(sel, root) { return Array.from((root || document).querySelectorAll(sel)); }

  // toast fallback
  function _toast(msg) {
    if (typeof window.toast === 'function') { window.toast(msg); return; }
    console.log('[toast]', msg);
    try { if (window.UIkit) UIkit.notification(msg); } catch (_e) {}
  }

  // Workspace ID resolver
  function _getWsId() {
    try {
      if (typeof window.getWsId === 'function') {
        const v = window.getWsId();
        if (v) return String(v).trim();
      }
    } catch (_e) {}
    // common inputs
    const ids = ['#workspace-id', '#ws-id', '[name=\"workspace_id\"]', '[name=\"ws_id\"]'];
    for (const sel of ids) {
      const el = $(sel);
      if (el && el.value && String(el.value).trim()) return String(el.value).trim();
    }
    // server-provided global, e.g. on summary page
    if (window.CURRENT_WS_ID) return String(window.CURRENT_WS_ID).trim();
    return '';
  }

  // Build a stable row key (matches server row_key in ws_save)
  function makeRowKey(r) {
    try {
      return JSON.stringify({
        emp_id: r.emp_id || '',
        allowance_type: (r.allowance_type || '').toUpperCase(),
        notes: r.notes || '',
        ot_dates: r.ot_dates || []
      });
    } catch (_e) {
      return '';
    }
  }

  // Map current Entry table rows by rowkey (if present)
  function mapEntryTableByKey() {
    const map = new Map();
    $all('#entry-body tr').forEach(tr => {
      const key = tr.dataset.rowkey || '';
      if (key) map.set(key, tr);
    });
    return map;
  }

  // Update Entry table fields from workspace doc
  function updateEntryTableFromDoc(doc) {
    if (!doc || !Array.isArray(doc.rows)) return;
    const tbody = $('#entry-body');
    if (!tbody) return;

    const byKey = mapEntryTableByKey();
    if (byKey.size > 0) {
      // Match by data-rowkey for correctness
      doc.rows.forEach(r => {
        const key = makeRowKey(r);
        const tr = byKey.get(key);
        if (!tr) return;
        const rateEl = tr.querySelector('.rate');
        const amtEl  = tr.querySelector('.amount');
        if (rateEl) rateEl.value = r.rate ?? '';
        if (amtEl)  amtEl.value  = r.amount ?? '';
      });
      return;
    }

    // Fallback: match by row index
    const trs = $all('tr', tbody);
    doc.rows.forEach((r, i) => {
      const tr = trs[i]; if (!tr) return;
      const rateEl = tr.querySelector('.rate');
      const amtEl  = tr.querySelector('.amount');
      if (rateEl) rateEl.value = r.rate ?? '';
      if (amtEl)  amtEl.value  = r.amount ?? '';
    });
  }

  // Simple helper to fetch latest doc
  async function fetchWorkspaceDoc(wsId) {
    const res = await fetch(`/api/workspaces/${encodeURIComponent(wsId)}`, { credentials: 'same-origin' });
    if (!res.ok) throw new Error(`GET doc HTTP ${res.status}`);
    return res.json();
  }

  // Set recompute / autosave status text using local time in Jamaica
  function setStatus(elSelector, prefix) {
    const el = $(elSelector);
    if (!el) return;
    const stamp = new Date().toLocaleString('en-JM', { timeZone: 'America/Jamaica' });
    el.textContent = `${prefix} at ${stamp}`;
  }

  // ---------- Public: recomputeWorkspace ----------
  async function recomputeWorkspace() {
    const wsId = _getWsId();
    if (!wsId) { _toast('Enter a workspace ID first.'); return; }

    const btn = $('#recomputeBtn');
    const original = btn ? btn.textContent : '';
    if (btn) { btn.disabled = true; btn.textContent = 'Recomputing…'; }

    try {
      const res = await fetch(`/api/workspaces/${encodeURIComponent(wsId)}/recompute`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin'
      });

      const ct = (res.headers.get('content-type') || '').toLowerCase();
      const body = await (ct.includes('application/json') ? res.json() : res.text().catch(()=>'') );
      if (!res.ok) {
        if (res.status === 401 || res.status === 403 || res.status === 302 || (typeof body === 'string' && body.includes('<html'))) {
          _toast('Session expired—please sign in again.');
          window.location.href = '/login';
          return;
        }
        throw new Error(`HTTP ${res.status}`);
      }

      const js = (typeof body === 'object' && body) ? body : {};
      _toast(`Recomputed ${js.changed ?? 0} of ${js.total ?? 0} rows`);
      setStatus('#recompute-status', 'recomputed');

      // Update Entry table values in place
      try {
        const doc = await fetchWorkspaceDoc(wsId);
        updateEntryTableFromDoc(doc);
      } catch (e) {
        console.warn('Failed to refresh workspace doc after recompute:', e);
      }
    } catch (e) {
      console.error('recomputeWorkspace error:', e);
      _toast('Recompute failed.');
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = original; }
    }
  }

  // ---------- Wire up events ----------
  function bindRecompute() {
    const btn = $('#recomputeBtn');
    if (btn && !btn._recomputeBound) {
      btn.addEventListener('click', recomputeWorkspace);
      btn._recomputeBound = true;
    }
    // Any element with data-action="recompute"
    $all('[data-action=\"recompute\"]').forEach(el => {
      if (!el._recomputeBound) {
        el.addEventListener('click', recomputeWorkspace);
        el._recomputeBound = true;
      }
    });

    // Keyboard shortcut: Alt+R
    if (!window._recomputeHotkeyBound) {
      document.addEventListener('keydown', (e) => {
        if (e.altKey && (e.key === 'r' || e.key === 'R')) {
          e.preventDefault();
          recomputeWorkspace();
        }
      });
      window._recomputeHotkeyBound = true;
    }
  }

  // Init after DOM ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindRecompute);
  } else {
    bindRecompute();
  }

  // Expose a few helpers if you need to call from elsewhere
  window.recomputeWorkspace = recomputeWorkspace;
  window.makeRowKey = makeRowKey;
  window.updateEntryTableFromDoc = updateEntryTableFromDoc;
})();
