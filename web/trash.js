'use strict';
let trashDraft=null,trashBusy=false;
const trashDialog=html=>{
 $('details').innerHTML=html+'<p id="dialogError" role="alert"></p>';
 if(!$('details').open)$('details').showModal();
};
const trashDate=s=>s?new Date(s).toLocaleString('de-DE'):'Nicht erfasst';
async function trashHistory(){
 trashDraft=null;
 trashDialog('<div class="section-head"><h2>Papierkorb und Importe</h2><button data-do="close">Schließen</button></div><p>Wird geladen …</p>');
 const data=await request('/api/trash');if(!$('details').open)return;
 const sourceStatus=s=>s.error?'Importfehler':s.action_id?(s.hidden===s.added?'Zurückgenommen':'Teilweise wiederhergestellt'):s.hidden?'Teilweise entfernt':'Aktiv';
 trashDialog(`<div class="section-head"><h2>Papierkorb und Importe</h2><button data-do="close">Schließen</button></div>
 <h3>Papierkorb · ${data.trash.length}</h3><p>Entfernte Buchungen zählen nicht zum aktiven Bestand. Verlauf und Entscheidungen bleiben erhalten.</p>
 ${data.trash.length?`${analysisTable(['Auswahl','Buchung','Konto / Import','Entfernt','Aktion'],data.trash.map(r=>[
 `<input type="checkbox" data-trash-row="${r.id}" aria-label="Buchung ${r.id} auswählen">`,`${esc(r.party||'Buchung')} #${r.id} · ${date(r.day)} · ${money(r.cents)}`,
 `${esc(r.account)} · ${esc(r.source||'–')}`,`${esc(trashDate(r.created))}<br>${r.source_id?'Import zurückgenommen':'Manuell entfernt'}`,
 `<button data-trash="restore-one" data-id="${r.id}">Wiederherstellen</button>`]))}<button data-trash="restore-selected" disabled>Ausgewählte wiederherstellen (0)</button>`:'<p>Der Papierkorb ist leer.</p>'}
 <h3>Importhistorie</h3>${analysisTable(['Datei / Konto','Importzeitpunkt','Neu / Überschneidungen','Aufgenommen','Status / Aktion'],data.imports.map(s=>[
 `${esc(s.name)}<br>${esc(s.account)}`,esc(trashDate(s.imported_at)),`${s.new} neu · ${s.overlap} Überschneidungen`,`${s.added} (davon ${s.added-s.new} Importfälle)`,
 `${sourceStatus(s)}${s.action_id?` <button data-trash="restore-import" data-source="${s.id}">Import wiederherstellen</button>`:s.added||s.overlap?` <button data-trash="undo-import" data-source="${s.id}">Import rückgängig machen</button>`:''}`]))}`);
 trashDraft={data};
}
function trashConfirm(action,rows,source=null,back=false){
 const versions=Object.fromEntries(rows.map(r=>[r.id,r.revision??r.batch_version]));
 trashDraft={action,ids:rows.map(r=>r.id),source,versions,back};
 const restore=action==='restore', count=rows.length;
 trashDialog(`<div class="section-head"><h2>${restore?'Wiederherstellen':'In den Papierkorb'}</h2><button data-do="close">Abbrechen</button></div>
 <p>${restore?'Bisherige Entscheidungen werden wieder wirksam.':source!=null?'Nur dieses Mal neu aufgenommene Buchungen werden entfernt. Überschneidungen mit früheren Importen bleiben unangetastet.':'Nur die unten aufgeführten Buchungen werden aus den aktiven Auswertungen entfernt. Das lässt sich rückgängig machen.'}</p>
 ${!count&&source!=null?'<p>Keine Buchungen betroffen; nur der Importstatus und seine Zeitraumabdeckung ändern sich.</p>':''}
 ${rows.some(r=>r.tax||r.tax_status==='confirmed')?'<p class="warning">Bestätigte Steuerkennzeichen bleiben erhalten, sind aber während der Entfernung nicht in aktiven Steueransichten sichtbar.</p>':''}
 ${count?`<div class="trash-preview">${analysisTable(['ID','Datum','Buchung','Betrag'],rows.map(r=>[`#${r.id}`,date(r.day),esc(r.party||'Buchung'),money(r.cents)]))}</div>`:''}
 <button class="accent" data-trash="apply">${count} ${count===1?'Buchung':'Buchungen'} ${restore?'wiederherstellen':'entfernen'}</button>${back?'<button data-trash="history">Zurück</button>':''}`);
}
document.addEventListener('change',e=>{
 if(!e.target.hasAttribute('data-trash-row'))return;
 const n=document.querySelectorAll('[data-trash-row]:checked').length,b=document.querySelector('[data-trash=restore-selected]');
 if(b){b.disabled=!n;b.textContent=`Ausgewählte wiederherstellen (${n})`;}
});
document.addEventListener('click',async e=>{
 const b=e.target.closest('[data-trash]');if(!b||b.disabled||trashBusy)return;
 const op=b.dataset.trash;
 try{
  if(op==='history')return await trashHistory();
  if(op==='single'||op==='selected'){
   const ids=op==='single'?[+b.dataset.id]:filteredRows.filter(t=>batchSelection.has(t.id)).map(t=>t.id);
   const rows=ids.map(i=>tx.get(i)).filter(Boolean);if(rows.length)trashConfirm('trash',rows);return;
  }
  if(op==='restore-one'||op==='restore-selected'){
   const ids=new Set(op==='restore-one'?[+b.dataset.id]:[...document.querySelectorAll('[data-trash-row]:checked')].map(el=>+el.dataset.trashRow));
   trashConfirm('restore',trashDraft.data.trash.filter(r=>ids.has(r.id)),null,true);return;
  }
  if(op==='restore-import'||op==='undo-import'){
   const action=op==='restore-import'?'restore':'trash',source=+b.dataset.source;
   const {rows}=await request(`/api/trash?source=${source}&action=${action}`);if($('details').open)trashConfirm(action,rows,source,true);return;
  }
  if(op==='apply'){
   b.disabled=true;trashBusy=true;const {back,...req}=trashDraft;
   const r=await post('/api/trash',JSON.stringify(req));
   batchSelection.clear();batchDraft=null;++batchRevision;trashDraft=null;
   $('details').close();await load();notice(`${r.changed} ${r.changed===1?'Buchung':'Buchungen'} ${req.action==='restore'?'wiederhergestellt':'entfernt'}.`);
   if(back)await trashHistory();
  }
 }catch(err){const box=$('dialogError');if(box)box.textContent=err.message;else notice(err.message,true);b.disabled=false;}
 finally{trashBusy=false;}
});
