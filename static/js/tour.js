// Lightweight guided tour (no deps).
// Inject on any page; it auto-detects where you are and offers a tour.
// Remember to include this script in your templates (see instructions below).

(function(){
    const LS_DONE      = 'allowance_tour_done';
    const LS_ASK_SHOWN = 'allowance_tour_ask';
    const BTN_ID       = 'tour-help-btn';
  
    // --- style injection ---
    const css = `
    .tour-overlay{position:fixed;inset:0;background:rgba(0,0,0,.55);z-index:9997;opacity:0;transition:.2s}
    .tour-overlay.show{opacity:1}
    .tour-pop{position:fixed;max-width:360px;background:#121931;color:#f7f8ff;border:1px solid #263158;border-radius:10px;padding:12px;z-index:9998;box-shadow:0 10px 30px rgba(0,0,0,.4)}
    .tour-pop h4{margin:.25rem 0 .35rem}
    .tour-pop p{margin:.35rem 0;color:#98a2b3}
    .tour-pop .actions{display:flex;gap:.5rem;justify-content:flex-end;margin-top:.5rem}
    .tour-highlight{position:relative;z-index:9999;outline:2px solid #5b8aff;outline-offset:2px;border-radius:8px}
    #${BTN_ID}{position:fixed;right:16px;bottom:16px;z-index:9996;background:#5b8aff;color:white;border:0;border-radius:999px;width:42px;height:42px;cursor:pointer}
    `;
    const style = document.createElement('style'); style.textContent = css; document.head.appendChild(style);
  
    // --- helpers ---
    const $ = s => document.querySelector(s);
    const exists = s => !!$(s);
    function ensureHelpButton(){
      if (document.getElementById(BTN_ID)) return;
      const b = document.createElement('button');
      b.id = BTN_ID; b.title = 'Help / Tour';
      b.textContent = '?';
      b.addEventListener('click', startTourForPage);
      document.body.appendChild(b);
    }
    function popAt(el, box){
      const rect = el.getBoundingClientRect();
      const pad = 8;
      let top = rect.bottom + pad;
      let left = rect.left;
      // keep on screen
      const vw = window.innerWidth, vh = window.innerHeight;
      const bw = Math.min(360, vw - 24);
      box.style.maxWidth = bw + 'px';
      const br = box.getBoundingClientRect();
      if (top + br.height > vh) top = Math.max(12, rect.top - br.height - pad);
      if (left + bw > vw) left = Math.max(12, vw - bw - 12);
      box.style.top = `${top + window.scrollY}px`;
      box.style.left = `${left + window.scrollX}px`;
    }
  
    function runTour(steps, key='tour'){
      let i = 0, overlay, pop, current;
  
      function cleanup(){
        overlay?.remove(); pop?.remove();
        if (current){ current.classList.remove('tour-highlight'); current = null; }
      }
      function end(){
        cleanup();
        localStorage.setItem(LS_DONE, '1');
      }
      function next(){
        if (current){ current.classList.remove('tour-highlight'); current = null; }
        if (i >= steps.length){ end(); return; }
  
        // find the next available element (skip missing)
        let step = steps[i++];
        let el = step && $(step.selector);
        while(step && !el){
          step = steps[i++];
          el = step && $(step?.selector);
        }
        if (!step || !el){ end(); return; }
  
        current = el;
        current.classList.add('tour-highlight');
        overlay ||= document.body.appendChild(Object.assign(document.createElement('div'), { className: 'tour-overlay show' }));
        pop ||= document.body.appendChild(Object.assign(document.createElement('div'), { className: 'tour-pop' }));
  
        const total = steps.length;
        pop.innerHTML =
          `<h4>${step.title || 'Tip'}</h4>
           <p>${step.text || ''}</p>
           <div class="actions">
             ${i>1 ? '<button class="secondary" id="tour-prev">Back</button>' : ''}
             <button class="secondary" id="tour-skip">Skip</button>
             <button id="tour-next">${i >= total ? 'Done' : 'Next'}</button>
           </div>`;
  
        popAt(el, pop);
        pop.querySelector('#tour-next').onclick = next;
        const prevBtn = pop.querySelector('#tour-prev');
        if (prevBtn){
          prevBtn.onclick = () => { i = Math.max(0, i-2); next(); };
        }
        pop.querySelector('#tour-skip').onclick = end;
        window.addEventListener('resize', () => popAt(el, pop), { once:true });
        window.addEventListener('scroll', () => popAt(el, pop), { once:true, passive:true });
      }
      next();
      return { end };
    }
  
    function stepsForEntry(){
      return [
        { selector: '#ws-id',
          title: 'Workspace ID',
          text: 'Each person can work in their own workspace. You can reload this ID later to resume where you left off.' },
        { selector: '#paycycle-select',
          title: 'Paycycle',
          text: 'Pick the paycycle to stamp on Export (start/end/type).' },
        { selector: '#btn-add-rows',
          title: 'Add Rows (×10)',
          text: 'Add up to 10 rows at a time. The app also reuses blank rows automatically for extras (e.g., Taxi/Meal).' },
        { selector: '#entry-table',
          title: 'Entry Table',
          text: 'Enter Employee ID (TRN/Name auto-fill), pick Allowance Type, and enter Hours or Occurrences. Rate/Amount are auto-calculated.' },
        { selector: '#entry-table .btn-ot',
          title: 'Overtime & Dates',
          text: 'Click “Dates” to add overtime dates. For FT148/FT149 you’ll also enter Acting Salary; we calculate using /80 or /40.' },
        { selector: '#btn-save',
          title: 'Save',
          text: 'Saves your workspace. Autosave runs every few minutes (adjust in Admin → Settings).' },
        { selector: '#btn-summary',
          title: 'Summary & Export',
          text: 'Open the summary table or build the export.csv formatted for MYHR+.' }
      ];
    }
  
    function stepsForAdminHome(){
      return [
        { selector: '.nav-cards',
          title: 'Admin Sections',
          text: 'Manage Employees, Rates, Allowances, Paycycles; import files; tweak autosave; and view the audit log.' }
      ];
    }
    function stepsForAdminEmployees(){
      return [
        { selector: 'form.toolbar input[name="q"]',
          title: 'Search Employees',
          text: 'Search by Employee ID, TRN, or Name.' },
        { selector: '.inline-add #emp-new-id',
          title: 'Add Employee',
          text: 'Inline add a new employee row.' },
        { selector: '#emp-table',
          title: 'Inline Edit',
          text: 'TRN and Name are editable. Changes are audited automatically.' }
      ];
    }
    function stepsForAdminRates(){
      return [
        { selector: 'form.toolbar input[name="q"]',
          title: 'Search Rates',
          text: 'Find by Employee ID or numeric rate values.' },
        { selector: '.inline-add #rate-new-id',
          title: 'Add Rates Row',
          text: 'Add Rate 10 and/or Rate 11 for a new Employee ID.' },
        { selector: '#rate-table',
          title: 'Inline Edit',
          text: 'Edit Rate 10 / Rate 11 directly; all changes are audited.' }
      ];
    }
    function stepsForAdminAllowances(){
      return [
        { selector: 'form.toolbar input[name="q"]',
          title: 'Search Allowances',
          text: 'Search by code, description, or export code.' },
        { selector: '.inline-add #alw-new-type',
          title: 'Add Allowance',
          text: 'Set Mode (per_hour/per_day), Multiplier or DayRate, ExportCode, and PerHourFormula.' },
        { selector: '#alw-table',
          title: 'Inline Edit',
          text: 'You can edit Description, Mode, Multiplier, DayRate, ExportCode, and PerHourFormula.' }
      ];
    }
  
    function startTourForPage(){
      const path = location.pathname;
      if (path === '/' || path === '/index'){
        runTour(stepsForEntry(), 'tour-entry');
      } else if (path.startsWith('/admin/employees')){
        runTour(stepsForAdminEmployees(), 'tour-admin-emps');
      } else if (path.startsWith('/admin/rates')){
        runTour(stepsForAdminRates(), 'tour-admin-rates');
      } else if (path.startsWith('/admin/allowances')){
        runTour(stepsForAdminAllowances(), 'tour-admin-allowances');
      } else if (path.startsWith('/admin')){
        runTour(stepsForAdminHome(), 'tour-admin-home');
      } else {
        alert('No tour for this page yet.');
      }
    }
  
    // Offer gently (first time only)
    function maybeOffer(){
      if (localStorage.getItem(LS_DONE) || localStorage.getItem(LS_ASK_SHOWN)) return;
      localStorage.setItem(LS_ASK_SHOWN, '1');
      // small toast-like button: we already add the help FAB; just pulse it
      const btn = document.getElementById(BTN_ID);
      if (btn){
        btn.animate([{transform:'scale(1)'},{transform:'scale(1.08)'},{transform:'scale(1)'}], {duration:1200, iterations:3});
        btn.title = 'Click here for a quick tour';
      }
    }
  
    // init
    document.addEventListener('DOMContentLoaded', () => {
      ensureHelpButton();
      setTimeout(maybeOffer, 800);
    });
  })();
  