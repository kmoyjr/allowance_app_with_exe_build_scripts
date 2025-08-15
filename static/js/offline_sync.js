
(function(){
  const SYNC_ENDPOINT = '/api/batch_sync';
  const MAX_BATCH = 100;

  function injectButton(){
    if (document.getElementById('syncNowBtn')) return;
    const btn = document.createElement('button');
    btn.id = 'syncNowBtn';
    btn.textContent = 'Sync now';
    Object.assign(btn.style, {
      position:'fixed', right:'16px', bottom:'16px', zIndex: 9999,
      padding:'10px 16px', borderRadius:'12px', border:'none', cursor:'pointer',
      background:'#0b63c7', color:'#fff', boxShadow:'0 4px 12px rgba(0,0,0,0.15)'
    });
    btn.addEventListener('click', syncNow);
    document.body.appendChild(btn);
  }

  async function queueSave(workspaceId, payload){
    await IDB.put('workspaces', { id: workspaceId, data: payload, ts: Date.now() });
    await IDB.put('outbox', { type:'save', workspaceId, data: payload, ts: Date.now() });
    return { ok:true, queued:true };
  }

  async function syncNow(){
    const items = await IDB.getAll('outbox');
    if (!items.length) { alert('Nothing to sync'); return; }
    const byWs = new Map();
    items.forEach((item, idx) => {
      const arr = byWs.get(item.workspaceId) || [];
      arr.push({ idx, item });
      byWs.set(item.workspaceId, arr);
    });
    try {
      for (const [ws, arr] of byWs) {
        for (let i=0; i<arr.length; i+=MAX_BATCH){
          const slice = arr.slice(i, i+MAX_BATCH);
          const payload = {
            workspace: ws,
            items: slice.map(({item}) => ({ type:item.type, ts:item.ts, data:item.data }))
          };
          const res = await fetch(SYNC_ENDPOINT, {
            method:'POST', headers:{'Content-Type':'application/json'},
            body: JSON.stringify(payload)
          });
          if (!res.ok) throw new Error('Sync failed ' + res.status);
          const js = await res.json();
          if (!js.persisted) throw new Error('Server did not persist payload');

          const keys = slice.map(({idx}) => idx + 1);
          await IDB.deleteByKeys('outbox', keys);
        }
      }
      alert('Sync complete');
    } catch (e) {
      console.error('[offline] sync error', e);
      alert('Sync error: ' + e.message);
    }
  }

  const _fetch = window.fetch.bind(window);
  window.fetch = async function(resource, init={}){
    try {
      const url = (typeof resource === 'string') ? resource : (resource.url || '');
      if (init && init.method === 'POST' && /\/api\/workspaces\/.+\/save$/.test(url)){
        const m = url.match(/\/api\/workspaces\/(.+)\/save$/);
        const wid = m ? decodeURIComponent(m[1]) : 'default';
        const body = init && init.body ? JSON.parse(init.body) : {};
        return new Response(JSON.stringify(await queueSave(wid, body)), { status: 200, headers:{'Content-Type':'application/json'} });
      }
    } catch (e) { console.warn('[offline] patch error', e); }
    return _fetch(resource, init);
  };

  window.PWA = window.PWA || {};
  window.PWA.queueSave = queueSave;
  window.PWA.syncNow = syncNow;

  window.addEventListener('load', injectButton, { once:true });
})();
