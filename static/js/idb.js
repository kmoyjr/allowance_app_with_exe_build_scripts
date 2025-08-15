
window.IDB = (function(){
  const DB_NAME = 'allowance_app';
  const DB_VER  = 1;
  function openDB(){
    return new Promise((resolve, reject)=>{
      const req = indexedDB.open(DB_NAME, DB_VER);
      req.onupgradeneeded = ()=>{
        const db = req.result;
        if (!db.objectStoreNames.contains('workspaces')) db.createObjectStore('workspaces', { keyPath:'id' });
        if (!db.objectStoreNames.contains('outbox')) db.createObjectStore('outbox', { autoIncrement:true });
        if (!db.objectStoreNames.contains('meta')) db.createObjectStore('meta', { keyPath:'key' });
      };
      req.onsuccess = ()=> resolve(req.result);
      req.onerror = ()=> reject(req.error);
    });
  }
  async function put(store, value){
    const db = await openDB();
    return new Promise((resolve, reject)=>{
      const tx = db.transaction(store,'readwrite');
      tx.objectStore(store).put(value);
      tx.oncomplete = ()=> resolve(true);
      tx.onerror = ()=> reject(tx.error);
    });
  }
  async function get(store, key){
    const db = await openDB();
    return new Promise((resolve, reject)=>{
      const tx = db.transaction(store,'readonly');
      const req = tx.objectStore(store).get(key);
      req.onsuccess = ()=> resolve(req.result);
      req.onerror = ()=> reject(req.error);
    });
  }
  async function getAll(store){
    const db = await openDB();
    return new Promise((resolve, reject)=>{
      const tx = db.transaction(store,'readonly');
      const req = tx.objectStore(store).getAll();
      req.onsuccess = ()=> resolve(req.result);
      req.onerror = ()=> reject(req.error);
    });
  }
  async function deleteByKeys(store, keys){
    const db = await openDB();
    return new Promise((resolve, reject)=>{
      const tx = db.transaction(store,'readwrite');
      const os = tx.objectStore(store);
      keys.forEach(k => os.delete(k));
      tx.oncomplete = ()=> resolve(true);
      tx.onerror = ()=> reject(tx.error);
    });
  }
  return { openDB, put, get, getAll, deleteByKeys };
})();
