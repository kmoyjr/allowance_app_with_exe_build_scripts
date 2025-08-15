(() => {
    const MAX_ROWS = 2000;
    const ADD_CHUNK = 10;
  
    const el = (sel, root=document) => root.querySelector(sel);
    const els = (sel, root=document) => [...root.querySelectorAll(sel)];
    const fmt = n => (n === null || n === undefined || n === '') ? '' : Number(n).toFixed(2);
  
    let EMPLOYEES = [];     // [{id,name,trn}]
    let ALLOWANCES = [];    // [{type, description, mode, multiplier, day_rate, code, per_hour_formula}]
    let ALLOW_MAP = {};     // type -> object
    let PAYCYCLES = [];     // [{paycycle,...}]
    let CONFIG = { autosave_minutes: 1 };

    // expose a couple of internals so sessions.js / acting.js can reuse them
    window.App = window.App || {};

  
    let WORK = { rows: [], meta: {} };
    let WORK_ID = '';
    let AUTOSAVE_TIMER = null;
    let WORK_TIMER_STARTED_AT = null; // for six-sigma style timing
  
    document.addEventListener('DOMContentLoaded', init);
  
    async function fetchUserPrefs(){
      const res = await fetch('/api/user/prefs');
      return await res.json();
    }
    async function init() {
      log('[init]');
      // cache refs
      const prefs = await fetchUserPrefs();
      const wsInput = el('#ws-id');
      if (!wsInput.value && prefs?.last_ws){
        wsInput.value = prefs.last_ws;
        }
      const btnLoad = el('#btn-load');
      const btnSave = el('#btn-save');
      const btnAdd = el('#btn-add-rows');
      const paySel = el('#paycycle-select');
      
      //const wsInput = el('#ws-id');
      
  
      // fetch bootstrap data
      await Promise.all([
        fetchEmployees(),
        fetchAllowances(),
        fetchPaycycles(),
        fetchConfig()
      ]);
  
      buildDatalists();
      buildPaycycleSelect();
  
      // wire controls
      btnLoad.addEventListener('click', onLoad);
      btnSave.addEventListener('click', onSave);
      btnAdd.addEventListener('click', () => addRows(ADD_CHUNK));
      paySel.addEventListener('change', () => {
        WORK.meta.paycycle = paySel.value;
        markDirty();
      });
  
      // summary/export links (update when WS changes)
      el('#btn-summary').addEventListener('click', e => {
        e.preventDefault();
        const id = getWsId();
        if(!id) return;
        window.open(`/summary/${encodeURIComponent(id)}`, '_blank');
      });
      el('#btn-export').addEventListener('click', e => {
        e.preventDefault();
        const id = getWsId();
        if(!id) return;
        window.open(`/export/${encodeURIComponent(id)}.csv`, '_blank');
      });
  
      // table scaffolding
      ensureRows(10); // start with 50 blanks
  
      // workspace
      const defaultWs = wsInput.value.trim();
      if (defaultWs) {
        await loadWorkspace(defaultWs);
      }
  
      // autosave loop
   //   startAutosave();
  
      // update Summary/Export URLs live
      wsInput.addEventListener('input', syncLinks);
  
      // track editing time
      el('#entry-body').addEventListener('input', startWorkTimerIfNeeded);
    }
  
    function syncLinks(){
      const id = getWsId();
      el('#btn-summary').href = id ? `/summary/${encodeURIComponent(id)}` : '#';
      el('#btn-export').href = id ? `/export/${encodeURIComponent(id)}.csv` : '#';
    }
  
    function getWsId(){ return el('#ws-id').value.trim(); }
  
    function buildDatalists(){
      // Employee IDs (filtered)
      let dl = document.getElementById('dl-empids');
      if(!dl){
        dl = document.createElement('datalist');
        dl.id = 'dl-empids';
        document.body.appendChild(dl);
      }
      const filtered = EMPLOYEES.filter(currentEmpFilter);
      dl.innerHTML = filtered.map(e => `<option value="${escapeHtml(e.id)}">${escapeHtml(e.name)}${e.unit ? ' — '+escapeHtml(e.unit) : ''}</option>`).join('');
    
      // Allowance Types (unchanged)
      let dl2 = document.getElementById('dl-allow');
      if(!dl2){
        dl2 = document.createElement('datalist');
        dl2.id = 'dl-allow';
        document.body.appendChild(dl2);
      }
      dl2.innerHTML = ALLOWANCES.map(a => `<option value="${escapeHtml(a.type)}">${escapeHtml(a.description||'')}</option>`).join('');
    }
    
  
    function buildPaycycleSelect(){
      const sel = el('#paycycle-select');
      sel.innerHTML = `<option value="">(choose)</option>` + PAYCYCLES.map(p => `<option value="${escapeHtml(p.paycycle)}">${escapeHtml(p.paycycle)}</option>`).join('');
    }
  
    function rowTemplate(idx){
      const tr = document.createElement('tr');
      tr.dataset.index = idx;
      tr.innerHTML = `
        <td><span class="badge">${idx+1}</span></td>
        <td><input class="emp-id" list="dl-empids" placeholder="ID"></td>
        <td><input class="trn" readonly></td>
        <td><input class="name" readonly></td>
        <td><input class="type" list="dl-allow" placeholder="Type/code"></td>
        <td><input class="hours" type="number" min="0" step="0.01" placeholder="0"></td>
        <td><input class="occ" type="number" min="0" step="1" placeholder="0"></td>
        <td><input class="rate" readonly></td>
        <td><input class="amount" readonly></td>
        <td><input class="amount-nc" type="number" min="0" step="0.01" placeholder="0.00"></td>
        <td><input class="notes" placeholder="Notes"></td>
        <td>
          <div class="chips"></div>
          <button class="secondary btn-ot">Dates</button>
        </td>
        <td><button class="secondary btn-del">Clear</button></td>
      `;
      wireRow(tr);
      return tr;
    }
  
    function ensureRows(n){
      const tbody = el('#entry-body');
      while (tbody.children.length < n){
        const idx = tbody.children.length;
        tbody.appendChild(rowTemplate(idx));
      }
    }

  function uniqueSorted(xs){ return [...new Set(xs.filter(Boolean))].sort(); }
  function currentEmpFilter(e){
  const u = (document.querySelector('#filter-unit')?.value || '');
  const p = (document.querySelector('#filter-paygroup')?.value || '');
  return (!u || e.unit === u) && (!p || e.paygroup === p);
}

  
    function addRows(count){
      const tbody = el('#entry-body');
      const prev = tbody.children.length;
      const total = Math.min(MAX_ROWS, prev + count);
      ensureRows(total);
      toast(`Added ${total - prev} rows`);
      markDirty();
    }
    
  
    function wireRow(tr){
      const emp = tr.querySelector('.emp-id');
      const type = tr.querySelector('.type');
      const hours = tr.querySelector('.hours');
      const occ = tr.querySelector('.occ');
      const amountNC = tr.querySelector('.amount-nc');
      const notes = tr.querySelector('.notes');
      const btnDates = tr.querySelector('.btn-ot');
      const btnDel = tr.querySelector('.btn-del');
  
      emp.addEventListener('change', () => onEmpChange(tr));
      type.addEventListener('change', () => onTypeChange(tr));
      hours.addEventListener('input', () => calcRow(tr));
      occ.addEventListener('input', () => calcRow(tr));
      amountNC.addEventListener('input', markDirty);
      notes.addEventListener('input', markDirty);
  
      btnDates.addEventListener('click', () => openOtModal(tr));
      
      btnDel.addEventListener('click', () => clearRow(tr));
      markDirty();
    }
  
    function isBlankRow(tr){
      return ['.emp-id','.type','.hours','.occ','.amount-nc','.notes'].every(sel => {
        const v = tr.querySelector(sel).value.trim();
        return v === '';
      });
    }
  
    function clearRow(tr){
      tr.querySelectorAll('input').forEach(i => { if(!i.readOnly) i.value=''; });
      tr.querySelector('.rate').value = '';
      tr.querySelector('.amount').value = '';
      tr.querySelector('.trn').value = '';
      tr.querySelector('.name').value = '';
      tr.querySelector('.chips').innerHTML = '';
      tr.dataset.baseRate = '';
      tr.dataset.otDates = '[]';
      markDirty();
    }
  
    async function onEmpChange(tr){
      const empId = tr.querySelector('.emp-id').value.trim();
      if(!empId){ clearRow(tr); return; }
      try{
        const res = await fetch(`/api/employee/${encodeURIComponent(empId)}`);
        const js = await res.json();
        tr.querySelector('.trn').value = js.trn || '';
        tr.querySelector('.name').value = js.name || '';
        tr.dataset.baseRate = (js.base_rate ?? '');
        tr.dataset.classification = js.classification || '';
        if (window.Sessions && typeof window.Sessions.setClassificationOnRow === 'function'){
          window.Sessions.setClassificationOnRow(tr, js.classification || '');
        }
        markDirty();
        calcRow(tr);
      }catch(e){ console.warn(e); 
        
        tr.querySelector('.trn').value  = '';
        tr.querySelector('.name').value = '';
        tr.dataset.baseRate             = '';
        tr.dataset.classification       = 'UNKNOWN';
      }
    }
    
  
    function onTypeChange(tr){
      const raw = tr.querySelector('.type').value.trim();
      const code = normalizeCode(raw);
      tr.querySelector('.type').value = code;
      markDirty();

      // NEW: let sessions.js take over if this is a session code
if (window.Sessions && window.Sessions.handleTypeChange(tr, code)) {
    return; // sessions module will show modal and then calc
  }
 
  // FT003 On-Call (Nurses): use modal for picking days (occurrences)
  if (code === 'FT003') {
    openOtModal(tr, /*showActing=*/false);
    return;
  }

      // Acting OT modal (FT148/FT149), or any description containing 'Overtime'
      const al = ALLOW_MAP[code] || {};
      const desc = (al.description || '').toLowerCase();
      const isActing = (code==='FT148' || code==='FT149');
      const isOvertime = isActing || desc.includes('overtime');
      if(isOvertime){
        openOtModal(tr, isActing);
      }else{
        markDirty();
        calcRow(tr);
        markDirty();
      }
    }
  
    function normalizeCode(s){
      s = (s || '').trim().toUpperCase();
      if(s.startsWith('FT148')) return 'FT148';
      if(s.startsWith('FT149')) return 'FT149';
      const m = s.match(/[A-Z0-9]+/);
      return m ? m[0] : s;
    }
  
    async function calcRow(tr){
      const empId = tr.querySelector('.emp-id').value.trim();
      const atype = normalizeCode(tr.querySelector('.type').value.trim());
      const hours = parseFloat(tr.querySelector('.hours').value || '0') || 0;
      const occ   = parseInt(tr.querySelector('.occ').value || '0') || 0;
      markDirty();
    
      // acting salary can be set by modal or field
      let acting = parseFloat(tr.dataset.actingSalary || '0');
      if (!acting || !isFinite(acting)) {
        acting = parseFloat(tr.querySelector('.acting-salary')?.value || '0') || 0;
        markDirty();
      }
    
      // dates flow from sessions modal
      let otDates = [];
      try { otDates = JSON.parse(tr.dataset.otDates || '[]'); } catch(e){ otDates = []; }
    
      if(!empId || !atype){
        tr.querySelector('.rate').value   = '';
        tr.querySelector('.amount').value = '';
        return;
        
      }
    
      const payload = {
        emp_id: empId,
        allowance_type: atype,
        hours: hours,
        occurrences: occ,
        acting_salary: acting,
        ot_dates: otDates
      };
    
      try{
        const res = await fetch('/calculate', {
          method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify(payload)
        });
        const js = await res.json();
        tr.querySelector('.rate').value   = (js.rate   != null) ? fmt(js.rate)   : '';
        tr.querySelector('.amount').value = (js.amount != null) ? fmt(js.amount) : '';
        markDirty();
      }catch(e){ console.warn('calc error', e); }
    }
    
  
    // ---------- OT modal ----------
    function openOtModal(tr, showActing=false){
        const modal = el('#ot-modal');
        const elAct = el('#ot-acting-salary');
        const elHours = el('#ot-hours');
        const chips = el('#ot-date-chips');
        const cbTS = el('#ot-ask-taxi-short');
        const cbTL = el('#ot-ask-taxi-long');
        const cbM  = el('#ot-ask-meal');
        const cbTRS = el('#ot-ask-travel-short');
        const cbTRL = el('#ot-ask-travel-long');
        const cbSP1 = el('#ot-ask-sp1');
        const cbSP2 = el('#ot-ask-sp2');
        const cbNMD = el('#ot-ask-nmd');
      
        // calendar bits
        const cal = el('#ot-cal');
        const calLabel = el('#cal-label');
        const calPrev = el('#cal-prev');
        const calNext = el('#cal-next');
      
        // init state from row
        elAct.parentElement.style.display = showActing ? 'block' : 'none';
        elAct.value = tr.dataset.actingSalary || '';
        elHours.value = tr.querySelector('.hours').value || '';
        cbTS.checked = false; cbTL.checked = false; cbM.checked = false;
        cbTRS.checked = false; cbTRL.checked = false; cbSP1.checked = false; cbSP2.checked = false; cbNMD.checked = false;

      
        // selected dates from row
        const selected = new Set(JSON.parse(tr.dataset.otDates || '[]'));
        rebuildChipsFromSet(chips, selected);
      
        // chip removals should update set too
        chips.addEventListener('click', function onChip(e){
          const btn = e.target.closest('button');
          if (!btn) return;
          const wrap = e.target.closest('.chip');
          if (wrap && wrap.dataset.val){
            selected.delete(wrap.dataset.val);
          }
        }, { once:false });
      
        // initial calendar month: first selected date, else today
        let base = selected.size ? new Date([...selected][0]) : new Date();
        let cy = base.getFullYear(), cm = base.getMonth();
      
        const onToggle = (dateStr, isSelected) => {
          if (!isSelected) {
            const chipEl = [...chips.querySelectorAll('.chip')].find(c => c.dataset.val === dateStr);
            chipEl?.remove();
          } else {
            addChipUnique(chips, dateStr);
          }
        };
      
        function refreshCal(){ renderCalendar(cal, calLabel, cy, cm, selected, onToggle); }
        calPrev.onclick = () => { cm--; if (cm<0){ cm=11; cy--; } refreshCal(); };
        calNext.onclick = () => { cm++; if (cm>11){ cm=0; cy++; } refreshCal(); };
        markDirty();
        refreshCal();
      
        el('#ot-cancel').onclick = () => { modal.classList.add('hidden'); };
      
        el('#ot-apply').onclick = () => {
          // Persist acting salary & hours
          tr.dataset.actingSalary = (showActing ? (elAct.value || '') : '');
          tr.querySelector('.hours').value = elHours.value || '';
      
          // Persist selected dates
          const arr = Array.from(selected).sort();
          tr.dataset.otDates = JSON.stringify(arr);

          // If this is FT003, treat number of selected days as occurrences
  const codeNow = (tr.querySelector('.type').value || '').trim().toUpperCase();
  if (codeNow === 'FT003') {
    tr.querySelector('.occ').value = String(arr.length || '');
    tr.querySelector('.hours').value = ''; // hours not used for FT003 calc
  }
      
          // Extras (Taxi/Meal) as separate rows; occurrences = #dates
          const occur = arr.length;
          const empId = tr.querySelector('.emp-id').value.trim();
          const name  = tr.querySelector('.name').value.trim();
          const trn   = tr.querySelector('.trn').value.trim();
      
          const extras = [];
          if(cbTS.checked) extras.push(findAllowanceByDesc(/taxi.*short/i) || { type: 'EN003 Taxi Allowance (Short)' });
          if(cbTL.checked) extras.push(findAllowanceByDesc(/taxi.*long/i)  || { type: 'EN003 Taxi Allowance (Long)' });
          if(cbM.checked)  extras.push(findAllowanceByDesc(/meal/i)        || { type: 'EN007 Meal Allowance'  });
     /* NEW options */
          if (cbTRS.checked) extras.push(findAllowanceByDesc(/travel.*short/i) || { type: 'EN005 Travelling Allowance (short)' });
          if (cbTRL.checked) extras.push(findAllowanceByDesc(/travel.*long/i)  || { type: 'EN005 Travelling Allowance (Long)' });
          if (cbSP1.checked) extras.push(findAllowanceByDesc(/shift.*premium.*1/i) || { type: 'ET036 SHIFT PREMIUM - 1' });
          if (cbSP2.checked) extras.push(findAllowanceByDesc(/shift.*premium.*2/i) || { type: 'ET038 SHIFT PREMIUM - 2' });
          if (cbNMD.checked) extras.push(findAllowanceByDesc(/night.*meal/i)   || { type: 'EN009 NIGHT MEAL (OT)' }); 
          
          
          extras.forEach(a => {
            const r = acquireBlankRow();
          
            // carry over identity
            r.querySelector('.emp-id').value = empId;
            r.querySelector('.name').value   = name;
            r.querySelector('.trn').value    = trn;
          
            // type & dates
            r.querySelector('.type').value = a.type || '';
            r.dataset.otDates = JSON.stringify(arr);
          
            // mode-aware population
            const arec = ALLOW_MAP[(a.type || '').toUpperCase()] || a;
            const mode = (arec.mode || '').toLowerCase();
            if (mode === 'per_day') {
              r.querySelector('.occ').value = occur;   // number of selected dates
              r.querySelector('.hours').value = '';
            } else if (mode === 'per_hour') {
              r.querySelector('.hours').value = (elHours.value || ''); // reuse OT hours
              r.querySelector('.occ').value = '';
            } else {
              // default fallback: treat as per_day
              r.querySelector('.occ').value = occur;
              r.querySelector('.hours').value = '';
              markDirty();
            }
          
            // clear manual amount (server will calculate if configured)
            r.querySelector('.amount-nc').value = '';
            markDirty();
          
            calcRow(r);
      });
          
          calcRow(tr);
          modal.classList.add('hidden');
        };
      
        modal.classList.remove('hidden');
      }
      

    function chip(val){
      const div = document.createElement('div');
      div.className = 'chip';
      div.dataset.val = val;
      div.innerHTML = `<span>${escapeHtml(val)}</span><button title="remove">✕</button>`;
      div.querySelector('button').onclick = () => div.remove();
      return div;
    }
    function addChipUnique(container, val){
      const exist = [...container.querySelectorAll('.chip')].some(c => c.dataset.val === val);
      if(!exist) container.appendChild(chip(val));
    }
  
    function findAllowanceByDesc(regex){
      return ALLOWANCES.find(a => (a.description||'').match(regex));
    }
  
    function acquireBlankRow(){
      const tbody = el('#entry-body');
      const blank = [...tbody.children].find(isBlankRow);
      if (blank) return blank;
      if (tbody.children.length >= MAX_ROWS) { toast('Max rows reached'); return tbody.lastElementChild; }
      const tr = rowTemplate(tbody.children.length);
      tbody.appendChild(tr);
      return tr;
    }
  
    // ---------- Autosave & timer ----------
    async function onLoad(){
      const id = getWsId();
      if(!id){ toast('Enter a workspace ID'); return; }
      await loadWorkspace(id);
    }
  
    async function onSave(){
      await saveWorkspace();
    }
  
    function markDirty(){
      el('#autosave-status').textContent = 'editing…';
    }
  
    async function loadWorkspace(id){
      try{
        const res = await fetch(`/api/workspaces/${encodeURIComponent(id)}`);
        const js = await res.json();
        WORK = js || { rows:[], meta:{} };
        WORK_ID = id;
        hydrateTable(js);
        syncLinks();
        el('#autosave-status').textContent = 'loaded';
      }catch(e){ console.warn(e); toast('Load failed'); }
    }
  
    function hydrateTable(doc){
      const tbody = el('#entry-body');
      // ensure enough rows
      const need = Math.min(MAX_ROWS, Math.max(50, (doc.rows||[]).length + 10));
      ensureRows(need);
  
      // clear all
      [...tbody.children].forEach(clearRow);
  
      // fill rows
      (doc.rows||[]).forEach((r, i) => {
        const tr = tbody.children[i];
        tr.querySelector('.emp-id').value = r.emp_id || '';
        tr.querySelector('.trn').value = r.trn || '';
        tr.querySelector('.name').value = r.name || '';
        tr.querySelector('.type').value = r.allowance_type || '';
        tr.querySelector('.hours').value = r.hours || '';
        tr.querySelector('.occ').value = r.occurrences || '';
        tr.querySelector('.rate').value = (r.rate!==undefined && r.rate!==null && r.rate!=='') ? fmt(r.rate) : '';
        tr.querySelector('.amount').value = (r.amount!==undefined && r.amount!==null && r.amount!=='') ? fmt(r.amount) : '';
        tr.querySelector('.amount-nc').value = r.non_calc_amount || '';
        tr.querySelector('.notes').value = r.notes || '';
        tr.dataset.baseRate = r.base_rate || '';
        tr.dataset.actingSalary = r.acting_salary || '';
        tr.dataset.otDates = JSON.stringify(r.ot_dates || []);
        const chips = tr.querySelector('.chips'); chips.innerHTML='';
        (r.ot_dates || []).forEach(d => chips.appendChild(chip(d)));
      });
  
      // paycycle meta
      const sel = el('#paycycle-select');
      sel.value = doc.meta?.paycycle || '';
    }
  
    async function saveWorkspace(){
      const tbody = el('#entry-body');
      const rows = [];
    
      // Iterate rows robustly
      Array.from(tbody.querySelectorAll('tr')).forEach(tr => {
        const empId = tr.querySelector('.emp-id')?.value.trim() || '';
        const typ   = tr.querySelector('.type')?.value.trim() || '';
        const hours = tr.querySelector('.hours')?.value.trim() || '';
        const occ   = tr.querySelector('.occ')?.value.trim() || '';
        const amtNC = tr.querySelector('.amount-nc')?.value.trim() || '';
        const amount= tr.querySelector('.amount')?.value.trim() || '';
        const rate  = tr.querySelector('.rate')?.value.trim() || '';
        const notes = tr.querySelector('.notes')?.value.trim() || '';
    
        // skip blank rows
        if(!empId && !typ && !hours && !occ && !amtNC && !amount && !notes){
          return; // returns from forEach callback only
        }
    
        let otDates = [];
        try { otDates = JSON.parse(tr.dataset.otDates || '[]'); } catch {}
    
        rows.push({
          emp_id: empId,
          trn:   tr.querySelector('.trn')?.value.trim() || '',
          name:  tr.querySelector('.name')?.value.trim() || '',
          base_rate: tr.dataset.baseRate || '',
          allowance_type: normalizeCode(typ),
          hours: hours || '',
          occurrences: occ || '',
          rate: rate || '',
          amount: amount || '',
          non_calc_amount: amtNC || '',
          acting_salary: tr.dataset.actingSalary || '',
          notes: notes || '',
          ot_dates: otDates
        });
      });
    
      // meta
      const meta = WORK.meta || {};
      if (WORK_TIMER_STARTED_AT){
        const delta = Date.now() - WORK_TIMER_STARTED_AT;
        meta.work_total_ms = Number(meta.work_total_ms || 0) + delta;
        WORK_TIMER_STARTED_AT = Date.now();
      }
      meta.paycycle = el('#paycycle-select')?.value || meta.paycycle || '';
      meta.work_last_saved_at = new Date().toISOString();
    
      const wsId = getWsId();
      if (!wsId){
        toast('Enter a workspace ID');
        console.warn('saveWorkspace: missing workspace ID');
        return;
      }
    
      const payload = { rows, meta };
      const bodyStr = JSON.stringify(payload);
      console.log('saveWorkspace →', { wsId, rows: rows.length, bytes: bodyStr.length });
    
      let res, ct;
      try{
        res = await fetch(`/api/workspaces/${encodeURIComponent(wsId)}/save`, {
          method:'POST',
          headers:{ 'Content-Type':'application/json' },
          credentials: 'same-origin',
          body: bodyStr
        });
    
        ct = (res.headers.get('content-type') || '').toLowerCase();
    
        // fire-and-forget preference update
        try{
          await fetch('/api/user/prefs', {
            method:'POST',
            headers:{'Content-Type':'application/json'},
            body: JSON.stringify({ last_ws: wsId })
          });
        }catch(_){} // non-fatal
      }catch(e){
        console.error('saveWorkspace: fetch error', e);
        toast('Save failed (network error)');
        return;
      }
    
      if (!res.ok){
        const text = await res.text().catch(()=>'(no body)');
        console.error('saveWorkspace: HTTP error', res.status, text);
        if (res.status === 401 || res.status === 403 || res.status === 302 || text.includes('<html')){
          toast('Session expired—please sign in again.');
          window.location.href = '/login';
          return;
        }
        toast(`Save failed (${res.status})`);
        return;
      }
    
      if (!ct.includes('application/json')){
        const text = await res.text().catch(()=>'(no body)');
        console.error('saveWorkspace: non-JSON response', ct, text);
        toast('Save returned unexpected response.');
        return;
      }
    
      try{
        const js = await res.json();
        el('#autosave-status').textContent =
          `saved at ${new Date().toLocaleString('en-JM',{ timeZone:'America/Jamaica' })}`;
        toast(`Saved ${js.saved} rows`);
      }catch(e){
        console.error('saveWorkspace: JSON parse error', e);
        toast('Save failed (parse error)');
      }
    }
    
    
  
    // ---------- Data fetchers ----------
    async function fetchEmployees(){
      const res = await fetch('/api/employees');
      EMPLOYEES = await res.json();
    
      // Fill Unit & Paygroup filter selects
      const units = uniqueSorted(EMPLOYEES.map(e => e.unit || ''));
      const pgs   = uniqueSorted(EMPLOYEES.map(e => e.paygroup || ''));
      const su = document.querySelector('#filter-unit');
      const sp = document.querySelector('#filter-paygroup');
      if (su) su.innerHTML = `<option value="">(All Units)</option>` + units.map(u => `<option value="${escapeHtml(u)}">${escapeHtml(u)}</option>`).join('');
      if (sp) sp.innerHTML = `<option value="">(All Paygroups)</option>` + pgs.map(pg => `<option value="${escapeHtml(pg)}">${escapeHtml(pg)}</option>`).join('');
    
      // Rebuild employee datalist when filters change
      su?.addEventListener('change', buildDatalists);
      sp?.addEventListener('change', buildDatalists);
    }
    
    async function fetchAllowances(){
      const res = await fetch('/api/allowance_types');
      ALLOWANCES = await res.json();
      ALLOW_MAP = Object.fromEntries(ALLOWANCES.map(a => [a.type.toUpperCase(), a]));
    }
    async function fetchPaycycles(){
      const res = await fetch('/api/paycycles');
      PAYCYCLES = await res.json();
    }
    async function fetchConfig(){
      const res = await fetch('/api/config');
      CONFIG = await res.json();
    }
  
    // ---------- utils ----------
    function toast(msg){
      const t = document.createElement('div');
      t.className='toast'; t.textContent = msg;
      document.body.appendChild(t);
      setTimeout(()=>t.remove(), 2200);
    }

    function ymd(d){ // format YYYY-MM-DD (local)
        const y = d.getFullYear();
        const m = String(d.getMonth()+1).padStart(2,'0');
        const day = String(d.getDate()).padStart(2,'0');
        return `${y}-${m}-${day}`;
      }
      
      function renderCalendar(container, labelEl, year, monthIdx, selectedSet, onToggle){
        container.innerHTML = '';
        const monthNames = ['January','February','March','April','May','June','July','August','September','October','November','December'];
        labelEl.textContent = `${monthNames[monthIdx]} ${year}`;
      
        // DOW header (Sun..Sat)
        ['Sun','Mon','Tue','Wed','Thu','Fri','Sat'].forEach(d => {
          const h = document.createElement('div'); h.textContent = d; h.className='dow'; container.appendChild(h);
        });
      
        const first = new Date(year, monthIdx, 1);
        const startPad = first.getDay(); // 0..6
        const daysInMonth = new Date(year, monthIdx+1, 0).getDate();
      
        // leading pads
        for(let i=0;i<startPad;i++){
          const div = document.createElement('div'); div.className='pad'; container.appendChild(div);
        }
      
        // days
        for(let day=1; day<=daysInMonth; day++){
          const n = document.createElement('button');
          n.type='button'; n.className='day';
          n.textContent = day;
          const dateStr = ymd(new Date(year, monthIdx, day));
          n.dataset.date = dateStr;
          if (selectedSet.has(dateStr)) n.classList.add('selected');
          n.onclick = () => {
            if (selectedSet.has(dateStr)) { selectedSet.delete(dateStr); n.classList.remove('selected'); }
            else { selectedSet.add(dateStr); n.classList.add('selected'); }
            onToggle(dateStr, selectedSet.has(dateStr));
          };
          container.appendChild(n);
        }
      }
      
      function rebuildChipsFromSet(chipsEl, set){
        chipsEl.innerHTML='';
        Array.from(set).sort().forEach(d => chipsEl.appendChild(chip(d)));
      }
      

    // ---- expose to other modules ----
window.App.normalizeCode = normalizeCode;

window.App.setRowOtDates = function(tr, dates){
  try { tr.dataset.otDates = JSON.stringify(dates || []); }
  catch { tr.dataset.otDates = '[]'; }

  // keep chips in sync
  const chips = tr.querySelector('.chips');
  if (chips) {
    chips.innerHTML = '';
    (dates || []).slice().sort().forEach(d => chips.appendChild(chip(d)));
  }
};

window.App.setRowActingSalary = function(tr, amount){
  const v = Number(amount || 0);
  tr.dataset.actingSalary = (isFinite(v) && v > 0) ? String(v) : '0';
  const f = tr.querySelector('.acting-salary');
  if (f) f.value = tr.dataset.actingSalary;
};
window.App.calcRow = calcRow;

// expose internals for sessions.js
window.App = window.App || {};

window.App.calcRow = calcRow;




    function escapeHtml(s){
      return (s || '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
    }
    function log(...a){ console.log('[app]', ...a); }

    window.App.setRowOtDates = function(tr, dates){
      tr.dataset.otDates = JSON.stringify(dates || []);
      const chipsEl = tr.querySelector('.chips');
      chipsEl.innerHTML = '';
      (dates || []).forEach(d => chipsEl.appendChild(chip(d)));
      markDirty();
    };

  })();
// ===== AUTOSAVE =====
(() => {
  const TAB_ID = (crypto && crypto.randomUUID) ? crypto.randomUUID() : String(Math.random());
  let autosaveMs = 60_000;        // fallback 1 min
  let timer = null;
  let saving = false;
  let unsavedChanges = false;

  // TODO: replace if your app already has a getter:
  function getWorkspaceId() {
    // Try a global set by the server template or a hidden input:
    return (window.DEFAULT_WS || window.currentWorkspaceId || (document.querySelector('#ws-id')?.value) || '').trim();
  }

  // Lease so only ONE tab autosaves a given workspace
  const leaseKey = (ws) => `autosave:lease:${ws}`;
  function hasLease(ws) {
    try {
      const raw = localStorage.getItem(leaseKey(ws));
      if (!raw) return false;
      const { tab, exp } = JSON.parse(raw);
      const now = Date.now();
      return tab === TAB_ID && exp && now < exp;
    } catch { return false; }
  }
  function tryAcquireLease(ws) {
    const now = Date.now();
    const exp = now + Math.max(autosaveMs, 15_000); // lease lasts at least 15s
    try {
      const raw = localStorage.getItem(leaseKey(ws));
      if (raw) {
        const obj = JSON.parse(raw);
        if (obj.exp && now < obj.exp && obj.tab !== TAB_ID) return false; // another tab owns it
      }
      localStorage.setItem(leaseKey(ws), JSON.stringify({ tab: TAB_ID, exp }));
      return true;
    } catch { return true; }
  }
  function renewLease(ws) {
    try {
      const now = Date.now();
      const exp = now + Math.max(autosaveMs, 15_000);
      localStorage.setItem(leaseKey(ws), JSON.stringify({ tab: TAB_ID, exp }));
    } catch {}
  }

  // Public hook: call this whenever a user edits anything
  window.markDirty = function markDirty() {
    unsavedChanges = true;
  };

  async function fetchConfig() {
    try {
      const r = await fetch('/api/config', { credentials: 'same-origin' });
      if (!r.ok) return;
      const js = await r.json();
      const mins = Number(js.autosave_minutes || 1);
      autosaveMs = Math.max(15_000, mins * 60_000);
    } catch {}
  }

  async function runAutosave() {
    const ws = getWorkspaceId();
    if (!ws) return;
    // Only the tab holding the lease should autosave
    if (!hasLease(ws) && !tryAcquireLease(ws)) return;

    // no changes → just renew lease and exit
    if (!unsavedChanges || saving) { renewLease(ws); return; }

    saving = true;
    try {
      // REPLACE with your own serializer if needed:
      // you likely already have `saveWorkspace({silent:true})` implemented.
      const payload = window.serializeWorkspace ? window.serializeWorkspace() : window.buildWorkspacePayload?.();
      const body = JSON.stringify({
        rows: payload?.rows || window.rows || [],
        meta: payload?.meta || window.meta || {}
      });

      const r = await fetch(`/api/workspaces/${encodeURIComponent(ws)}/save`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body
      });

      if (r.status === 401 || r.redirected) {
        console.warn('[autosave] lost session (401/redirect).');
        return;
      }

      if (!r.ok) {
        const txt = await r.text().catch(()=>'');
        console.warn('[autosave] save failed:', r.status, txt);
        return;
      }

      // success
      unsavedChanges = false;
      renewLease(ws);
      // Optional: little UI ping
      window.dispatchEvent(new CustomEvent('autosave:ok'));
    } catch (e) {
      console.warn('[autosave] error', e);
    } finally {
      saving = false;
    }
  }

  function schedule() {
    if (timer) clearInterval(timer);
    timer = setInterval(runAutosave, autosaveMs);
  }

  async function bootAutosave() {
    await fetchConfig();
    schedule();
    // Keep the lease warm more frequently than the save cadence
    setInterval(() => {
      const ws = getWorkspaceId();
      if (ws && hasLease(ws)) renewLease(ws);
    }, Math.max(10_000, Math.floor(autosaveMs/3)));
  }

  // Final save attempt on unload (best effort)
  window.addEventListener('beforeunload', () => {
    try {
      const ws = getWorkspaceId();
      if (!ws || !unsavedChanges) return;
      const payload = window.serializeWorkspace ? window.serializeWorkspace() : window.buildWorkspacePayload?.();
      const body = JSON.stringify({
        rows: payload?.rows || window.rows || [],
        meta: Object.assign({}, payload?.meta || window.meta || {}, { last_unload: Date.now() })
      });
      const blob = new Blob([body], { type: 'application/json' });
      navigator.sendBeacon(`/api/workspaces/${encodeURIComponent(ws)}/save`, blob);
    } catch {}
  });

  // Mark inputs as dirty by default
  document.addEventListener('input', markDirty, { capture: true });
  document.addEventListener('change', markDirty, { capture: true });

  // Expose a manual trigger for debugging
  window.autosaveNow = runAutosave;

  // start
  bootAutosave();
// --- PATCH START ---

// Serialize workspace for autosave
window.serializeWorkspace = function serializeWorkspace() {
  const tbody = document.querySelector('#entry-body');
  const rows = [];

  Array.from(tbody.querySelectorAll('tr')).forEach(tr => {
    const empId = tr.querySelector('.emp-id')?.value.trim() || '';
    const typ   = tr.querySelector('.type')?.value.trim() || '';
    const hours = tr.querySelector('.hours')?.value.trim() || '';
    const occ   = tr.querySelector('.occ')?.value.trim() || '';
    const amtNC = tr.querySelector('.amount-nc')?.value.trim() || '';
    const amount= tr.querySelector('.amount')?.value.trim() || '';
    const rate  = tr.querySelector('.rate')?.value.trim() || '';
    const notes = tr.querySelector('.notes')?.value.trim() || '';

    if (!empId && !typ && !hours && !occ && !amtNC && !amount && !notes) return;

    let otDates = [];
    try { otDates = JSON.parse(tr.dataset.otDates || '[]'); } catch {}

    rows.push({
      emp_id: empId,
      trn:   tr.querySelector('.trn')?.value.trim() || '',
      name:  tr.querySelector('.name')?.value.trim() || '',
      base_rate: tr.dataset.baseRate || '',
      allowance_type: normalizeCode(typ),
      hours: hours || '',
      occurrences: occ || '',
      rate: rate || '',
      amount: amount || '',
      non_calc_amount: amtNC || '',
      acting_salary: tr.dataset.actingSalary || '',
      notes: notes || '',
      ot_dates: otDates
    });
  });

  const meta = WORK.meta || {};
  if (WORK_TIMER_STARTED_AT){
    const delta = Date.now() - WORK_TIMER_STARTED_AT;
    meta.work_total_ms = Number(meta.work_total_ms || 0) + delta;
    WORK_TIMER_STARTED_AT = Date.now();
  }

  meta.paycycle = document.querySelector('#paycycle-select')?.value || meta.paycycle || '';
  meta.work_last_saved_at = new Date().toISOString();

  return { rows, meta };
};

// Autosave status UI update
window.addEventListener('autosave:ok', () => {
  const elStatus = document.querySelector('#autosave-status');
  if (elStatus) {
    elStatus.textContent = `autosaved at ${new Date().toLocaleTimeString('en-JM')}`;
  }
  toast('Autosaved');
});

// Autosave failure handler
window.addEventListener('autosave:fail', e => {
  toast('Autosave failed');
  console.warn('Autosave failed:', e.detail || '(no details)');
});

// --- PATCH END ---
})();
  