'use strict';
const qualityFields={art:'Transaktionsart',category:'Kategorie',cost:'Kostenart',tax:'Steuerkennzeichen',saving:'Sparen & Anlage',recurring:'Wiederkehrende Zahlung'};
const qualityLabels={open:'Offen',keep:'Behalten',adopt:'Übernommen',edit:'Selbst geändert',later:'Für später'};
let qa=null, qaSerial=0, qaTimer, qaBusy=false, qaMode='guided', qaFilter='open', qaQuery='', qaSort='recommended', qaPage=0;
let qaScope='second', qaModelName='', qaChooser=false, qaStore=null, qaLedgerDirty=false;
const qaScopeNames={manual:'Manuell prüfen',pre:'KI-Vorprüfung',second:'KI-Zweitprüfung'};
window.addEventListener('hashchange',()=>{
 if(view()!=='quality'){clearTimeout(qaTimer);qaOllama=null;return;}
 if(location.hash==='#quality'&&qaScope!=='second'&&!qaBusy)qaSwitch('second');
});
let qaOllama=null;
const qaOllamaLabels={missing:'Nicht erkannt',off:'Nicht gestartet',unreachable:'Nicht erreichbar',starting:'Wird gestartet',ready:'Bereit',loading:'Modell wird geladen',error:'Fehler'};
const qaFailureLabels={connection:'Ollama-Verbindung',model:'Modellaufruf',storage:'KI-Ergebnisse speichern',database:'Buchungsdatenbank',startup:'Ollama-Start',installation:'Ollama-Installation',worker:'Prüfprozess'};
let qaFocus=null, qaEdit=false, qaSelection=new Set(), qaExcluded=new Set(), qaMessage='';

async function showQuality(){
 const serial=++qaSerial;clearTimeout(qaTimer);
 if(qaStore===null&&location.hash==='#assistant')qaScope=state.tx.some(t=>!t.reviewed&&t.status!=='excluded')?'manual':'second';
 if(!$('qaHome'))$('content').innerHTML='<section id="qaHome" class="panel" aria-live="polite">KI-Prüfung laden …</section>';
 try{
  const data=await request(`/quality/state?mode=${qaScope}`);
  if(serial!==qaSerial||view()!=='quality')return;
  qaStore=data.mode;qa=data;renderQuality();
  if(qaScope!=='manual')qaCheckOllama(serial);
 }catch(e){if(view()==='quality'&&serial===qaSerial)qaError(e.message);}
}
function qaError(message){const box=$('qaError')||$('qaHome');if(box)box.textContent=message;}
function qaRunning(){return ['running','pausing'].includes(qa.job.status);}
function qaProgress(){
 const j=qa.job;
 if(!qaRunning())return '';
 return `<p><strong>${j.status==='pausing'?'Wird sicher unterbrochen …':esc(j.phase||'Prüfung vorbereiten')}</strong></p><progress aria-label="Lauffortschritt" ${j.total?`max="${j.total}" value="${j.done||0}"`:''}></progress><p>${j.total?`${j.done||0} von ${j.total} ${esc(j.label)}`:'Die lokale Prüfung startet.'} ${j.label==='Zusatzbewertungen'?`· ${j.bookings||qa.available} Buchungen bereits mit Regeln geprüft.`:''}</p><button data-qa="pause" ${j.status==='pausing'?'disabled':''}>Sicher unterbrechen</button>`;
}
const qaInstalledModels=()=>qaOllama?.models||[];
const qaSuitableModels=()=>qaInstalledModels().filter(m=>!m.reason);
const qaCanStart=()=>!qaRunning()&&(!!qaOllama?.autostart||qaOllama?.state==='ready'&&qaSuitableModels().length>0);
const qaHasWork=()=>!!(qaScope==='pre'?qa.new_bookings:qa.available);
const qaCopyCommand=(id,cmd)=>`<pre class="qa-command"><code id="${id}">${esc(cmd)}</code></pre><button data-qa="ollama-copy" data-target="${id}">Befehl kopieren</button> <span id="${id}Status" role="status"></span>`;
function qaOllamaPanel(){
 const s=qaOllama;
 if(!s)return '<p class="quiet">Ollama-Status wird geprüft …</p>';
 const noModel=s.state==='ready'&&!qaSuitableModels().length;
 const help=!!s.command&&s.can_start&&s.error;
 const modelHelp=(noModel||s.state==='missing')&&s.pull_command;
 return `<div class="controls"><strong>Ollama: ${qaOllamaLabels[s.state]||'Fehler'}</strong>${s.state==='ready'||s.state==='loading'?`<small>${esc(s.endpoint)}${s.fallback?' · vorhandener Windows-Dienst am Standardport':''}</small>`:''}
 ${['off','error','unreachable'].includes(s.state)&&s.can_start&&!qaRunning()?'<button data-qa="ollama-start">Ollama lokal starten</button>':''}
 ${s.state!=='starting'?'<button data-qa="ollama-check">Verbindung erneut prüfen</button>':''}</div>
 ${s.state==='missing'?'<p>Ollama wurde nicht erkannt. Für KI-Prüfungen benötigst du Ollama und ein lokal installiertes Modell. <a href="https://ollama.com/download" target="_blank" rel="noopener noreferrer">Ollama herunterladen</a></p>':''}
 ${s.error?`<p class="quiet">${esc(s.error)}</p>`:''}${s.autostart?'<p class="quiet">Ollama wird bei der nächsten KI-Prüfung automatisch lokal gestartet.</p>':''}
 ${noModel?`<p>${qaInstalledModels().length?'Kein installiertes Modell ist für die KI-Prüfung geeignet.':'Ollama ist erreichbar, aber es ist kein lokales Modell installiert.'}</p>`:''}
 ${s.state==='ready'?qaInstalledModels().filter(m=>m.reason).map(m=>`<p>${esc(m.name)}: ${esc(m.reason)}</p>`).join(''):''}
 ${s.resume_error?`<p>Fortsetzen nicht verfügbar: ${esc(s.resume_error)}</p>`:''}
 ${modelHelp?`<p>Empfehlung: Qwen3 4B. Nach der Ollama-Installation und bei laufendem Dienst in PowerShell ausführen. SaldoLens lädt keine Modelle automatisch herunter.</p>${qaCopyCommand('qaPullCommand',s.pull_command)}`:''}
 ${help?`<p>Alternativ manuell in PowerShell starten:</p>${qaCopyCommand('qaServeCommand',s.command)}`:''}`;
}
function qaUpdateOllama(s){
 if(JSON.stringify(qaOllama)===JSON.stringify(s))return;
 qaOllama=s;if($('qaOllama'))$('qaOllama').innerHTML=qaOllamaPanel();
 const start=document.querySelector('[data-qa=models]'),resume=document.querySelector('[data-qa=resume]');
 if(start)start.disabled=!qaCanStart()||!qaHasWork();
 if(resume)resume.disabled=!s?.resume_available;
 if($('qaModelChooser'))$('qaModelChooser').innerHTML=qaModelChoose();
}
async function qaCheckOllama(serial=qaSerial){
 try{
  const {ollama}=await request('/quality/ollama',{cache:'no-store'});if(view()!=='quality'||serial!==qaSerial)return;
  qaUpdateOllama(ollama);qaPoll();
 }catch(e){if(serial===qaSerial&&view()==='quality'){qaUpdateOllama({state:'unreachable',error:'Ollama-Status konnte nicht abgefragt werden.'});qaPoll();}}
}
function qaPoll(){
 clearTimeout(qaTimer);if(qaScope==='manual')return;
 const serial=qaSerial,fast=qaRunning()||qaOllama?.state==='starting';
 qaTimer=setTimeout(async()=>{
  if(view()!=='quality')return;
  try{
   const {job,ollama}=await request('/quality/progress',{cache:'no-store'});if(view()!=='quality'||serial!==qaSerial)return;
   const changed=qa.job.status!==job.status;qa.job=job;qaUpdateOllama(ollama);
   if(changed)return showQuality();
   $('qaRuntime').innerHTML=qaProgress();qaPoll();
  }catch(e){if(serial!==qaSerial||view()!=='quality')return;
   qaUpdateOllama({state:'unreachable',error:'Ollama-Status konnte nicht abgefragt werden.'});qaPoll();}
 },fast?850:2200);
}
function qaDetails(r){
 const rows=Object.entries(r.evaluation?.evaluations||{}).map(([k,v])=>[esc(k),v.metrics.category?.übereinstimmend||0,v.metrics.category?.abweichend||0,v.metrics.category?.enthalten||0,v.seconds?`${v.seconds.toFixed(1)} s`:'–']);
 return `<details class="panel"><summary>Technische Details</summary><p>Pipeline ${esc(r.version)} · ${esc(r.model||'Regeln und N-Gramm')} · ${r.patterns_completed||0} zusätzliche Sprachmodellbewertungen · Laufkennung ${esc(r.run.slice(0,16))}.</p><p>${r.uncertain||0} Fälle ohne Kategorie- oder Typvorschlag. ${r.supported_categories??'–'} Kategorievorschläge mit mindestens mittlerer, nicht kalibrierter Evidenz. Die KI prüft keine Absetzbarkeit.</p>${r.audit?.counts?`<p>Letzter gespeicherter Finanzaudit: ${r.audit.counts.FEHLER} Fehler · ${r.audit.counts.WARNUNG} Warnungen${r.audit.at?` · ${esc(new Date(r.audit.at).toLocaleString('de-DE'))}`:''}.</p>`:''}${rows.length?`<p>Modellvergleich: Übereinstimmung ist kein Nachweis für Richtigkeit.</p>${analysisTable(['Verfahren','Kategorie gleich','Kategorie anders','Enthalten','Laufzeit'],rows)}`:''}</details>`;
}
function qaStat(filter,count,label){return `<button data-qa="stat" data-filter="${filter}" aria-pressed="${qaMode==='list'&&qaFilter===filter}"><strong>${count.toLocaleString('de-DE')}</strong>${label}</button>`;}
function qaModelChoose(){
 if(!qaChooser)return '';
 const available=qaSuitableModels();
 if(available.length&&!available.some(m=>m.name===qaModelName))qaModelName=available.find(m=>m.name===qa.model)?.name||available[0].name;
 const label=m=>`${m.name}${m.name==='qwen3.5:9b'?' (bevorzugt)':''}${m.size?' · '+(m.size/1e9).toFixed(2)+' GB':''}${m.capabilities.length?' · '+m.capabilities.join(', '):''}`;
 return `<div class="qa-editor">
 ${qaOllama?.state==='ready'&&available.length?`<label>Lokales Modell<select id="qaModel">${available.map(m=>opt(m.name,label(m),qaModelName)).join('')}</select></label>`:''}
 ${qaOllama?.autostart?`<p>SaldoLens startet Ollama und prüft, ob ${esc(qaModelName||qa.model)} installiert ist. Für eine andere Modellwahl starte Ollama zuerst.</p>`:''}
 <div class="controls"><button class="accent" data-qa="start" ${qaCanStart()&&qaHasWork()&&!qaRunning()?'':'disabled'}>Mit diesem Modell starten</button><button data-qa="close-models">Schließen</button></div></div>`;
}
function renderQuality(){
 const r=qa.report; const j=qa.job, limits=r?Object.values(r.limits||{}).reduce((a,b)=>a+b,0):0;
 const resumable=['paused','error'].includes(j.status);
 const open=r?.counts.open||0,later=r?.counts.later||0,done=r?.counts.done||0;
 const when=r?.finished||r?.finished_at;
 $('content').innerHTML=`<section id="qaHome" class="panel qa-home"><div class="eyebrow">LOKALER FINANZASSISTENT</div><h2>${qaScope==='manual'?'Neue Buchungen prüfen':qaScopeNames[qaScope]}</h2>
 <div class="controls qa-actions" aria-label="Arbeitsmodus">${Object.entries(qaScopeNames).map(([k,label])=>`<button data-qa="scope" data-scope="${k}" aria-pressed="${qaScope===k}">${label}${k==='manual'?` (${qa.new_bookings})`:''}</button>`).join('')}</div>
 <p>${qaScope==='manual'?'Neue Buchungen ohne KI-Vorschläge zuordnen.':qaScope==='pre'?'Neue Buchungen zuerst von der KI einschätzen lassen. Erst deine Bestätigung macht daraus eine menschliche Entscheidung.':'Bereits geprüfte Buchungen unabhängig kontrollieren. Du entscheidest, welche Hinweise du übernehmen möchtest.'} Alles bleibt lokal.</p>
 ${qa.stale?'<p class="warning">Der Buchungsbestand hat sich seit dem letzten Lauf geändert. Starte eine neue Prüfung; der alte Stand bleibt archiviert.</p>':''}
 ${qaScope==='second'&&r?`<div class="qa-stats">${qaStat('checked',r.count,'KI-geprüfte Buchungen')}${qaStat('pending',open+later,'Offene Hinweise')}${qaStat('done',done,'Erledigte Hinweise')}${qaStat('limits',limits,'Nicht eindeutig beurteilbar')}</div>`:''}
 ${r&&qaScope!=='manual'?`<p class="quiet">Letzter Lauf: ${when?esc(new Date(when).toLocaleString('de-DE')):'Zeitpunkt nicht gespeichert'} · ${esc(r.model||'Regeln und N-Gramm')}</p>`:!r?`<p><strong>${(qaScope==='pre'?qa.new_bookings:qa.available).toLocaleString('de-DE')} Buchungen</strong> verfügbar · ${esc(qa.model)}</p>`:''}
 ${qaScope!=='manual'?`<div id="qaOllama" aria-live="polite">${qaOllamaPanel()}</div>`:''}
 <div id="qaRuntime" aria-live="polite">${qaProgress()}</div>
 ${qaScope!=='manual'&&resumable?`<p class="${j.status==='error'?'warning':'quiet'}"><strong>${j.status==='error'?'Letzter Prüflauf fehlgeschlagen.':'Prüfung unterbrochen.'}</strong> ${qaFailureLabels[j.error_kind]?`${qaFailureLabels[j.error_kind]}: `:''}${esc(j.error||'')}${j.resumable?' Fortsetzungsstand vorhanden.':' Kein Fortsetzungsstand vorhanden.'}</p>`:''}
 <div class="controls qa-actions">${r?`<button class="accent" data-qa="guided">${qaScope==='second'?'Hinweise prüfen':'Buchungen prüfen'}</button><button data-qa="list">Alle Ergebnisse</button>`:''}${qaScope!=='manual'&&!qaRunning()?`${j.resumable?`<button class="accent" data-qa="resume" ${qaOllama?.resume_available?'':'disabled'}>Prüfung fortsetzen</button>`:''}<button ${!r&&!resumable?'class="accent"':''} data-qa="models" ${qaCanStart()&&qaHasWork()?'':'disabled'}>${r?'Erneut prüfen':resumable?'Neue Prüfung starten':'KI-Prüfung starten'}</button>`:''}</div>
 <div id="qaModelChooser">${qaModelChoose()}</div>
 ${qaScope!=='manual'&&qaChooser?'<p class="quiet">Eine neue Prüfung archiviert die bisherigen Ergebnisse. Deine Entscheidungen und unveränderten Prüfstände bleiben erhalten.</p>':''}
 <p id="qaError" role="alert"></p><p id="qaMessage" role="status">${esc(qaMessage)}</p></section>
 ${r?`<section class="panel qa-work" id="qaWork"><div class="section-head"><h2>${qaMode==='guided'?'Hinweis für Hinweis':'Alle Ergebnisse'}</h2>${r.undo?'<button data-qa="undo">Rückgängig</button>':''}</div><div class="qa-progress"><progress aria-label="Bearbeitungsfortschritt" max="${Math.max(open+later+done,1)}" value="${done}"></progress><span>${done} erledigt · ${open} offen${later?` · ${later} für später`:''}</span></div><div id="qaBody"></div></section>
 ${qaScope!=='manual'?qaDetails(r):''}`:''}`;
 if(r)qaBody();qaPoll();
}
function qaGroup(x){
 if(!x?.group)return x?[x]:[];
 return [x,...qa.report.items.filter(a=>a.id!==x.id&&a.group===x.group&&a.disposition===x.disposition).slice(0,99)];
}
function qaCurrent(){
 return qa.report.items.find(x=>x.id===qaFocus&&['open','later'].includes(x.disposition))||qa.report.items.find(x=>x.disposition==='open');
}
function qaSelected(rows){return rows.filter(x=>!qaExcluded.has(x.id));}
function qaActionButtons(x,rows){
 const n=rows.length, field=qaScope==='pre'?(x.adopt.includes('art')?'art':null):x.adopt.includes('category')?'category':x.adopt[0];
 return `<div class="controls qa-actions">${qaScope==='second'?`<button data-qa="keep" ${n?'':'disabled'}>Meine Entscheidung behalten${n>1?` (${n})`:''}</button>`:''}${field?`<button class="accent" data-qa="adopt" data-field="${field}" ${n?'':'disabled'}>${field==='art'?'Als Umbuchung verknüpfen':qaScope==='pre'?'KI-Vorschlag bestätigen':'KI-Vorschlag übernehmen'}${n>1?` (${n})`:''}</button>`:''}${qaScope!=='manual'?`<button data-qa="edit" ${n?'':'disabled'}>${qaScope==='pre'?'Eigene Entscheidung eingeben':'Selbst ändern'}</button>`:''}${qaScope==='pre'?'<button data-qa="decline">Vorschlag ablehnen und manuell prüfen</button>':''}<button data-qa="${x.disposition==='later'?'reopen':'later'}" ${n?'':'disabled'}>${x.disposition==='later'?'Wieder öffnen':'Später prüfen'}</button></div>`;
}
function qaComparison(x){
 if(qaScope==='pre')return Object.entries(qualityFields).map(([k,label])=>{
  const f=x.model.fields?.[k],v=x.model[k];return `<div class="qa-pair qa-single"><span>${esc(label)}</span><div><strong>${esc(v&&!['Unklar','unklar'].includes(v)?v:'Nicht eindeutig')}</strong><small>${esc(f?`${f.source} · ${f.level}`:'Älterer Vorschlag · bitte prüfen')}</small>${f?.reason?`<small>${esc(f.reason)}</small>`:''}${f?.alternate?`<small>Alternative des Sprachmodells (unsicher): ${esc(f.alternate)}</small>`:''}</div></div>`;
 }).join('');
 const fields=x.diff.length?x.diff:x.pattern?['category']:[];
 return fields.map(k=>`<div class="qa-pair ${qaScope==='pre'?'qa-single':''}"><span>${esc(qualityFields[k])}</span>${qaScope==='second'?`<div><small>Meine Entscheidung</small><strong>${esc(x.current[k]||'Nicht festgelegt')}</strong></div>`:''}<div><small>KI-Vorschlag</small><strong>${esc(x.model[k]||'Keine eindeutige Empfehlung')}</strong></div></div>`).join('');
}
function qaCard(){
 const x=qaCurrent();
 if(!x)return `<p class="qa-empty">${qa.report.counts.later?'Keine sofort offenen Hinweise. Zurückgestellte Fälle findest du unter „Für später“.':'Alles erledigt. Aktuell gibt es keine offenen Hinweise.'}</p>${qa.report.counts.later?'<button data-qa="later-list">Für später ansehen</button>':''}`;
 const group=qaGroup(x), rows=qaSelected(group), first=rows[0]||x;
 return `<article class="qa-card" data-case="${x.id}"><div class="section-head"><div><div class="eyebrow">${group.length>1?`${group.length} GLEICHARTIGE BUCHUNGEN`:`BUCHUNG #${x.id}`}</div><h3>${esc(x.party||'Buchung')}</h3><p>${date(x.day)} · ${esc(x.account)}</p></div><strong class="qa-amount">${money(x.cents)}</strong></div><p class="details-memo">${esc(x.memo)}</p>
 ${qaScope==='pre'&&x.model.model_status==='error'?'<p class="warning">Das Sprachmodell lieferte keine verwertbare Antwort (technischer Fehler). Lokale Hinweise sind separat gekennzeichnet.</p>':''}
 ${qaScope!=='manual'?`${qaComparison(x)}<p><strong>Warum dieser Hinweis?</strong> ${esc(x.model.evidence||'Kein eindeutiger Nachweis.')} ${x.pattern?'Ähnliche Buchungen haben unterschiedliche Kategorien.':''}</p><p class="quiet">Evidenz: ${esc(x.model.confidence||'unbekannt')} · Kein Nachweis für einen Fehler.</p>`:''}
 ${x.counterpart?`<p>Vorgeschlagene Gegenbuchung: #${x.counterpart.id}, ${date(x.counterpart.day)}, ${esc(x.counterpart.account)} · ${esc(x.counterpart.party)} · ${money(x.counterpart.cents)}.</p>`:''}
 ${x.adopt.includes('tax')?`<p>Bei Übernahme wird der volle Betrag (${money(Math.abs(x.cents))}) markiert. Das ist kein Nachweis der Absetzbarkeit. Einen Teilbetrag kannst du unter „Selbst ändern“ eintragen.</p>`:''}
 ${x.expense_delta?`<p>Bei Übernahme ändern sich die Haushaltsausgaben der Auswahl um <strong>${money(rows.reduce((sum,a)=>sum+(a.expense_delta||0),0))}</strong>.</p>`:''}
 ${group.length>1?`<fieldset class="qa-members"><legend>${rows.length} von ${group.length} ausgewählt</legend>${group.map(a=>`<label class="check"><input type="checkbox" data-qa-member="${a.id}" ${qaExcluded.has(a.id)?'':'checked'}> ${date(a.day)} · #${a.id} · ${money(a.cents)} · ${esc(a.memo)}</label>`).join('')}</fieldset>`:''}
 ${qaScope==='pre'&&!qaEdit?qaPreForm(first):''}
 ${qaActionButtons(first,rows)}${qaScope==='second'&&!x.adopt.length?'<p class="quiet">Kein direkt übernehmbarer Vorschlag. Du kannst die Buchung selbst prüfen oder zurückstellen.</p>':''}
 ${(qaEdit||qaScope==='manual')&&rows.length?qaEditor(first,rows):''}</article>`;
}
function qaPreForm(x){
 if(!x.editable.includes('category'))return '<p>Beziehung oder Importfall zuerst über die sichere Detailbearbeitung klären.</p>';
 const categories=state.categories.filter(c=>categoryFits(c,x.cents));
 const use=(id,k,allowed)=>allowed.includes(x.model[k])?`<button type="button" data-qa="pre-field" data-target="${id}" data-value="${esc(x.model[k])}">Vorschlag für ${qualityFields[k]} einsetzen</button>`:'';
 const natural=x.cents<0?'Ausgabe':'Einnahme';
 return `<form id="qaPreFinalize" class="qa-editor"><h3>Deine Zuordnung</h3>
 <label>Transaktionsart<select id="qaPreArt" required><option value="">Bitte wählen</option>${opt(natural,natural,'')}</select></label>${use('qaPreArt','art',[natural])}
 <label>Kategorie<select id="qaPreCategory" required><option value="">Bitte wählen</option><option value="__none__">Nicht eindeutig – ohne Kategorie abschließen</option>${categories.map(c=>opt(c,c,'')).join('')}</select></label>${use('qaPreCategory','category',categories)}
 ${x.cents<0?`${select('qaPreCost','Kostenart',state.costs,'','Offen lassen')}${use('qaPreCost','cost',state.costs.filter(v=>v!=='Unklar'))}
 ${select('qaPreTax','Steuerhinweis (ganzer Betrag)',state.tax,'','Keine Änderung')}${use('qaPreTax','tax',state.tax)}`:''}
 ${x.model.recurring==='Hinweis'?'<p class="quiet">Wiederkehrende Zahlung kannst du unter „Eigene Entscheidung eingeben“ separat beurteilen.</p>':''}
 <div><button id="qaFinishPre" class="accent">Prüfung abschließen</button></div><p id="qaEditError" role="alert"></p></form>`;
}
function qaEditor(x,rows){
 const fields=x.editable.filter(k=>(rows.length===1||k==='category')&&(qaScope!=='pre'||['art','recurring','tax','cost'].includes(k)));
 if(!fields.length)return `<p>Diese Buchung ist geschützt. Beziehungen und Importfälle bitte <a href="/assistant?booking=${x.id}">im Finanzassistenten</a> klären.</p>`;
 const field=fields.find(k=>x.diff.includes(k))||fields[0];
 return `<form id="qaEdit" class="qa-editor"><h3>Selbst ändern${rows.length>1?` · ${rows.length} Buchungen`:''}</h3>${fields.length>1?`<label>Was möchtest du ändern?<select id="qaEditField">${fields.map(k=>opt(k,qualityFields[k],field)).join('')}</select></label>`:`<input id="qaEditField" type="hidden" value="${field}">`}<div id="qaEditorFields">${qaEditFields(x,field)}</div><div class="controls"><button class="accent" id="qaSaveEdit">${rows.length} ${rows.length===1?'Buchung':'Buchungen'} speichern</button><button type="button" data-qa="cancel-edit">Abbrechen</button></div><p id="qaEditError" role="alert"></p></form>`;
}
function qaEditFields(x,field){
 const t=tx.get(x.id), categoryList=state.categories.filter(c=>categoryFits(c,x.cents));
 if(field==='category')return select('qaValue','Kategorie',categoryList,x.current.category,'Ohne Kategorie');
 if(field==='cost')return select('qaValue','Kostenart',state.costs,x.current.cost,'Keine Festlegung');
 if(field==='tax')return `${select('qaValue','Steuergruppe',state.tax,x.current.tax,'Kein Steuerkennzeichen')}<label>Teilbetrag in €<input id="qaTaxAmount" type="number" min="0.01" max="${Math.abs(x.cents)/100}" step="0.01" value="${(t?.tax_cents||Math.abs(x.cents))/100}"></label><label>Notiz<input id="qaTaxNote" maxlength="1000" value="${esc(t?.tax_note)}"></label>`;
 if(field==='saving')return `<label>Zuordnung<select id="qaValue">${opt('saving','Spar- oder Anlagebewegung',x.current.saving==='Hinweis'?'saving':'normal')}${opt('normal','Haushaltsausgabe',x.current.saving==='Hinweis'?'saving':'normal')}</select></label>${select('qaReplacement','Kategorie bei Haushaltsausgabe',categoryList.filter(c=>c!=='Finanzen / Sparen & Anlage'),'','Ohne Kategorie')}`;
 if(field==='art'){
  if(t?.external_transfer)return '<input id="qaValue" type="hidden" value="normal"><p>Vom eigenen externen Konto zu einer normalen Einnahme/Ausgabe wechseln. Dadurch verändern sich gegebenenfalls die Haushalts- und Vermögenssummen.</p>';
  if(x.current.art==='Umbuchung'&&x.linked)return '<input id="qaValue" type="hidden" value="release"><p>Das bestehende Umbuchungspaar auflösen und beide Buchungen wieder einzeln auswerten.</p>';
  return `<label>Transaktionsart<select id="qaValue" required>${opt('','Bitte wählen','')}${opt('external','Umbuchung auf eigenes externes Konto','')}${x.counterpart?opt('internal','Umbuchung mit vorgeschlagener Gegenbuchung',''):''}</select></label><label>Name des eigenen externen Kontos<input id="qaOwn" maxlength="160" placeholder="z. B. mein Depot"></label><p class="quiet">Andere Paare, Erstattungen oder Stornos bitte <a href="/assistant?booking=${x.id}">im Finanzassistenten</a> bearbeiten.</p>`;
 }
 if(x.series)return `<p>${esc(x.series.name)} · Diese Festlegung gilt für die gesamte Serie (${x.series.count} Buchungen).</p><label>Festlegung<select id="qaSeriesField"><option value="kind">Vertragsart</option><option value="status">Serienstatus</option></select></label><div id="qaSeriesValue">${select('qaValue','Vertragsart',state.series_kinds,x.series.kind,'Automatisch')}</div>`;
 return `<label>Name der Zahlungsserie<input id="qaSeriesName" maxlength="120" required value="${esc(x.party)}"></label>${select('qaValue','Vertragsart',state.series_kinds,'Sonstige wiederkehrende Zahlung')}${select('qaCadence','Rhythmus',['Unbekannt','Wöchentlich','Monatlich','Quartalsweise','Halbjährlich','Jährlich'],'Unbekannt')}`;
}
function qaRows(){
 const r=qa.report, query=norm(qaQuery);
 const base=[...r.items,...(r.resolved||[]).map(x=>({...x,disposition:x.action,resolved:true}))];
 const byId=new Map(base.map(x=>[x.id,x]));
 const catalog=['checked','limits'].includes(qaFilter);
 const rows=catalog?Object.entries(r.catalog||{}).filter(([,p])=>qaFilter!=='limits'||p.limit).map(([i,p])=>{
  const t=tx.get(+i), item=byId.get(+i);return {...t,...item,id:+i,model:p,current:item?.current||r.reference?.[i]||{},diff:qaFilter==='limits'?['art']:['art','category'],catalog:true,limit:p.limit};
 }):base;
 const filtered=rows.filter(x=>(catalog||qaFilter==='all'&&x.disposition!=='decline'||qaFilter==='pending'&&['open','later'].includes(x.disposition)||qaFilter==='done'&&['keep','adopt','edit'].includes(x.disposition)||x.disposition===qaFilter)&&(!query||norm(`${x.party||''} ${x.memo||''} #${x.id}`).includes(query)));
 if(qaSort==='amount')filtered.sort((a,b)=>Math.abs(b.cents)-Math.abs(a.cents));
 if(qaSort==='date')filtered.sort((a,b)=>b.day.localeCompare(a.day)||b.id-a.id);
 return filtered;
}
function qaList(){
 return `<div class="controls"><label>Suche<input id="qaQuery" type="search" value="${esc(qaQuery)}" placeholder="Gegenpartei, Buchungstext, #ID"></label><label>Ansicht<select id="qaFilter">${[['all','Alle Hinweise'],['pending','Offene Aufgaben'],['open','Offen (ohne zurückgestellte)'],['later','Für später'],['done','Erledigt'],...(qaScope==='second'?[['checked','KI-geprüfte Buchungen'],['limits','Nicht eindeutig beurteilbar']]:[])].map(([k,v])=>opt(k,v,qaFilter)).join('')}</select></label><label>Sortieren<select id="qaSort">${[['recommended','Empfohlen'],['date','Neueste zuerst'],['amount','Höchster Betrag']].map(([k,v])=>opt(k,v,qaSort)).join('')}</select></label><button data-qa="guided">Schritt für Schritt</button></div><div id="qaList"></div>`;
}
function qaListRender(){
 const list=qaRows(), pages=Math.max(1,Math.ceil(list.length/25));qaPage=Math.min(qaPage,pages-1);
 const catalog=['checked','limits'].includes(qaFilter);
 const rows=list.slice(qaPage*25,(qaPage+1)*25);
 const details=(x,values)=>x.diff.map(k=>`${esc(qualityFields[k])}: ${esc(values[k]||'–')}`).join('<br>');
 const second=qaScope==='second';
 $('qaList').innerHTML=`${qaFilter==='limits'?'<p>Die Originaldaten reichen hier nicht für eine unabhängige Entscheidung. Das sind keine Korrekturvorschläge.</p>':''}${second&&!catalog?`<div class="controls"><span>${qaSelection.size} ausgewählt</span><button data-qa="bulk-keep" ${qaSelection.size?'':'disabled'}>Ausgewählte behalten</button><button data-qa="bulk-adopt" ${qaBulkGroup()?'':'disabled'}>KI-Kategorie für Auswahl übernehmen</button></div>`:''}
 ${rows.length?analysisTable([...(second&&!catalog?['Auswahl']:[]),'Buchung',...(second?['Meine Entscheidung']:[]),...(qaScope!=='manual'?['KI-Vorschlag']:[]),'Status / Aktion'],rows.map(x=>{
  const active=['open','later'].includes(x.disposition)&&qaFilter!=='limits';
  return [...(second&&!catalog?[active?`<input type="checkbox" aria-label="Buchung ${x.id} auswählen" data-qa-select="${x.id}" ${qaSelection.has(x.id)?'checked':''}>`:'']:[]),
   `<strong>${esc(x.party||'Buchung')}</strong> · #${x.id}<br>${date(x.day)} · ${money(x.cents)}${x.group?` · ${qaGroup(x).length} vergleichbar`:''}<br><small>${esc(x.memo||'')}</small>`,
   ...(second?[details(x,x.current)]:[]),...(qaScope!=='manual'?[details(x,x.model)]:[]),`${esc(x.limit||qualityLabels[x.disposition]||(x.catalog?x.reviewed?'Kein offener Hinweis':'Noch nicht menschlich geprüft':''))} ${(x.decided_at||x.at)?`<br><small>${esc(new Date(x.decided_at||x.at).toLocaleString('de-DE'))}</small>`:''}${active?` <button data-qa="open" data-id="${x.id}">Prüfen</button>${second?`<button data-qa="inline-keep" data-id="${x.id}">Behalten</button>`:''}`:` <button data-qa="booking" data-id="${x.id}">Buchung</button>`}`];
 })): '<p>Keine Buchungen in dieser Auswahl.</p>'}
 <div class="pager"><span>${list.length} ${catalog||qaScope!=='second'?'Buchungen':'Hinweise'} · Seite ${qaPage+1}/${pages}</span><button data-qa="prev-page" ${qaPage?'':'disabled'}>Zurück</button><button data-qa="next-page" ${qaPage+1<pages?'':'disabled'}>Weiter</button></div>`;
}
function qaBulkGroup(){
 const rows=qa.report.items.filter(x=>qaSelection.has(x.id));
 return rows.length>=1&&rows[0].group&&rows.every(x=>x.group===rows[0].group&&x.disposition===rows[0].disposition);
}
function qaBody(){
 if(!$('qaBody'))return;$('qaBody').innerHTML=qaMode==='guided'?qaCard():qaList();if(qaMode==='list')qaListRender();
}
function qaReset(){qaFocus=null;qaEdit=false;qaExcluded.clear();qaSelection.clear();}
function qaApply(result,decision){
 const r=qa.report, ids=new Set(result.ids.map(Number)), targets=r.items.filter(x=>ids.has(x.id));
 r.resolved||=[];
 for(const x of targets){
  if(result.resolved){
   const current={...x.current};for(const k of x.diff)current[k]=x.model[k];
   r.resolved.push({...x,current,action:result.disposition,at:result.at});
  }else {x.disposition=result.disposition;x.decided_at=result.at;}
 }
 if(result.resolved){r.items=r.items.filter(x=>!ids.has(x.id));if(qaScope!=='second')qa.new_bookings=Math.max(0,qa.new_bookings-targets.length);}
 r.counts={open:r.items.filter(x=>x.disposition==='open').length,later:r.items.filter(x=>x.disposition==='later').length,
  done:r.resolved.length+r.items.filter(x=>['adopt','edit','keep'].includes(x.disposition)).length};
 r.undo=result.event;
}
async function qaSend(decision,rows=[],extra={}){
 if(qaBusy)return;qaBusy=true;++qaSerial;
 const work=$('qaWork');if(work){work.setAttribute('aria-busy','true');work.inert=true;}
 const box=$('qaEditError')||$('qaError');if(box)box.textContent='';
 try{
  const selection=Object.fromEntries(rows.map(x=>[x.id,x.revision]));
  const result=await post('/quality/decision',JSON.stringify({decision,mode:qaScope,run:qa.report.run,selection,...extra}));
  if(['adopt','edit','undo','finalize'].includes(decision))qaLedgerDirty=true;
  qaReset();qaMessage=decision==='decline'?'KI-Vorschlag abgelehnt. Die Buchung bleibt ungeprüft.':['adopt','edit','finalize'].includes(decision)?`${result.changed} ${result.changed===1?'Buchung gespeichert':'Buchungen gespeichert'}.`:decision==='undo'?'Letzte Prüfentscheidung rückgängig gemacht.':`${result.changed} ${result.changed===1?'Hinweis':'Hinweise'} ${decision==='later'?'zurückgestellt':decision==='reopen'?'wieder geöffnet':'erledigt'}.`;
  if(view()!=='quality')return;
  if(decision==='undo'||decision==='edit'||decision==='finalize'||decision==='adopt'&&!result.resolved){await showQuality();return;}
  if(decision==='decline'){await qaSwitch('manual',rows[0]?.id);return;}
  qaApply(result,decision);renderQuality();
 }catch(e){const error=$('qaEditError')||$('qaError');if(error){error.textContent=e.message;if(/aktuell|neu laden|geändert/.test(e.message)){
   const reload=document.createElement('button');reload.type='button';reload.dataset.qa='reload';reload.textContent='Stand neu laden';error.append(' ',reload);
  }}}
 finally{qaBusy=false;if(work){work.inert=false;work.removeAttribute('aria-busy');}if(view()==='quality')qaPoll();}
}
function qaEnter(mode,focus=null){qaReset();qaMode=mode;qaFocus=focus;renderQuality();$('qaWork')?.scrollIntoView({block:'start'});}
async function qaSwitch(scope,focus=null){
 qaReset();if($('qaWork'))$('qaWork').inert=true;qaScope=scope;qaMode='guided';qaFilter='open';qaFocus=focus;qaChooser=false;qaPage=0;await showQuality();
}
function qaLoadModels(){qaChooser=true;renderQuality();}
document.addEventListener('click',async e=>{
 const b=e.target.closest('[data-qa]');if(!b||b.disabled||qaBusy)return;
 const op=b.dataset.qa, id=+b.dataset.id;
 if(op==='ollama-check')return qaCheckOllama();
 if(op==='ollama-start'){
  qaBusy=true;
  try{await post('/quality/ollama/start','{}');await qaCheckOllama();}catch(err){qaError(err.message);}finally{qaBusy=false;}return;
 }
 if(op==='ollama-copy'){
  const code=$(b.dataset.target),msg=$(`${b.dataset.target}Status`);if(!code)return;
  try{await navigator.clipboard.writeText(code.textContent);if(msg)msg.textContent='Kopiert.';}
  catch{const range=document.createRange();range.selectNodeContents(code);getSelection().removeAllRanges();getSelection().addRange(range);if(msg)msg.textContent='Befehl markiert. Mit Strg+C kopieren.';}return;
 }
 if(op==='pre-field'){$(b.dataset.target).value=b.dataset.value;return;}
 if(op==='reload')return showQuality();
 if(op==='models')return qaLoadModels();
 if(op==='booking'){
  if(!qaLedgerDirty)return open(id);
  try{await refreshLedger();qaLedgerDirty=false;open(id);}catch(err){qaError(err.message);}return;
 }
 if(op==='close-models'){qaChooser=false;return renderQuality();}
 if(op==='scope')return qaSwitch(b.dataset.scope);
 if(op==='stat'){qaFilter=b.dataset.filter;qaQuery='';qaPage=0;return qaEnter('list');}
 if(['start','pause','resume'].includes(op)){
  qaBusy=true;try{await post('/quality/job',JSON.stringify({op,scope:qaScope,model:qaModelName||qa.model}));qaChooser=false;qaMessage='';
   if(op==='resume'&&qa.job.scope)qaScope=qa.job.scope;
   await showQuality();}catch(err){qaError(err.message);}finally{qaBusy=false;}return;
 }
 if(op==='guided')return qaEnter('guided');
 if(op==='list'||op==='later-list'){qaFilter=op==='later-list'?'later':'all';qaPage=0;return qaEnter('list');}
 if(op==='open')return qaEnter('guided',id);
 if(op==='prev-page'||op==='next-page'){qaSelection.clear();qaPage+=op==='prev-page'?-1:1;return qaListRender();}
 if(op==='undo')return qaSend('undo',[],{event:qa.report.undo});
 if(op==='inline-keep')return qaSend('keep',qa.report.items.filter(x=>x.id===id));
 if(op.startsWith('bulk-'))return qaSend(op==='bulk-keep'?'keep':'adopt',qa.report.items.filter(x=>qaSelection.has(x.id)),op==='bulk-adopt'?{field:'category'}:{});
 const rows=qaSelected(qaGroup(qaCurrent())), x=rows[0];
 if(op==='edit'||op==='cancel-edit'){qaEdit=op==='edit';qaBody();if(qaEdit)$('qaEditField')?.focus();return;}
 if(!x)return;
 if(op==='adopt')return qaSend('adopt',rows,{field:b.dataset.field,other_revision:x.counterpart?.revision});
 if(['keep','later','reopen','decline'].includes(op))return qaSend(op,rows);
});
document.addEventListener('input',e=>{if(e.target.id==='qaQuery'){qaQuery=e.target.value;qaPage=0;qaSelection.clear();qaListRender();}});
document.addEventListener('change',e=>{
 const el=e.target;
 if(el.id==='qaModel')qaModelName=el.value;
 if(el.dataset.qaMember){const i=+el.dataset.qaMember;if(el.checked)qaExcluded.delete(i);else qaExcluded.add(i);qaBody();document.querySelector(`[data-qa-member="${i}"]`)?.focus();}
 if(el.dataset.qaSelect){const i=+el.dataset.qaSelect;if(el.checked)qaSelection.add(i);else qaSelection.delete(i);qaListRender();document.querySelector(`[data-qa-select="${i}"]`)?.focus();}
 if(el.id==='qaFilter'||el.id==='qaSort'){if(el.id==='qaFilter')qaFilter=el.value;else qaSort=el.value;qaPage=0;qaSelection.clear();qaListRender();}
 if(el.id==='qaEditField')$('qaEditorFields').innerHTML=qaEditFields(qaSelected(qaGroup(qaCurrent()))[0],el.value);
 if(el.id==='qaSeriesField'){const x=qaSelected(qaGroup(qaCurrent()))[0];$('qaSeriesValue').innerHTML=el.value==='status'?select('qaValue','Serienstatus',['Bestätigt','Beendet','Abgelehnt'],x.series.status,'Vorschlag'):select('qaValue','Vertragsart',state.series_kinds,x.series.kind,'Automatisch');}
});
document.addEventListener('submit',e=>{
 if(e.target.id==='qaPreFinalize'){
  e.preventDefault();const x=qaCurrent(), category=$('qaPreCategory').value;
  return qaSend('finalize',[x],{field:'category',value:category==='__none__'?'':category,art:$('qaPreArt').value,
   cost:$('qaPreCost')?.value,tax:$('qaPreTax')?.value});
 }
 if(e.target.id!=='qaEdit')return;e.preventDefault();
 const rows=qaSelected(qaGroup(qaCurrent())), x=rows[0], value=id=>$(id)?.value;
 const field=value('qaEditField');
 return qaSend('edit',rows,{field,value:value('qaValue'),replacement:value('qaReplacement'),own_account:value('qaOwn'),other:x.counterpart?.id,other_revision:x.counterpart?.revision,
  cents:Math.round(Number(value('qaTaxAmount')||0)*100),note:value('qaTaxNote'),name:value('qaSeriesName'),cadence:value('qaCadence'),series_field:value('qaSeriesField')});
});
