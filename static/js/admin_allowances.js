(() => {
    const table = document.getElementById('alw-table');
    const addBtn = document.getElementById('alw-add-btn');
  
    table?.addEventListener('input', async (e) => {
      const input = e.target;
      if (!input.classList.contains('alw-edit')) return;
      const tr = input.closest('tr');
      const code = tr.dataset.code;
      const field = input.dataset.field;
      const value = input.value.trim();
      try{
        const res = await fetch('/admin/allowances/update', {
          method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({ allowance_type: code, field, value })
        });
        const js = await res.json();
        if(!js.ok) throw new Error(js.error||'Update failed');
        flash(tr);
      }catch(err){ alert(err.message); }
    });
  
    addBtn?.addEventListener('click', async () => {
      const type = document.getElementById('alw-new-type').value.trim();
      const description = document.getElementById('alw-new-desc').value.trim();
      const mode = document.getElementById('alw-new-mode').value.trim();
      const multiplier = document.getElementById('alw-new-mult').value.trim();
      const day_rate   = document.getElementById('alw-new-day').value.trim();
      const export_code= document.getElementById('alw-new-export').value.trim();
      const per_hour_formula = document.getElementById('alw-new-phf').value.trim();
      if(!type){ alert('Allowance Type is required'); return; }
      try{
        const res = await fetch('/admin/allowances/add', {
          method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({ type, description, mode, multiplier, day_rate, export_code, per_hour_formula })
        });
        const js = await res.json();
        if(!js.ok) throw new Error(js.error||'Add failed');
        location.reload();
      }catch(err){ alert(err.message); }
    });
  
    function flash(tr){ tr.style.outline='2px solid #22c55e'; setTimeout(()=>tr.style.outline='',800); }
  })();
  