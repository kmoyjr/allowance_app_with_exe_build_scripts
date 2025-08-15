// static/js/sessions.js
// Sessions module: multi-date selection for sessional codes.
// Opens its own modal and, on apply, updates the row's dates/hours then triggers a recalc.

(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const escapeHtml = s => (s || '').replace(/[&<>"']/g, m => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[m]));
  const ymd = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

  // If you want to fetch from /api/session-codes, you can; this static set is fine too.
  const CODES = new Set(['ET020', 'ET021', 'ET022', 'ETSAT', 'ETSUN', 'FT022', 'CASUALTY']);

  // Modal refs (must exist in HTML)
  const modal = $('#session-modal');
  const cal = $('#sess-cal');
  const label = $('#sess-label');
  const prev = $('#sess-prev');
  const next = $('#sess-next');
  const chips = $('#sess-chips');
  const hoursEl = $('#sess-hours');
  const classEl = $('#sess-class');
  const btnApply = $('#sess-apply');
  const btnCancel = $('#sess-cancel');

  if (!modal || !cal || !label || !prev || !next || !chips || !hoursEl || !btnApply || !btnCancel) {
    console.warn('[sessions] modal DOM not found; sessions disabled');
    window.Sessions = {
      handleTypeChange() { return false; },
      setClassificationOnRow() {}
    };
    return;
  }

  function renderCalendar(container, labelEl, year, monthIdx, selectedSet) {
    container.innerHTML = '';
    const names = ['January','February','March','April','May','June','July','August','September','October','November','December'];
    labelEl.textContent = `${names[monthIdx]} ${year}`;

    // DOW header
    ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].forEach(d => {
      const h = document.createElement('div');
      h.textContent = d;
      h.className = 'dow';
      container.appendChild(h);
    });

    const first = new Date(year, monthIdx, 1);
    const startPad = first.getDay();
    const dim = new Date(year, monthIdx + 1, 0).getDate();

    for (let i = 0; i < startPad; i++) {
      const p = document.createElement('div');
      p.className = 'pad';
      container.appendChild(p);
    }

    for (let day = 1; day <= dim; day++) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'day';
      b.textContent = day;
      const ds = ymd(new Date(year, monthIdx, day));
      b.dataset.date = ds;
      if (selectedSet.has(ds)) b.classList.add('selected');
      b.onclick = () => {
        if (selectedSet.has(ds)) {
          selectedSet.delete(ds);
          b.classList.remove('selected');
          removeChip(ds); // keep chips in sync
        } else {
          selectedSet.add(ds);
          b.classList.add('selected');
          addChip(ds); // keep chips in sync
        }
      };
      container.appendChild(b);
    }
  }

  // These operate on the modal's chip list; selection set is captured in openForRow()
  function addChip(val) {
    // de-dup
    const exist = [...chips.querySelectorAll('.chip')].some(c => c.dataset.val === val);
    if (exist) return;

    const div = document.createElement('div');
    div.className = 'chip';
    div.dataset.val = val;
    div.innerHTML = `<span>${escapeHtml(val)}</span><button title="remove">✕</button>`;
    chips.appendChild(div);
  }

  function removeChip(val) {
    const c = [...chips.querySelectorAll('.chip')].find(x => x.dataset.val === val);
    if (c) c.remove();
  }

  function rebuildChipsFromSet(set) {
    chips.innerHTML = '';
    Array.from(set).sort().forEach(addChip);
  }

  function openForRow(tr) {
    // Lock background and show modal
    document.body.classList.add('no-scroll');
    modal.classList.remove('hidden');

    // Classification is informative (server uses it). Leave visible for context.
    classEl.value = tr.dataset.classification || '';

    // Use existing row hours as default per-date hours
    hoursEl.value = tr.querySelector('.hours').value || '';

    // Build selected set from existing row data
    const selected = new Set();
    try {
      const existing = JSON.parse(tr.dataset.otDates || '[]');
      (existing || []).forEach(d => selected.add(String(d)));
    } catch {}

    // Keep chip-clicks in sync with selection + calendar
    // (delegate so it works for future chips too)
    function onChipClick(e) {
      if (!e.target || e.target.tagName !== 'BUTTON') return;
      const chipEl = e.target.closest('.chip');
      const val = chipEl?.dataset?.val;
      if (!val) return;
      // remove from set and calendar
      selected.delete(val);
      chipEl.remove();
      const dayBtn = cal.querySelector(`.day[data-date="${val}"]`);
      if (dayBtn) dayBtn.classList.remove('selected');
    }
    chips.addEventListener('click', onChipClick, { once: false });

    // Initial calendar month: first selected date or today
    let base = selected.size ? new Date([...selected][0]) : new Date();
    let cy = base.getFullYear(), cm = base.getMonth();

    function refreshCal() { renderCalendar(cal, label, cy, cm, selected); }
    prev.onclick = () => { cm--; if (cm < 0) { cm = 11; cy--; } refreshCal(); };
    next.onclick = () => { cm++; if (cm > 11) { cm = 0; cy++; } refreshCal(); };
    refreshCal();
    rebuildChipsFromSet(selected);

    btnCancel.onclick = close;

    btnApply.onclick = () => {
      const hrs = parseFloat(hoursEl.value || '0') || 0;
      const arr = Array.from(selected).sort();

      // Push changes back to the row using App helpers (keeps row chips in sync)
      if (window.App && typeof window.App.setRowOtDates === 'function') {
        window.App.setRowOtDates(tr, arr);
      } else {
        // Fallback
        tr.dataset.otDates = JSON.stringify(arr);
      }

      // Hours go in the row's hours field (uniform hours per selected date)
      tr.querySelector('.hours').value = hrs ? String(hrs) : '';
      // Occurrences helpful for per-day extras (not used by session calc, but harmless)
      tr.querySelector('.occ').value = arr.length ? String(arr.length) : '';

      // Recalculate
      if (window.App && typeof window.App.calcRow === 'function') {
        window.App.calcRow(tr);
      } else {
        tr.querySelector('.hours').dispatchEvent(new Event('input', { bubbles: true }));
      }

      close();
    };

    function close() {
      modal.classList.add('hidden');
      document.body.classList.remove('no-scroll');
      // Clean up the chip click listener to avoid leaks if you want:
      // chips.removeEventListener('click', onChipClick);
    }
  }

  // Public API used by app.js
  window.Sessions = {
    handleTypeChange(tr, code) {
      code = (code || '').toUpperCase();
      if (!CODES.has(code)) return false;
      openForRow(tr);
      return true;
    },
    setClassificationOnRow(tr, klass) {
      tr.dataset.classification = klass || '';
    }
  };
})();
