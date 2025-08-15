(() => {
    const table = document.getElementById('emp-table');
    const addBtn = document.getElementById('emp-add-btn');
  
    table?.addEventListener('input', async (e) => {
      const input = e.target;
      if (!input.classList.contains('emp-edit')) return;
      const tr = input.closest('tr');
      const empId = tr.dataset.id;
      const field = input.dataset.field;
      const value = input.value.trim();
      try{
        const res = await fetch('/admin/employees/update', {
          method:'POST',
          headers:{'Content-Type':'application/json'},
          body: JSON.stringify({ employee_id: empId, field, value })
        });
        const js = await res.json();
        if(!js.ok) throw new Error(js.error||'Update failed');
        flash(tr);
      }catch(err){
        alert(err.message);
      }
    });
  
    addBtn?.addEventListener('click', async () => {
      const id = document.getElementById('emp-new-id').value.trim();
      const trn = document.getElementById('emp-new-trn').value.trim();
      const name= document.getElementById('emp-new-name').value.trim();
      if(!id || !name){ alert('Employee ID and Name are required'); return; }
      try{
        const res = await fetch('/admin/employees/add', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body: JSON.stringify({ employee_id:id, trn, name })
        });
        const js = await res.json();
        if(!js.ok) throw new Error(js.error||'Add failed');
        location.reload();
      }catch(e){ alert(e.message); }
    });
  
    function flash(tr){ tr.style.outline='2px solid #22c55e'; setTimeout(()=>tr.style.outline='',800); }
  })();
  