'use strict';
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const eur=v=>new Intl.NumberFormat('de-DE',{style:'currency',currency:'EUR'}).format(v/100);
const dt=v=>v.split('-').reverse().join('.');
let state, lookup, started=false, revisit=false, task='', offset=0, busy=false, current;
const startTime=performance.now();
let activeTime=0,lastInput=startTime,clicks=0,keys=0,corrections=0,initialDone;
function interaction(){const now=performance.now();activeTime+=Math.min(30000,now-lastInput);lastInput=now;}
async function request(path, opts){const r=await fetch(path,opts);const d=await r.json();if(!r.ok)throw Error(d.error||'Anfrage fehlgeschlagen.');return d;}
async function load(){state=await request('/review/state');lookup=new Map(state.rows.map(r=>[r.id,r]));initialDone??=state.done;render();}
async function run(fn,message='Gespeichert.'){if(busy||!state)return;busy=true;$('notice').textContent='Wird verarbeitet …';try{await fn();await load();$('notice').textContent=message;}catch(e){$('notice').textContent=e.message;}finally{busy=false;}}
function post(path,body,headers={}){return request('/review/'+path,{method:'POST',body,headers:{'X-Local-Token':state.token,...headers}});}
function action(d){offset=0;return run(()=>post('action',JSON.stringify(d)));}
function title(r){return r.party||r.kind||'Bankbuchung';}
function table(rows, selectable=false, exceptions=[]){return `<div class="table-wrap"><table><thead><tr>${selectable?'<th>Auswahl</th>':''}<th>Datum / Konto</th><th>Buchung</th><th class="amount">Betrag</th></tr></thead><tbody>${rows.map(r=>`<tr>${selectable?`<td><input name="include" type="checkbox" value="${r.id}" aria-label="Buchung ${r.id} auswählen" ${exceptions.includes(r.id)?'data-selection-exception':'checked'}></td>`:''}<td>${dt(r.day)}<br>${esc(r.account)}</td><td><strong>${esc(title(r))}</strong>${exceptions.includes(r.id)?' <span class="pill warn">Ausnahme</span>':''}${r.deferred?` <span class="pill">Übersprungen</span>${revisit&&selectable?` <button type="button" data-resume-id="${r.id}">Einzeln zurückholen</button>`:''}`:''}<div class="booking-memo">${esc(r.memo)}</div></td><td class="amount ${r.cents>0?'positive':''}">${eur(r.cents)}</td></tr>`).join('')}</tbody></table></div>`;}
function options(all,chosen,empty){return `<option value="">${empty}</option>`+all.map(c=>`<option${c===chosen?' selected':''}>${esc(c)}</option>`).join('');}
function render(){
 const unresolved=state.rows.filter(r=>r.import_status==='pending_duplicate'&&!r.decision);
 const pending=unresolved.filter(r=>Boolean(r.deferred)===revisit);
 const openPairs=state.pairs.filter(p=>Boolean(lookup.get(p.a).deferred||lookup.get(p.b).deferred)===revisit);
 const listedSeries=state.series.filter(g=>Boolean(lookup.get(g[0].a).deferred||lookup.get(g[0].b).deferred)===revisit);
 const seriesKeys=new Set(listedSeries.flat().map(p=>`${p.a}:${p.b}`));
 const credits=new Set();
 const pairCards=[...listedSeries.map(pairs=>({type:'series',pairs})),...openPairs.filter(p=>{
   if(seriesKeys.has(`${p.a}:${p.b}`)||credits.has(p.b))return false;
   credits.add(p.b);return true;
 }).map(pair=>({type:'pair',pair}))];
 const grp=state.groups.map(c=>({type:'group',...c,ids:c.ids.filter(id=>Boolean(lookup.get(id).deferred)===revisit)})).filter(c=>c.ids.length);
 const deferred=state.rows.filter(r=>r.deferred&&(!r.decision||r.decision.op==='duplicate'));
 const dupeCards=pending.map(r=>({type:'duplicate',id:r.id}));
 const skippedCredits=new Set(state.pairs.filter(p=>lookup.get(p.a).deferred||lookup.get(p.b).deferred).map(p=>p.b));
 const skippedSeries=state.series.filter(g=>lookup.get(g[0].a).deferred||lookup.get(g[0].b).deferred);
 const skippedTasks=deferred.filter(r=>r.import_status==='pending_duplicate'&&!r.decision).length+skippedCredits.size-skippedSeries.reduce((n,g)=>n+g.length-1,0)+
   state.groups.filter(c=>c.ids.some(id=>lookup.get(id).deferred)).length;
 const amount=p=>Math.abs(lookup.get(p.a).cents);
 const collect=c=>c.type==='series'?c.pairs.reduce((n,p)=>n+amount(p),0):amount(c.pair);
 const selectedCount=c=>c.ids.length-c.ids.filter(i=>c.exceptions.includes(i)).length;
 // First resolve import integrity, then important totals and fast, defensible batches.
 const major=pairCards.filter(c=>c.type==='series'||collect(c)>=100000).sort((a,b)=>collect(b)-collect(a));
 const important=new Set(major);
 const ranked=grp.map(c=>({...c,selected:selectedCount(c)}));
 const batches=ranked.filter(c=>c.selected>1).sort((a,b)=>b.selected-a.selected);
 const remaining=ranked.flatMap(c=>c.selected>1?c.ids.filter(i=>c.exceptions.includes(i)).map(i=>({type:'group',ids:[i],exceptions:[],singleException:true})):
   c.ids.map(i=>({type:'group',ids:[i],exceptions:[],singleException:c.exceptions.includes(i)})));
 const matching=[...major,...pairCards.filter(c=>!important.has(c))];
 const clarify=[...dupeCards,...matching,...remaining];
 const tasks={batches,clarify};
 const defaultList=[...dupeCards,...batches,...matching,...remaining];
 const list=tasks[task]?.length?tasks[task]:defaultList;
 if(task&&!tasks[task]?.length)task='';
 $('undo').disabled=!state.canUndo;
 $('progressPanel').innerHTML=`<div class="section-head"><div><div class="eyebrow">FORTSCHRITT</div><h2>${state.done.toLocaleString('de-DE')} von ${state.total.toLocaleString('de-DE')} geprüft</h2></div><div class="flow"><span>${state.done===state.total?'Auswertung':'Vorläufige Auswertung'} · bestätigte Verknüpfungen wirken sofort</span><strong>${eur(state.income)} Einnahmen · ${eur(state.expenses)} Nettoausgaben</strong></div></div><progress max="${state.total||1}" value="${state.done}"></progress><p>${state.imports.sources} Exporte · ${unresolved.length} offene Importfälle · ${state.total-state.done-deferred.length} offen · ${deferred.length} übersprungen (Buchungen)${state.imports.source_warnings||state.imports.rows.error?' · Importwarnungen vorhanden':''}</p>`;
 offset=Math.min(offset,Math.max(0,list.length-1));current=list[offset];
 const batchRows=batches.reduce((sum,c)=>sum+c.selected,0);
 const singleIds=new Set([...pending.map(r=>r.id),...remaining.flatMap(c=>c.ids),...openPairs.flatMap(p=>p.kind==='transfer'?[p.a,p.b]:[p.b])]);
 const tasksHtml=`<div class="task-grid"><button data-task="batches" ${batchRows?'':'disabled'}><strong>Offen und gemeinsam prüfbar</strong><span>${batchRows} Buchungen in ${batches.length} Gruppen · größte Gruppen zuerst</span></button><button data-task="clarify" ${clarify.length?'':'disabled'}><strong>Offen und einzeln zu klären</strong><span>${singleIds.size} Buchungen · einschließlich Ausnahmen und Gegenbuchungen</span></button><button data-op="revisit" ${skippedTasks?'':'disabled'}><strong>Übersprungen</strong><span>${deferred.length} Buchungen · Zu übersprungenen Aufgaben</span></button><a class="button" href="/?status=reviewed#ledger"><strong>Bereits geprüft und nachträglich bearbeitbar</strong><span>${state.done} Buchungen in der Buchungsliste${state.excluded?` · davon ${state.excluded} ausgeschlossene Dubletten`:''}</span></a></div>`;
 const start=`<div class="welcome"><div class="eyebrow">ANALYSE ABGESCHLOSSEN</div><h2>Deine offenen Aufgaben</h2><p>Ähnliche Buchungen kannst du nach Sichtung gemeinsam bestätigen. Was nicht zusammenpasst, bleibt zur Einzelprüfung offen. Nichts wird ohne deine Entscheidung übernommen.</p>${tasksHtml}<button class="accent" data-op="start">${state.done?'Prüfung fortsetzen':'Prüfung starten'} →</button></div>`;
 if(started&&!revisit&&!current&&skippedTasks){revisit=true;task='';offset=0;return render();}
 const switcher=`<button data-op="revisit" ${!skippedTasks&&!revisit?'disabled':''}>${revisit?'Zur laufenden Prüfung':`Zu übersprungenen Aufgaben (${skippedTasks})`}</button>`;
 const resume=revisit&&current?'<button data-op="resume">Zurück in die reguläre Prüfung</button>':'';
 const requested=new URLSearchParams(location.search).get('booking');
 const booking=requested?lookup.get(Number(requested)):null;
 const bookingStatus=booking?`<section class="candidate"><h2>Buchung #${booking.id}</h2>${table([booking])}<p>${booking.decision&&booking.decision.op!=='duplicate'?`Geprüft · ${booking.decision.op==='external-transfer'?`Umbuchung · eigenes externes Konto: ${esc(booking.decision.own_account)}`:esc(booking.effective_category||'keine eigene Kategorie')}`:'Noch nicht fachlich geprüft'}${booking.effective_tax?` · Steuer ${booking.effective_tax_status==='confirmed'?'bestätigt':'vorgeschlagen'}: ${esc(booking.effective_tax)}`:''}</p></section>`:'';
 const stats=`<details class="session-stats"><summary>Aufwand dieser Sitzung</summary><p>${Math.max(0,state.done-initialDone)} Buchungen geprüft · ${clicks} Klicks · ${keys} Tastaturaktionen · ${corrections} Korrekturversuche · ${Math.round(activeTime/1000)} s aktive Zeit (Pausen über 30 s gekappt)</p></details>`;
 $('work').innerHTML=!state.complete?'<h2>Analyse unvollständig</h2><p>Starte die Analyse erneut.</p>':!started?bookingStatus+start:!current?`<h2>${revisit?'Keine übersprungenen Aufgaben mehr':'Aktuelle Prüfrunde abgeschlossen'}</h2><button data-op="home">Aufgabenübersicht</button>${switcher}${stats}`:`<div class="section-head card-pos"><div class="eyebrow">${revisit?'ZUVOR ÜBERSPRUNGENE AUFGABEN':'NÄCHSTE SINNVOLLE ENTSCHEIDUNG'}</div><div class="controls"><button data-op="home">Aufgabenübersicht</button>${switcher}${resume}${revisit?`<button data-page="1" ${offset+1>=list.length?'disabled':''}>Weiter →</button>`:'<button data-op="defer">Jetzt überspringen →</button>'}</div></div>`+({duplicate:duplicateCard,pair:pairCard,series:seriesCard,group:groupCard}[current.type])(current)+stats;
 if(state.complete&&started)$('work').insertAdjacentHTML('afterbegin',learningPanel());
 groupSelection.init($('work'));
}
function duplicateCard(c){const r=lookup.get(c.id);return `<h2>Mögliche Dublette <span class="pill warn">mittel</span></h2><p>Gleiches Konto, Buchungsdatum und Betrag; die Exportzeilen lassen sich nicht eindeutig zusammenführen.</p><h3>Neue Zeile</h3>${table([r])}<h3>Vergleichszeilen</h3>${table(r.duplicates.map(id=>lookup.get(id)))}<div class="controls review-actions"><button data-op="discard">Als Dublette ausschließen</button><button data-op="defer">Zurückstellen <kbd>S</kbd></button><button data-op="keep" class="accent">Eigenständige Buchung behalten</button></div>`;}
const kinds={transfer:'Umbuchung / interne Geldbewegung',refund:'Erstattung',reversal:'Storno / Korrekturbuchung',none:'Kein Zusammenhang'};
const label=p=>kinds[p.kind];
function pairCorrection(p){
 const a=lookup.get(p.a);
 const other=state.rows.filter(r=>r.id!==p.b&&r.cents>0&&r.cents<=-a.cents&&(r.import_status==='active'||r.decision?.keep)&&(!r.decision||(r.decision.op==='duplicate'&&r.decision.keep))&&Math.abs(Date.parse(r.day)-Date.parse(a.day))<=14*86400000);
 return `<details class="pair-correction"><summary>Anderer Zusammenhang</summary><div class="controls"><label>Gutschrift<select name="other"><option value="">Gezeigte Gutschrift behalten</option>${other.map(r=>`<option value="${r.id}">${dt(r.day)} · ${esc(r.account)} · ${eur(r.cents)} · ${esc(title(r))} · ${esc(r.memo.slice(0,70))}</option>`).join('')}</select></label><label>Tatsächliche Beziehung<select name="relation">${Object.entries(kinds).map(([k,v])=>`<option value="${k}" ${k===p.kind?'selected':''}>${v}</option>`).join('')}</select></label><button type="button" data-op="relation-save" data-pair="${p.a}:${p.b}:${p.kind}">Entscheidung speichern</button></div></details>`;
}
function learningPanel(){
 const w=state.learning;if(!w)return '';
 const pair=w.op==='learn-relationship', total=pair?w.pairs.length:w.ids.length;
 return `<section class="candidate"><h2>${total} vergleichbare ${pair?'Paare':'Buchungen'} gefunden</h2><p>${esc(pair?kinds[w.kind]:w.op==='learn-reject-category'?`Vorschlag „${w.category}“ verwerfen`:w.category)} · Nur nach Sichtung übernehmen. Entferne die Haken bei Ausnahmen.</p><form id="learnForm">${groupSelection.format('übernehmen')}${pair?w.pairs.map((p,i)=>`<label class="check"><input name="include" type="checkbox" value="${i}" checked> Paar übernehmen</label>${table([lookup.get(p.a),lookup.get(p.b)])}`).join(''):table(w.ids.map(i=>lookup.get(i)),true)}<button class="accent" data-submit data-singular="${pair?'Paar':'Buchung'}" data-plural="${pair?'Paare':'Buchungen'}">Auswahl übernehmen</button></form></section>`;
}
function candidate(p,alternative=false){return `<div class="candidate"><h3>${alternative?'Alternative: ':''}${label(p)} <span class="pill ${p.confidence==='niedrig'?'warn':''}">${p.confidence}</span></h3><p>${p.why.map(esc).join(' · ')}</p>${table([lookup.get(p.a),lookup.get(p.b)])}<div class="controls review-actions"><button data-op="reject" data-pair="${p.a}:${p.b}:${p.kind}">Gehört nicht zusammen${alternative?'':' <kbd>R</kbd>'}</button><button class="accent" data-op="link" data-pair="${p.a}:${p.b}:${p.kind}">Richtig${alternative?'':' <kbd>Enter</kbd>'}</button></div>${pairCorrection(p)}</div>`;}
function pairCard({pair:p}){const alternatives=state.pairs.filter(q=>q!==p&&(q.a===p.a||q.b===p.b)&&Boolean(lookup.get(q.a).deferred||lookup.get(q.b).deferred)===revisit);const same=alternatives.filter(q=>q.b===p.b).length;return `<h2>Gehören diese Buchungen zusammen?</h2><p>Deine Entscheidung verhindert, dass dieselbe Zahlung falsch als Einnahme oder Ausgabe gezählt wird.</p>${candidate(p)}${alternatives.length?`<details><summary>${alternatives.length} weitere Kandidaten gemeinsam vergleichen</summary>${alternatives.map(q=>candidate(q,true)).join('')}${same&&state.pairs.filter(q=>q.b===p.b).length===same+1?`<button data-op="reject-credit" data-credit="${p.b}">Keiner der ${same+1} Vorschläge passt zu dieser Gutschrift</button>`:''}</details>`:''}<button data-op="defer">Zurückstellen <kbd>S</kbd></button>`;}
function seriesCard({pairs}){return `<h2>Mögliche Umbuchungsserie</h2><p>Wiederkehrender Betrag, Kontorichtung und Zweck. Paare mit niedriger Evidenz sind abgewählt. Bestätige nur Paare, deren beide Seiten zusammengehören.</p><form id="seriesForm">${groupSelection.format('bestätigen')}${pairs.map((p,i)=>`<div class="candidate"><div class="section-head"><label class="check"><input type="checkbox" name="include" value="${i}" ${p.confidence==='niedrig'?'data-selection-exception':'checked'}> Paar auswählen <span class="pill ${p.confidence==='niedrig'?'warn':''}">${p.confidence}</span></label><button type="button" data-op="reject" data-pair="${p.a}:${p.b}:${p.kind}">Paar ablehnen</button></div><p>${p.why.map(esc).join(' · ')}</p>${table([lookup.get(p.a),lookup.get(p.b)])}${pairCorrection(p)}</div>`).join('')}<div class="controls review-actions"><button type="button" data-op="defer">Zurückstellen <kbd>S</kbd></button><button class="accent" data-submit data-singular="Paar" data-plural="Paare"><span data-submit-label>Ausgewählte Paare bestätigen</span> <kbd>Enter</kbd></button></div></form>`;}
function counterpartyForm(r){
 if(!r)return '<p>Für eine Verknüpfung bitte genau eine Buchung auswählen. Mehrere Buchungen kannst du gemeinsam als externe Umbuchungen bestätigen.</p>';
 const candidates=state.rows.filter(t=>t.id!==r.id&&t.account!==r.account&&t.cents===-r.cents&&t.cents&&
   (!t.decision||t.decision.op==='duplicate'&&t.decision.keep||['classify','safe-classify','learn-classify'].includes(t.decision.op))&&
   (t.import_status==='active'||t.decision?.keep)&&!state.links.some(p=>p.a===t.id||p.b===t.id));
 const distance=t=>Math.abs(Date.parse(t.day)-Date.parse(r.day));candidates.sort((a,b)=>distance(a)-distance(b));
 return candidates.length?`<form id="manualTransfer" data-id="${r.id}" class="controls"><label>Gegenbuchung auf anderem Girokonto<select name="other" required><option value="">Bitte auswählen</option>${candidates.map(t=>`<option value="${t.id}">${dt(t.day)} · ${esc(t.account)} · ${eur(t.cents)} · ${esc(title(t))} · ${esc(t.memo.slice(0,75))}</option>`).join('')}</select></label><button class="accent">Beide Buchungen als Umbuchung verknüpfen</button></form>`:'<p>Kein verfügbarer Gegenbetrag auf einem anderen importierten Konto gefunden.</p>';
}
function transferEditor(r){
 return `<label>Transaktionsart<select id="actualType"><option value="normal">${r.cents<0?'Ausgabe':r.cents>0?'Einnahme':'Neutral'}</option>${r.cents?'<option value="transfer">Umbuchung</option>':''}</select></label>`;
}
function transferPanel(){return `<section id="transferEditor" hidden><h3>Umbuchung bestätigen</h3><p id="transferSelection" aria-live="polite"></p><div id="counterpartyForm"></div><form id="externalTransfer" class="external-transfer"><label>Eigenes, nicht importiertes Konto<input name="own_account" maxlength="160" required placeholder="z. B. mein Depot"></label><div id="transferSummary" aria-live="polite"></div><button id="confirmExternal" class="accent" disabled>0 Umbuchungen bestätigen</button></form></section>`;
}
function updateTransferChoice(){
 const panel=$('transferEditor');if(!panel||panel.hidden)return;
 const ids=checked($('categoryForm'));
 $('transferSelection').textContent=`${ids.length} ausgewählt · Bestätigte Umbuchungen zählen weder als Einnahmen noch als Ausgaben.`;
 $('counterpartyForm').innerHTML=counterpartyForm(ids.length===1?lookup.get(ids[0]):null);
 updateTransferSummary();
}
function groupCard(c){const rows=c.ids.map(i=>lookup.get(i)), r=rows[0], p=r.proposal;
 const allowed=state.categories.filter(c=>categoryFits(c,r.cents));
 const proposed=allowed.includes(p.category)?p.category:'';
 const alternatives=p.alternatives.filter(c=>c!==proposed&&allowed.includes(c));
 return `<h2>${esc(title(r))} <span class="pill ${p.confidence==='unklar'?'warn':''}">${esc(p.confidence)}</span></h2><p><strong>${esc(p.category||'Kategorie unklar')}</strong> · ${esc(p.art)} (${esc(p.art_confidence)}) · ${rows.length} Buchung(en)</p>${c.singleException?'<p>Diese Buchung weicht im Betrag oder in der Stärke des Vorschlags von ihrer Gruppe ab und wird deshalb einzeln geprüft.</p>':''}<p>${p.why.map(esc).join(' · ')}${p.tax?` · möglicher Steuerhinweis: ${esc(p.tax)} (mittlere Evidenz)`:' · kein Steuerhinweis erkannt'}</p>${rows.length>1?'<p>Diese Buchungen haben vergleichbare Merkmale. Prüfe die Auswahl gemeinsam und wähle bei Bedarf eine andere Kategorie. Markierte Ausnahmen sind nicht vorausgewählt.</p>':''}<form id="categoryForm">${groupSelection.format('bestätigen')}${table(rows,true,c.exceptions)}<div class="controls review-actions">${transferEditor(r)}<label>Kategorie <select name="category"><option value="__transfer" hidden disabled>Keine Kategorie erforderlich</option>${!proposed?'<option value="__choose" selected>Kategorie auswählen</option>':''}${options(allowed,proposed,'Geprüft – Kategorie nicht bestimmbar')}</select></label><label>Steuerhinweis <select name="tax"><option value="__transfer" hidden disabled>Nicht erforderlich</option>${options(state.taxes,p.tax,'Kein Hinweis')}</select></label><button id="normalConfirm" class="accent" data-submit data-singular="Buchung" data-plural="Buchungen"><span data-submit-label>Auswahl bestätigen</span> <kbd>Enter</kbd></button></div><div id="normalEditor">${alternatives.length?`<div class="controls"><span>Alternativen:</span>${alternatives.map(c=>`<button type="button" data-alt="${esc(c)}">${esc(c)}</button>`).join('')}</div>`:''}<div class="controls review-actions">${p.category?`<button type="button" data-op="reject-category" data-category="${esc(p.category)}">Vorschlag verwerfen <kbd>R</kbd></button>`:''}<button type="button" data-op="defer">Auswahl zurückstellen <kbd>S</kbd></button></div></div></form>${r.cents?transferPanel():''}<details><summary>Eigene Kategorie hinzufügen</summary><form id="addCategory" class="controls"><label>Name, z. B. Hauptgruppe / Untergruppe<input name="name" maxlength="100" required></label><button>Hinzufügen</button></form></details>`;
}
document.addEventListener('change',e=>{
 if(e.target.id!=='actualType')return;
 const panel=$('transferEditor');if(!panel)return;
 const transfer=e.target.value==='transfer';panel.hidden=!transfer;$('normalEditor').hidden=transfer;$('normalConfirm').hidden=transfer;
 for(const name of ['category','tax']){
  const field=$('categoryForm').elements[name];
  if(transfer){field.dataset.normalValue=field.value;field.value='__transfer';}
  else if(field.disabled){
   const value=field.dataset.normalValue;
   field.value=[...field.options].some(o=>!o.disabled&&o.value===value)?value:'__choose';
 }
  field.disabled=transfer;
 }
 updateTransferChoice();
});
document.addEventListener('group-selection',e=>{if(e.target.id==='categoryForm')updateTransferChoice();});
document.addEventListener('input',e=>{if(e.target.form?.id==='externalTransfer')updateTransferSummary();});
function externalSelection(form){
 const own_account=form.elements.own_account.value.trim();
 const selected=checked($('categoryForm'));
 const linked=new Set(state.links.flatMap(p=>[p.a,p.b]));
 const rows=selected.map(id=>lookup.get(id)).filter(r=>r.cents&&!linked.has(r.id)&&r.decision?.op!=='external-transfer'&&
   (r.import_status==='active'||r.decision?.keep));
 const delta=[0,0];
 for(const r of rows){if(r.cents>0)delta[0]-=r.cents;else delta[1]+=r.cents;}
 const ids=rows.map(r=>r.id).sort((a,b)=>a-b);
 return {ids,own_account,delta,selected:selected.length,valid:ids.length>0&&own_account.length>0&&own_account.length<=160};
}
function updateTransferSummary(){
 const form=$('externalTransfer');if(!form)return;
 const {ids,own_account,delta,selected,valid}=externalSelection(form);
 $('transferSummary').innerHTML=`<p><strong>${selected} ausgewählt</strong> · ${ids.length} als Umbuchung geeignet · Eigenes Konto: <strong>${esc(own_account||'noch nicht angegeben')}</strong></p><p>Änderung: Einnahmen ${eur(delta[0])} · Nettoausgaben ${eur(delta[1])}. Es wird keine Gegenbuchung erzeugt.</p>${selected!==ids.length?'<p>Nicht geeignete Buchungen bleiben unverändert.</p>':''}`;
 const button=$('confirmExternal');button.disabled=!valid;
 button.textContent=`${ids.length} ${ids.length===1?'Umbuchung':'Umbuchungen'} bestätigen`;
}
function confirmTransfer(form){
 const selection=externalSelection(form);
 if(!selection.valid)return;
 const {ids,own_account,delta}=selection;
 return run(async()=>{
   const payload={ids,own_account,field:'type',value:'external-transfer'};
   const send=data=>request('/api/action',{method:'POST',headers:{'X-Local-Token':state.token},body:JSON.stringify({...payload,...data})});
   const p=await send({op:'batch-preview'});
   const current=externalSelection(form);
   if(JSON.stringify(p.eligible)!==JSON.stringify(ids)||JSON.stringify(p.delta)!==JSON.stringify(delta)||
      JSON.stringify(current.ids)!==JSON.stringify(ids)||current.own_account!==own_account||$('actualType')?.value!=='transfer'||!form.isConnected){
     throw Error('Die Auswahl hat sich geändert. Bitte erneut prüfen und bestätigen.');
   }
   await send({op:'batch-apply',token:p.token,confirmed_own:true,confirm_type:true});
 });
}
function checked(form){return form?new FormData(form).getAll('include').map(Number):[];}
function taskIds(){
 if(!current)return [];
 if(current.type==='pair')return current.pair.kind==='transfer'?[current.pair.a,current.pair.b]:[current.pair.b];
 if(current.type==='series')return current.pairs.flatMap(p=>[p.a,p.b]);
 if(current.type==='duplicate')return [current.id];
 return current.ids;
}
function defer(){const ids=taskIds();if(ids.length)action({op:'defer',ids});}
function resumeTask(){
 const ids=(current.type==='pair'?[current.pair.a,current.pair.b]:taskIds()).filter(i=>lookup.get(i).deferred);
 if(ids.length)action({op:'resume',ids});
}
function pairAction(b){const [a,x,kind]=b.dataset.pair.split(':');const box=b.closest('.pair-correction');
 const actual=box?box.querySelector('[name=relation]').value:b.dataset.op==='reject'?'none':kind;
 return action({op:'relationship-review',a:+a,b:+x,proposed:kind,kind:actual,other:box?.querySelector('[name=other]').value});}
document.addEventListener('click',e=>{if(busy)return;if(e.isTrusted&&e.target.closest('main button,main input,main select,main summary')){clicks++;interaction();}
 const b=e.target.closest('button');if(!b||b.disabled)return;
 if(b.dataset.page){offset+=+b.dataset.page;return render();}
 if(b.dataset.alt){$('categoryForm').elements.category.value=b.dataset.alt;return;}
 if(b.dataset.resumeId)return action({op:'resume',ids:[+b.dataset.resumeId]});
 if(b.dataset.task){task=b.dataset.task;started=true;revisit=false;offset=0;return render();}
 const op=b.dataset.op;if(!op)return;
 if(op==='home'){started=false;task='';revisit=false;offset=0;return render();}
 if(op==='reject-credit'){
   const credit=+b.dataset.credit;return action({op,credit,pairs:state.pairs.filter(p=>p.b===credit).map(p=>[p.a,p.b,p.kind])});
 }
 if(op==='start'){started=true;offset=0;return render();}
 if(op==='revisit'){started=true;revisit=!revisit;task='';offset=0;return render();}
 if(op==='resume')return resumeTask();
 if(op==='rescan')return run(()=>post('scan','{}'),'Analyse aktualisiert.');
 if(op==='undo')return action({op});if(['link','reject','relation-save'].includes(op))return pairAction(b);
 if(op==='defer')return defer();if(op==='discard'||op==='keep')return action({op:'duplicate',ids:[current.id],keep:op==='keep'});
 if(op==='reject-category'){const ids=checked($('categoryForm'));if(ids.length)return action({op,ids,category:b.dataset.category});$('notice').textContent='Bitte mindestens einen Eintrag auswählen.';}
});
document.addEventListener('submit',e=>{e.preventDefault();if(busy)return;const form=e.target;const data=new FormData(form);const ids=checked(form);
 if(form.id==='addCategory')return action({op:'category-add',name:data.get('name')});
 if(form.id==='manualTransfer')return action({op:'manual-transfer',id:+form.dataset.id,other:+data.get('other')});
 if(form.id==='externalTransfer')return confirmTransfer(form);
 if(!ids.length){$('notice').textContent='Bitte mindestens einen Eintrag auswählen.';return;}
 if(form.id==='learnForm'){
   const w=state.learning;
   return action(w.op!=='learn-relationship'?{op:w.op,ids}:{op:w.op,kind:w.kind,pairs:ids.map(i=>{const p=w.pairs[i];return [p.a,p.b,p.kind];})});
 }
 if(form.id==='seriesForm')return action({op:'link-many',pairs:ids.map(i=>[current.pairs[i].a,current.pairs[i].b])});
 if(form.id==='categoryForm'){
   if($('actualType')?.value==='transfer')return;
   if(data.get('category')==='__choose'){$('notice').textContent='Wähle eine Kategorie oder „Geprüft – Kategorie nicht bestimmbar“.';form.elements.category.focus();return;}
   const p=lookup.get(current.ids[0]).proposal;
   if(data.get('category')!==p.category||data.get('tax')!==p.tax)corrections++;
   offset=0;return action({op:'classify',ids,category:data.get('category'),tax:data.get('tax')});
 }
});
document.addEventListener('keydown',e=>{if(busy||!state||e.repeat||e.ctrlKey||e.metaKey||e.altKey||e.target.closest('input,select,textarea,button,summary'))return;
 const key=e.key.toLowerCase();let target;if(key==='u')target=$('undo');
 if(key==='s')target=$('work').querySelector('[data-op=defer]');if(key==='r')target=$('work').querySelector('[data-op=reject],[data-op=reject-category]');
 if(key==='enter')target=$('work').querySelector('form:not([hidden]) [data-submit]:not([hidden]):not([hidden] *),[data-op=link],[data-op=start]');if(target&&!target.disabled){keys++;interaction();e.preventDefault();target.click();}
});
$('csv').addEventListener('change',e=>{const files=[...e.target.files];e.target.value='';if(files.length)run(async()=>{for(const file of files)await post('import',file,{'X-Import-Name':encodeURIComponent(file.name)});},'Import und Analyse abgeschlossen.');});
load().catch(e=>{$('notice').textContent=e.message;});
