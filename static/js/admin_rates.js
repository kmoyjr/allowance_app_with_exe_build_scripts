(() => {
    const table = document.getElementById('rate-table');
    const addBtn = document.getElementById('rate-add-btn');
  
    table?.addEventListener('input', async (e) => {
      const input = e.target;
      if (!input.classList.contains('rate-edit')) return;
      const tr = input.closest('tr');
      const empId = tr.dataset.id;
      const field = input.dataset.field;
      const value = input.value.trim();
      try{
        const res = await fetch('/admin/rates/update', {
          method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({ employee_id: empId, field, value })
        });
        const js = await res.json();
        if(!js.ok) throw new Error(js.error||'Update failed');
        flash(tr);
      }catch(err){ alert(err.message); }
    });
  
    addBtn?.addEventListener('click', async () => {
      const id  = document.getElementById('rate-new-id').value.trim();
      const r10 = document.getElementById('rate-new-10').value.trim();
      const r11 = document.getElementById('rate-new-11').value.trim();
      if(!id){ alert('Employee ID is required'); return; }
      try{
        const res = await fetch('/admin/rates/add', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({ employee_id:id, rate10:r10, rate11:r11 })
        });
        const js = await res.json();
        if(!js.ok) throw new Error(js.error||'Add failed');
        location.reload();
      }catch(e){ alert(e.message); }
    });
  
    function flash(tr){ tr.style.outline='2px solid #22c55e'; setTimeout(()=>tr.style.outline='',800); }
  })();
  