'use strict';
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const money = cents => new Intl.NumberFormat('de-DE',{style:'currency',currency:'EUR'}).format(cents/100);
const date = d => d ? d.split('-').reverse().join('.') : '–';
const months = ['Jan','Feb','Mär','Apr','Mai','Jun','Jul','Aug','Sep','Okt','Nov','Dez'];
const norm = s => s.toLowerCase().trim().replace(/\s+/g,' ');
const ruleText = t => norm(`${t.party} ${t.memo} ${t.kind}`);
const unc = 'Geprüft – ohne Kategorie';
const unchecked = 'Ungeprüft';
const notApplicable = 'Keine Kategorie nötig';
let state, tx, linked, year, account = '', taxYear, grain = 'month', chartCat = '', page = 0, reviewTab = 'guided', reviewLimit = 30, taxTab = 'confirmed', selected, filters = new URLSearchParams(location.search).get('status')==='reviewed'?{lStatus:'Geprüft'}:{};
let merchantQuery = '';
const headings = {overview:['Übersicht','Eure Geldflüsse im Zeitverlauf.'],analytics:['Analysen','Kategorien, Kostenstruktur, Händler und wiederkehrende Zahlungen.'],ledger:['Buchungen','Alle Kontobewegungen durchsuchen und bearbeiten.'],review:['Prüfen','Offene Zuordnungen klären, ohne Originaldaten zu verändern.'],quality:['Finanzassistent','Neue Buchungen zuordnen oder bestehende Entscheidungen überprüfen.'],tax:['Steuer','Relevante Zahlungen für die Steuererklärung vorbereiten.']};
const view = () => location.hash==='#assistant'?'quality':Object.hasOwn(headings, location.hash.slice(1)) ? location.hash.slice(1) : 'overview';
const opt = (val,label,selected) => `<option value="${esc(val)}"${val==selected?' selected':''}>${esc(label)}</option>`;
const select = (id, label, vals, value, blank) => `<label>${label}<select id="${id}">${blank==null?'':opt('',blank,value)}${vals.map(v=>opt(v,v,value)).join('')}</select></label>`;
const years = () => [...new Set(state.tx.map(t=>t.day.slice(0,4)))].sort().reverse();
const notice = (s, error=false) => { $('notice').textContent=s; $('notice').classList.toggle('error',error); };
async function request(path, options) {
  const res=await fetch(path,options);
  const data=await res.json();
  if (!res.ok) throw Error(data.error || 'Anfrage fehlgeschlagen');
  return data;
}
async function refreshLedger() {
  state=await request('/api/state'); tx=new Map(state.tx.map(t=>[t.id,t])); linked=new Map();
  state.links.forEach(l=>{if(l.kind!=='refund')linked.set(l.a,{...l,other:l.b});linked.set(l.b,{...l,other:l.a});});
  year ??= years()[0] || String(new Date().getFullYear()); taxYear ??= year;
}
async function load() {await refreshLedger();render();}
const post = (path,body,headers={}) => request(path,{method:'POST',headers:{'X-Local-Token':state.token,...headers},body});
async function save(payload, close=true) {
  notice('Wird gespeichert …');
  try {
    await post('/api/action',JSON.stringify(payload));
    if(['batch-apply','manual-series'].includes(payload.op)){batchSelection.clear();batchDraft=null;++batchRevision;if(view()==='ledger')ledgerResults();}
    if(close && $('details').open) $('details').close(); await load(); notice('Gespeichert.');
  }catch(e){
    if(payload.op==='batch-apply')return resetStaleSelection(e.message);
    if($('details').open) $('dialogError').textContent=e.message; else notice(e.message,true);
  }
}
function render() {
  const v=view();
  if(v!=='quality'&&typeof qaLedgerDirty!=='undefined'&&qaLedgerDirty){qaLedgerDirty=false;return load().catch(e=>{qaLedgerDirty=true;notice(e.message,true);});}
  $('title').textContent=headings[v][0]; $('subtitle').textContent=headings[v][1];
  document.querySelectorAll('nav a').forEach(a=>{if(a.dataset.view===v) a.setAttribute('aria-current','page'); else a.removeAttribute('aria-current');});
  $('scope').innerHTML=v==='overview'?select('account','Konto',state.accounts,account,'Beide Konten')+select('year','Zeitraum',years(),year):v==='tax'?select('taxYear','Steuerjahr',years(),taxYear):'';
  if(v==='review'){location.replace('/assistant');return;}
  if(v==='overview'||v==='analytics')return renderFinance(v==='analytics');
  if(v==='quality')return showQuality();
  ({ledger,tax})[v]();
}
function category(t) {
  const l=linked.get(t.id);
  if(t.no_category)return notApplicable;
  if(l?.kind==='refund')return t.category||category(tx.get(l.other));
  return t.category || (t.reviewed?unc:unchecked);
}
const batchSelection=new Set();
let filteredRows=[], visibleRows=[], batchDraft=null, ledgerSort={key:'day',dir:-1};
const multi=(id,label,values,selected)=>`<details class="filter-multi"><summary>${label}${selected?.length?` (${selected.length})`:''}</summary><label><span class="sr-only">${label}</span><select id="${id}" multiple size="6">${values.map(c=>opt(c,c,selected?.includes(c)?c:null)).join('')}</select></label><small>Strg/⌘ für Mehrfachauswahl</small></details>`;
const bookingStatus=t=>t.reviewed?'Geprüft':t.deferred?'Übersprungen':'Offen';
const sorters={day:t=>t.day,party:t=>t.merchant||t.party,account:t=>t.account,type,category,status:bookingStatus,cents:t=>t.cents,absolute:t=>Math.abs(t.cents)};
function sortable(key,label){const active=ledgerSort.key===key;return `<th ${active?`aria-sort="${ledgerSort.dir===1?'ascending':'descending'}"`:''}><button class="text-button" data-sort="${key}">${label}${active?(ledgerSort.dir===1?' ↑':' ↓'):' ↕'}</button></th>`;}
function type(t) {
  if(t.external_transfer)return 'Umbuchung';
  if(t.status==='excluded')return 'Dublette';
  if(linked.get(t.id)?.kind==='transfer') return 'Umbuchung';
  if(linked.get(t.id)?.kind==='reversal') return 'Storno';
  if(linked.get(t.id)?.kind==='refund' && t.cents>0) return 'Erstattung';
  return t.cents>0?'Einnahme':t.cents<0?'Ausgabe':'Neutral';
}
function flows(t) {
  const k=type(t);
  return [k==='Einnahme'?t.cents:0,k==='Ausgabe'||k==='Erstattung'?-t.cents:0];
}
function totals(rows) {
  return rows.reduce(([i,o],t)=>{const [a,b]=flows(t);return [i+a,o+b];},[0,0]);
}
function coverage(y,m) {
  const month=String(m+1).padStart(2,'0'), count=new Date(Number(y),m+1,0).getDate();
  const accounts=account?[account]:state.accounts;
  return accounts.length>0 && accounts.every(a=>Array.from({length:count},(_,i)=>`${y}-${month}-${String(i+1).padStart(2,'0')}`).every(d=>state.periods.some(p=>p.account===a && p.start && d>=p.start && d<=p.end)));
}
function overview() {
  const active=state.tx.filter(t=>t.status==='active'&&(!account||t.account===account));
  const rows=active.filter(t=>t.day.startsWith(year+'-'));
  const prior=String(Number(year)-1), prev=active.filter(t=>t.day.startsWith(prior+'-'));
  const [income,expense]=totals(rows);
  const cov=months.map((_,m)=>coverage(year,m));
  const comparable=months.map((_,m)=>cov[m]&&coverage(prior,m));
  const comparableCount=comparable.filter(Boolean).length;
  const comparableRows=list=>list.filter(t=>comparable[Number(t.day.slice(5,7))-1]);
  const [ci,ce]=totals(comparableRows(rows)), [pi,pe]=totals(comparableRows(prev));
  const pending=state.tx.filter(t=>t.status==='pending'&&t.day.startsWith(year+'-')&&(!account||t.account===account)).length;
  const sumCat=new Map();
  rows.forEach(t=>{const [,o]=flows(t);if(o)sumCat.set(category(t),(sumCat.get(category(t))||0)+o);});
  const categories=[...sumCat].sort((a,b)=>Math.abs(b[1])-Math.abs(a[1]));
  const top=categories.slice(0,8), biggest=Math.max(1,...top.map(([,v])=>Math.abs(v)));
  const card=(title,value,current,before,cl)=>`<article class="metric ${cl}"><span>${title}</span><strong>${money(value)}</strong><small>${comparableCount===12?'Vorjahr: '+money(before):comparableCount?`${comparableCount} vergleichbare Monate: ${money(current)} vs. ${money(before)} im Vorjahr`:'Vorjahr: keine vergleichbaren Monate'}</small></article>`;
  const chartRows=chartCat?active.filter(t=>category(t)===chartCat):active;
  const data=grain==='year'?[...new Set([...years(),year,prior])].sort().map(y=>({key:y,label:y,complete:months.every((_,m)=>coverage(y,m)),v:totals(chartRows.filter(t=>t.day.startsWith(y+'-')))})):
    months.map((label,m)=>{const key=`${year}-${String(m+1).padStart(2,'0')}`;return {key,label,complete:cov[m],v:totals(chartRows.filter(t=>t.day.startsWith(key)))};});
  $('content').innerHTML=`${!cov.every(Boolean)||pending?`<div class="warning">${!cov.every(Boolean)?'Nicht für alle Monate ist die Datenabdeckung belegt. Summen basieren auf erfassten Buchungen. ':''}${pending?`${pending} offene Importfälle sind nicht mitgezählt.`:''}</div>`:''}
    <div class="metrics">${card('Einnahmen',income,ci,pi,'income')}${card('Nettoausgaben',expense,ce,pe,'expense')}${card('Überschuss / Fehlbetrag',income-expense,ci-ce,pi-pe,'balance')}</div>
    <section class="panel"><div class="section-head"><div><h2>Geldfluss im Zeitverlauf</h2><p><span class="legend green"></span> Einnahmen &nbsp; <span class="legend orange"></span> Nettoausgaben &nbsp; * Abdeckung nicht belegt</p></div><div class="controls">${select('grain','Intervall',['month','year'],grain).replace('>month<','>Monate<').replace('>year<','>Jahre<')}${select('chartCat','Kategorie',[...state.categories,unchecked,unc],chartCat,'Alle Kategorien')}</div></div>${chart(data)}</section>
    <section class="panel"><div class="section-head"><div><h2>Ausgaben nach Kategorie</h2><p>Netto inklusive zugeordneter Erstattungen · ${esc(year)}</p></div><button data-drill="${esc(year)}" data-drill-all="1">Alle Buchungen →</button></div><div class="breakdown">${top.map(([k,v])=>`<button class="break-row" data-drill="${esc(year)}" data-cat="${esc(k)}"><span>${esc(k)}</span><progress value="${Math.abs(v)}" max="${biggest}"></progress><strong>${money(v)}</strong></button>`).join('')||'<p>Keine kategorisierten Geldflüsse.</p>'}</div></section>`;
}
function chart(data) {
  const w=920,h=250, x0=34, step=(w-x0-12)/data.length;
  const values=data.flatMap(d=>d.v), hi=Math.max(1,...values), lo=Math.min(0,...values);
  const Y=v=>12+(hi-v)/(hi-lo)*(h-56), zero=Y(0), bar=Math.min(23,step/3);
  return `<svg class="chart" viewBox="0 0 ${w} ${h}" aria-label="Einnahmen und Nettoausgaben nach Zeitraum"><line x1="${x0}" x2="${w-12}" y1="${zero}" y2="${zero}" class="axis"/>${data.map((d,i)=>{const x=x0+i*step+step/2;
    return `<g tabindex="0" role="button" data-drill="${esc(d.key)}" data-cat="${esc(chartCat)}" aria-label="${esc(d.label)}: ${money(d.v[0])} Einnahmen, ${money(d.v[1])} Nettoausgaben${d.complete?'':', Abdeckung nicht belegt'}"><title>${esc(d.key)} · ${money(d.v[0])} / ${money(d.v[1])}</title><rect class="hit" x="${x-step/2}" y="0" width="${step}" height="${h}"/>${d.v.map((v,j)=>`<rect class="${j?'orange':'green'}" x="${x+(j?2:-bar-2)}" y="${Math.min(Y(v),zero)}" width="${bar}" height="${Math.abs(Y(v)-zero)}" rx="3"/>`).join('')}<text x="${x}" y="${h-12}" text-anchor="middle">${esc(d.label)}${d.complete?'':'*'}</text></g>`;}).join('')}</svg>`;
}
function row(t, selectable=false) {
  if(selectable==='ledger')return `<tr><td><input type="checkbox" data-booking-select="${t.id}" aria-label="Buchung ${t.id} auswählen" ${batchSelection.has(t.id)?'checked':''}></td><td>${date(t.day)}</td><td><button class="text-button" data-open="${t.id}">${esc(t.party||t.kind||'Buchung')} <small>#${t.id}</small></button><span class="memo">${esc(t.memo)}</span></td><td>${esc(t.account)}</td><td>${esc(type(t))}${t.external_transfer?' · eigenes externes Konto':''}</td><td>${t.no_category?'—':esc(t.category||'—')}${t.cost?`<span class="memo">${esc(t.cost)} · ${esc(t.cost_source)}</span>`:''}${!t.reviewed&&t.proposal_category?`<span class="memo">Vorschlag: ${esc(t.proposal_category)}</span>`:''}</td><td>${esc(t.reviewed?'Geprüft':t.deferred?'Übersprungen':'Offen')}${t.status==='pending'?' · Importfall':''}</td><td class="amount">${money(t.cents)}</td></tr>`;
  return `<tr>${selectable?`<td><input type="checkbox" name="include" value="${t.id}" aria-label="Buchung ${t.id} übernehmen" checked></td>`:''}<td>${date(t.day)}</td><td><button class="text-button" data-open="${t.id}">${esc(t.party || t.kind || 'Buchung')} <small>#${t.id}</small></button><span class="memo">${esc(t.memo)}</span></td><td>${esc(t.account)}</td><td><span class="pill">${esc(t.no_category?type(t):category(t))}</span>${t.status==='excluded'?' <span class="pill">Ausgeschlossene Dublette</span>':t.status==='pending'?' <span class="pill warn">Importfall</span>':type(t)==='Erstattung'?' <span class="pill">Erstattung</span>':''}${!t.reviewed&&t.proposal_category?` <span class="pill">Vorschlag: ${esc(t.proposal_category)}</span>`:''}</td><td class="amount ${t.cents>0?'positive':''}">${money(t.cents)}</td></tr>`;
}
const table = (rows, selectable=false) => `<div class="table-wrap"><table><thead><tr>${selectable?'<th>Übernehmen</th>':''}${selectable==='ledger'?`${sortable('day','Datum')}${sortable('party','Händler / Buchung')}${sortable('account','Konto')}${sortable('type','Transaktionsart')}${sortable('category','Kategorie')}${sortable('status','Prüfstatus')}${sortable('cents','Betrag')}`:'<th>Datum</th><th>Buchung</th><th>Konto</th><th>Kategorie / Typ</th><th class="amount">Betrag</th>'}</tr></thead><tbody>${rows.map(t=>row(t,selectable)).join('')||'<tr><td colspan="5">Keine passenden Buchungen.</td></tr>'}</tbody></table></div>`;
function ledger() {
  const f=filters;
  $('content').innerHTML=`<section class="panel"><div class="controls ledger-controls"><label>Suche<input id="q" type="search" value="${esc(f.q)}" placeholder="Name, Verwendungszweck, Betrag, #ID"></label>${multi('lAccounts','Konten',state.accounts,f.lAccounts||(f.lAccount?[f.lAccount]:[]))}${multi('lCats','Kategorien',[...state.categories,unchecked,unc],f.lCats||(f.lCat?[f.lCat]:[]))}${select('lMerchant','Händler / Gegenpartei',[...new Set(state.tx.map(t=>t.merchant))].sort((a,b)=>a.localeCompare(b,'de')),f.lMerchant,'Alle')}${select('lCost','Kostenart',state.costs,f.lCost,'Alle')}<label>Min. Betrag (€)<input id="lMin" type="number" min="0" step="0.01" value="${esc(f.lMin)}"></label><label>Max. Betrag (€)<input id="lMax" type="number" min="0" step="0.01" value="${esc(f.lMax)}"></label>${select('lType','Typ',['Geldfluss','Einnahme','Ausgabe','Umbuchung','Storno','Erstattung','Importfall','Dublette'],f.lType,'Alle')}${select('lStatus','Prüfstatus',['Geprüft','Offen','Übersprungen'],f.lStatus,'Alle')}<label>Von<input type="date" id="from" value="${esc(f.from)}"></label><label>Bis<input type="date" id="to" value="${esc(f.to)}"></label><button data-do="clear">Zurücksetzen</button><button data-sort="absolute">Absolutbetrag ${ledgerSort.key==='absolute'?(ledgerSort.dir===1?'↑':'↓'):''}</button><button data-do="ledger-export">Gefilterte Buchungen als CSV</button><button data-trash="history">Papierkorb &amp; Importe</button></div><div id="ledgerSummary"></div><div class="controls selection-bar"><label class="check"><input type="checkbox" id="visibleSelect"> Alle sichtbaren auswählen / abwählen</label><span id="batchCount" aria-live="polite"></span><button data-do="batch-filtered">Alle gefilterten Treffer auswählen</button><button data-do="batch-clear">Auswahl leeren</button><button class="accent" data-do="batch-open">Auswahl bearbeiten</button><button data-trash="selected">Auswahl in den Papierkorb</button><button data-do="manual-series">Zahlungsserie anlegen</button><button data-do="batch-undo" ${state.canUndo?'':'disabled'}>Letzte Prüfänderung rückgängig</button></div><div id="ledgerResults"></div></section>
    <section class="panel"><details><summary>Kategorien und Regeln verwalten</summary><p>Unterkategorien als „Oberkategorie / Unterkategorie“ anlegen. Neuere Regeln haben Vorrang. Das Löschen einer Regel ändert vorhandene Buchungen nicht.</p><form id="categoryForm" class="controls"><label>Neue Kategorie<input name="name" required maxlength="100"></label><button>Hinzufügen</button></form><ul>${state.rules.map(r=>`<li>${esc(r.query)} → ${esc(r.category)} <button data-delete="${r.id}">Regel löschen</button></li>`).join('')}</ul></details></section>`;
  ledgerResults();
}
function ledgerResults() {
  const f=filters, q=norm(f.q||'');
  const ids=f.lIds?new Set(f.lIds):null;
  const flowsMatch=t=>!f.lFlow||(f.lFlow==='saving'?t.flow_kind==='saving'&&t.status==='active':f.lFlow==='income'?!!financeFlows(t)[0]:f.lFlow==='expense'?!!financeFlows(t)[1]:financeFlows(t).slice(0,2).some(Boolean));
  const rows=state.tx.filter(t=>(!ids||ids.has(t.id))&&flowsMatch(t)&&(!f.lAccounts?.length||f.lAccounts.includes(t.account))&&(!f.lCats?.length||f.lCats.includes(category(t)))&&(!f.lCost||t.cost===f.lCost)&&(!f.lMerchant||t.merchant===f.lMerchant)&&(!f.lMin||Math.abs(t.cents)>=Math.round(+f.lMin*100))&&(!f.lMax||Math.abs(t.cents)<=Math.round(+f.lMax*100))&&(!f.lStatus||f.lStatus===(t.reviewed?'Geprüft':t.deferred?'Übersprungen':'Offen'))&&(!f.lAccount||t.account===f.lAccount)&&(!f.lCat||category(t)===f.lCat)&&(!f.lType||(f.lType==='Importfall'?t.status==='pending':f.lType==='Geldfluss'?t.status==='active'&&!['Umbuchung','Storno','Neutral'].includes(type(t)):type(t)===f.lType))&&(!f.from||t.day>=f.from)&&(!f.to||t.day<=f.to)&&(!q||norm(`${ruleText(t)} ${t.refs} ${t.day} ${money(t.cents)} #${t.id}`).includes(q)));
  const key=sorters[ledgerSort.key], dir=ledgerSort.dir;
  rows.sort((a,b)=>{const x=key(a),y=key(b);return dir*(typeof x==='number'?x-y:String(x).localeCompare(String(y),'de',{numeric:true}))||b.id-a.id;});
  const sums=rollup(rows), transfers=transferSummary(rows).volume;
  const open=rows.filter(t=>!t.reviewed).length;
  $('ledgerSummary').innerHTML=`<p><strong>${rows.length} Treffer</strong> · Einnahmen ${money(sums[0])} · Haushaltsausgaben nach Erstattungen ${money(sums[1])} · Sparen & Anlage ${money(sums[2])} · Umbuchungsvolumen ${money(transfers)}${open?` · ${open} ungeprüft (vorläufig)`:''}${f.lFlow||ids?' · Analysefilter aktiv':''}</p>`;
  document.querySelector('[data-do=ledger-export]').disabled=!rows.length;
  const size=40, pages=Math.max(1,Math.ceil(rows.length/size));page=Math.min(page,pages-1);
  const matches=new Set(rows.map(t=>t.id));
  for(const id of batchSelection)if(!matches.has(id))batchSelection.delete(id);
  filteredRows=rows; visibleRows=rows.slice(page*size,(page+1)*size);
  $('ledgerResults').innerHTML=table(visibleRows,'ledger')+`<div class="pager"><span>${rows.length} Buchungen · Seite ${page+1} / ${pages}</span><button data-page="-1" ${page===0?'disabled':''}>← Zurück</button><button data-page="1" ${page+1>=pages?'disabled':''}>Weiter →</button></div>`;
  updateBatchSelection();
}
function updateBatchSelection(){
  const master=$('visibleSelect');if(!master)return;
  const n=visibleRows.filter(t=>batchSelection.has(t.id)).length;
  master.checked=!!n&&n===visibleRows.length;master.indeterminate=n>0&&!master.checked;master.disabled=!visibleRows.length;
  $('batchCount').textContent=`${batchSelection.size} ausgewählt · ${n} auf dieser Seite`;
  document.querySelector('[data-do=batch-open]').disabled=!batchSelection.size;
  document.querySelector('[data-trash=selected]').disabled=!batchSelection.size;
  document.querySelector('[data-do=manual-series]').disabled=!batchSelection.size;
  document.querySelector('[data-do=batch-filtered]').disabled=!filteredRows.length;
}
function batchDialog(field='category',target=''){
  $('details').innerHTML=`<div class="section-head"><h2>${batchSelection.size} ausgewählte Buchungen bearbeiten</h2><button data-do="close">Schließen</button></div><form id="batchSetup" class="controls"><label>Feld<select id="batchField"><option value="category">Kategorie</option><option value="tax">Steuerkennzeichen</option><option value="type">Transaktionsart</option><option value="cost">Kostenart</option></select></label><div id="batchValue"></div></form><div id="batchPreview" aria-live="polite"></div><form id="batchApply"><button class="accent" disabled>0 Buchungen ändern</button></form><p id="dialogError" role="alert"></p>`;
  $('batchField').value=field;batchOptions();
  if(target){$('batchTarget').value=target;invalidateBatch();}
  if(!$('details').open)$('details').showModal();
}
const transferTargets={'external-transfer':'Umbuchung · eigenes externes Konto','normal':'Normale Einnahme / Ausgabe wiederherstellen'};
function batchOptions(){
  const field=$('batchField').value;
  const paired=new Set(state.links.flatMap(p=>[p.a,p.b]));
  const eligible=[...batchSelection].map(i=>tx.get(i)).filter(t=>t?.status==='active'&&!t.no_category&&!paired.has(t.id));
  const allowed=state.categories.filter(c=>eligible.length&&eligible.every(t=>categoryFits(c,t.cents)));
  $('batchValue').innerHTML=field==='type'?`<label>Neue Transaktionsart<select id="batchTarget">${Object.entries(transferTargets).map(([key,label])=>opt(key,label)).join('')}</select></label><label id="batchOwnLabel">Eigenes, nicht importiertes Konto<input id="batchOwn" maxlength="160" required></label>`:select('batchTarget','Neuer Wert',field==='tax'?state.tax:field==='cost'?state.costs:allowed,'',field==='tax'?'Steuerkennzeichen entfernen':field==='cost'?'Wieder Vorschlag verwenden':'Ohne Kategorie');
  if(field==='category'){
    $('batchTarget').insertAdjacentHTML('afterbegin','<option value="__choose">Kategorie auswählen</option>');$('batchTarget').value='__choose';
    if(!allowed.length)$('batchValue').insertAdjacentHTML('beforeend','<small>Für eine gemeinsame Kategorie nur Einnahmen oder nur Ausgaben auswählen.</small>');
  }
  invalidateBatch();
}
let batchRevision=0;
function invalidateBatch(){
  if($('batchOwn')){const needed=$('batchTarget').value==='external-transfer';$('batchOwnLabel').hidden=!needed;$('batchOwn').required=needed;}
  batchDraft=null;const revision=++batchRevision;
  const submit=$('batchApply').querySelector('button');submit.disabled=true;submit.textContent='0 Buchungen ändern';
  previewBatch(revision);
}
async function previewBatch(revision){
  const area=$('batchPreview'), button=$('batchApply').querySelector('button');
  const current=()=>revision===batchRevision&&area.isConnected;
  area.textContent='Auswahl wird geprüft …';
  const field=$('batchField').value,value=$('batchTarget').value,ids=[...batchSelection],own_account=$('batchOwn')?.value||'';
  const versions=Object.fromEntries(ids.map(i=>[i,tx.get(i)?.batch_version]));
  if(value==='__choose'){$('batchPreview').textContent='Bitte eine Kategorie oder „Ohne Kategorie“ auswählen.';return;}
  if(field==='type'&&value==='external-transfer'&&(!own_account.trim()||own_account.trim().length>160)){area.textContent='Gib den Namen deines eigenen, nicht importierten Kontos ein.';return;}
  try{
    const p=await post('/api/action',JSON.stringify({op:'batch-preview',ids,field,value,own_account,versions}));
    if(!current())return;
    batchDraft={op:'batch-apply',ids,confirmed_ids:p.eligible,field,value,own_account,versions,token:p.token};
    const n=p.eligible.length;
    area.innerHTML=`<h3>${n} von ${ids.length} Buchungen geeignet</h3><p>Bisher: ${Object.entries(p.before).map(([k,count])=>`${count} × ${esc(k)}`).join(' · ')||'–'}</p><p>Neu: ${esc(field==='type'?transferTargets[value]:value||(field==='tax'?'Ohne Steuerkennzeichen':field==='cost'?'Vorschlag verwenden':'Ohne Kategorie'))}${field==='tax'&&value?' · voller Buchungsbetrag je Buchung; bisherige Teilbeträge und Notizen werden ersetzt':''}</p>${field==='type'?`<p>Änderung: Einnahmen ${money(p.delta[0])} · Nettoausgaben ${money(p.delta[1])}.</p><p>${value==='external-transfer'?`Mit dem Klick bestätigst du <strong>${esc(own_account.trim())}</strong> als eigenes, nicht importiertes Konto. Keine Gegenbuchung wird erzeugt.`:'Frühere Kategorien werden wieder wirksam, soweit vorhanden.'}</p>`:p.delta.some(Boolean)?`<p>Änderung der Haushaltsrechnung: Einnahmen ${money(p.delta[0])} · Ausgaben ${money(p.delta[1])}.</p>`:'<p>Finanzsummen bleiben unverändert.</p>'}${p.open&&['type','category'].includes(field)?`<p>Mit der Änderung bestätigst du ${p.open} offene Buchungen als geprüft.</p>`:''}${batchExcluded(p.skipped)}`;
    button.textContent=field==='category'?`${n} ${n===1?'Kategorie':'Kategorien'} ändern`:field==='tax'?`${n} Steuerkennzeichen ändern`:field==='cost'?`${n} Kostenarten ändern`:value==='external-transfer'?`${n} ${n===1?'Umbuchung':'Umbuchungen'} bestätigen`:`${n} Buchungen wieder als Einnahme / Ausgabe zählen`;
    button.disabled=!n;
  }catch(e){if(current()){if(e.message.includes('Auswahl hat sich geändert'))return resetStaleSelection(e.message);area.textContent=e.message;}}
}
async function resetStaleSelection(message){
  batchSelection.clear();batchDraft=null;++batchRevision;if($('details').open)$('details').close();
  if(view()==='ledger')ledgerResults();
  try{await load();}catch(e){message+=' '+e.message;}
  notice(message,true);
}
function batchExcluded(ids){return ids.length?`<details><summary>${ids.length} ausgeschlossen · bleiben unverändert</summary>${table(ids.map(i=>tx.get(i)).filter(Boolean))}</details>`:'';}
function review() {
  const groups={duplicate:state.tx.filter(t=>t.status==='pending'),transfer:state.transfers,refund:state.refunds,category:state.tx.filter(t=>t.status==='active'&&!t.category&&type(t)!=='Umbuchung'&&type(t)!=='Erstattung')};
  groups.series=state.transfer_series;
  groups.merchants=state.category_groups;
  const covered=new Set(state.transfer_series.flat().map(p=>`${p.a}:${p.b}`));
  const individual=groups.transfer.filter(p=>!covered.has(`${p.a}:${p.b}`));
  const ls=reviewTab==='merchants' ? groups.merchants.filter(g=>norm(tx.get(g.ids[0]).party).includes(norm(merchantQuery))) : groups[reviewTab];
  $('content').innerHTML=`<section class="panel"><div class="tabs">${Object.entries({guided:'Geführt prüfen',duplicate:'Importfälle',series:'Umbuchungsserien',transfer:'Umbuchungen',refund:'Erstattungen',merchants:'Sammelkorrektur',category:'Einzelne Kategorien'}).map(([k,label])=>`<button data-review="${k}" aria-pressed="${k===reviewTab}">${label} <span>${groups[k]?.length??''}</span></button>`).join('')}</div>${reviewTab==='merchants'?`<form id="merchantSearch" class="controls"><label>Gegenpartei suchen<input name="party" type="search" value="${esc(merchantQuery)}"></label><button>Suchen</button></form>`:''}${reviewTab==='guided'?guided(groups,individual):!ls.length?'<p>Keine passenden offenen Fälle.</p>':reviewTab==='category'?table(ls.slice(0,reviewLimit)):reviewTab==='series'?seriesCards(ls):reviewTab==='merchants'?merchantCards(ls):ls.slice(0,reviewLimit).map(r=>{
    const duplicate=reviewTab==='duplicate';
    const rows=duplicate?[r,...state.tx.filter(t=>t.status==='active'&&t.account===r.account&&t.day===r.day&&t.cents===r.cents)]:[tx.get(r.a),tx.get(r.b)];
    return `<article class="case">${table(rows)}<div class="case-actions">${duplicate?`<button data-duplicate="${r.id}" data-keep="0">Als Dublette verwerfen</button><button class="accent" data-duplicate="${r.id}" data-keep="1">Eigenständige Buchung</button>`:`<button data-link="no-${reviewTab}" data-a="${r.a}" data-b="${r.b}">Ablehnen</button><button class="accent" data-link="${reviewTab}" data-a="${r.a}" data-b="${r.b}">Bestätigen</button>`}</div></article>`;}).join('')}${ls?.length>reviewLimit?'<button data-do="more">Weitere anzeigen</button>':''}</section>`;
  groupSelection.init($('content'));
}
function guided(groups,individual) {
  const stage=groups.duplicate.length?'duplicate':groups.series.length?'series':individual.length?'transfer':state.suggestions.length?'suggestions':'merchants';
  const shortcut=(key,n,label)=>`<button data-review="${key}">${n} ${label}</button>`;
  return `<p>Der lokale Scan berücksichtigt alle importierten Buchungen und deine bisherigen Entscheidungen. Er sortiert offene Fälle vor, ändert aber nichts ohne Bestätigung.</p><div class="tabs">${shortcut('duplicate',groups.duplicate.length,'Importfälle')}${shortcut('series',groups.series.length,'Serien')}${shortcut('transfer',individual.length,'weitere Umbuchungskandidaten')}${shortcut('merchants',groups.merchants.length,'Händlergruppen')}</div>
  <h2>Als Nächstes</h2>${stage==='duplicate'?`<p>Klär zuerst mögliche Dubletten: Sie beeinflussen, welche Gegenbuchungen gefunden werden.</p><button data-review="duplicate" class="accent">Importfälle prüfen →</button>`:
  stage==='series'?seriesCards(groups.series.slice(0,3)):
  stage==='transfer'?`<p>Prüfe zunächst die verbliebenen Einzelkandidaten. Gleiche Beträge allein sind kein Beleg für eine Umbuchung.</p><button data-review="transfer" class="accent">Einzelkandidaten prüfen →</button>${suggestionCards()}`:
  stage==='suggestions'?suggestionCards():`<p>Noch keine eindeutigen Kategorievorschläge aus bestätigten Beispielen. Die größten Händlergruppen sind zuerst einsortiert; bestätige homogene Gruppen, damit der Scan ähnliche offene Buchungen vorschlagen kann.</p><button data-review="merchants" class="accent">Vorsortierte Händlergruppen →</button>`}`;
}
function suggestionCards() {
  return state.suggestions.slice(0,10).map((g,i)=>`<article class="case"><h2>${esc(g.party)} → ${esc(g.category)}</h2><p>${g.examples} jeweils gleich bestätigte Buchungen dieser Gegenpartei mit derselben Betragsrichtung.</p><details><summary>${g.ids.length} vorgeschlagene Buchungen prüfen</summary><form data-suggestion="${i}">${groupSelection.format('zuordnen')}${table(g.ids.map(id=>tx.get(id)),true)}<button class="accent" data-confirm data-singular="Buchung" data-plural="Buchungen">${g.ids.length} ausgewählte Buchungen zuordnen</button></form></details></article>`).join('');
}
function seriesCards(groups) {
  return `<p>Je Serie: gleicher Auftragstext und gleiche Kontorichtung. Gezeigt werden nur Paare mit jeweils genau einem offenen Gegenkandidaten. Nicht gefundene Gegenbuchungen werden nicht automatisch ausgeschlossen.</p>${groups.slice(0,reviewLimit).map((pairs,index)=>{
    const amount=pairs.reduce((sum,p)=>sum+Math.max(tx.get(p.a).cents,tx.get(p.b).cents),0);
    const first=[tx.get(pairs[0].a),tx.get(pairs[0].b)].find(t=>t.cents<0);
    return `<article class="case"><h2>${esc(first.memo)}</h2><p>${pairs.length} vorgeschlagene Paare${pairs.some(p=>p.history>=2)?' · ähnliche Umbuchungen bereits verknüpft':''}</p><details><summary>Paare prüfen und auswählen</summary><form data-series="${index}"><p>Haken entfernen lässt das Paar offen. „Paar ablehnen“ entfernt genau diesen Vorschlag dauerhaft.</p>${groupSelection.format('bestätigen')}${pairs.map((p,i)=>`<div class="case"><div class="section-head"><label class="check"><input type="checkbox" name="include" value="${i}" checked> Paar ${i+1} übernehmen · ${p.gap} Tage Abstand${p.history>=2?` · ${p.history} passende Verknüpfungen`:''}</label><button type="button" data-link="no-transfer" data-a="${p.a}" data-b="${p.b}">Paar ablehnen</button></div>${table([tx.get(p.a),tx.get(p.b)])}</div>`).join('')}<p data-impact>Auswahl · Einnahmen und Nettoausgaben beider Konten sinken jeweils um ${money(amount)}.</p><div class="case-actions"><button class="accent" data-confirm data-singular="Paar" data-plural="Paare">${pairs.length} ausgewählte Paare bestätigen</button></div></form></details></article>`;
  }).join('')}`;
}
function merchantCards(groups) {
  const labeled=state.tx.filter(t=>t.status==='active'&&t.manual&&t.category&&!['Umbuchung','Erstattung'].includes(type(t))).length;
  return `<p><strong>${labeled} bestätigte Kategorien</strong> als Grundlage für den lokalen Modellvergleich.</p><p>Gleiche Gegenpartei und Betragsrichtung. Enthält auch bisher automatisch kategorisierte Buchungen. Manuelle Zuordnungen und bestätigte Umbuchungen bleiben unverändert. Mischgruppen bitte einzeln prüfen.</p>${groups.slice(0,reviewLimit).map((g,index)=>{
    const rows=g.ids.map(id=>tx.get(id));
    const mix=new Map(); rows.forEach(t=>mix.set(category(t),(mix.get(category(t))||0)+1));
    return `<article class="case"><h2>${esc(rows[0].party)}</h2><p>${rows.length} ${g.sign>0?'Gutschriften':'Belastungen'} · ${[...mix].map(([c,n])=>`${n} × ${esc(c)}`).join(' · ')}</p><details><summary>Gruppe prüfen und korrigieren</summary><form data-merchant="${g.ids[0]}"><p>Entferne die Haken bei Buchungen, die nicht zur gewählten Kategorie passen. Sie bleiben unverändert.</p>${groupSelection.format('zuordnen')}${table(rows,true)}<div class="controls">${select(`merchant-${index}`,'Kategorie',state.categories,'','Bitte wählen')}<button class="accent" data-confirm data-singular="Buchung" data-plural="Buchungen">${rows.length} ausgewählte Buchungen zuordnen</button></div></form></details></article>`;
  }).join('')}`;
}
const taxRows = () => state.tx.filter(t=>t.status==='active'&&t.day.startsWith(taxYear+'-')&&t.tax_status===taxTab&&type(t)!=='Umbuchung');
function tax() {
  const rows=taxRows();
  $('content').innerHTML=`<div class="warning">Diese Ansicht sammelt Belege und Hinweise. Sie prüft nicht, ob ein Betrag absetzbar ist. Steuerkennzeichen lassen sich in jeder Buchung bearbeiten.</div><section class="panel"><div class="section-head"><div class="tabs"><button data-tax="confirmed" aria-pressed="${taxTab==='confirmed'}">Bestätigt</button><button data-tax="suggested" aria-pressed="${taxTab==='suggested'}">Vorschläge</button></div><button data-do="tax-export" ${rows.length?'':'disabled'}>↓ CSV exportieren</button></div><p>${rows.length} Posten · markierter Betrag ${money(rows.reduce((s,t)=>s+(t.tax_cents||0),0))}</p>${analysisTable(['Datum','Buchung','Steuergruppe','Notiz','Steuerbetrag'],rows.map(t=>[cell(date(t.day),t.day),`<button class="text-button" data-open="${t.id}">${esc(t.party||t.kind)}</button>`,esc(t.tax_group),esc(t.tax_note),cell(money(t.tax_cents),t.tax_cents)]))}</section>`;
}
function open(id) {
  const t=tx.get(id); if(!t)return; selected=t;
  const link=linked.get(id);
  const allowed=state.categories.filter(c=>categoryFits(c,t.cents));
  const current=t.category||(!t.reviewed?t.proposal_category:'');
  const mismatch=Boolean(t.category&&!allowed.includes(t.category));
  $('details').innerHTML=`<div class="section-head"><div><div class="eyebrow">BUCHUNG #${t.id} · ${esc(t.account)}</div><h2>${esc(t.party || t.kind || 'Buchung')}</h2></div><button data-do="close" aria-label="Schließen">✕</button></div><p><strong>${money(t.cents)}</strong> · ${date(t.day)} · ${esc(type(t))}</p><p class="details-memo">${esc(t.memo)}</p><p class="subtle">${esc(t.kind)}${t.refs?' · '+esc(t.refs):''} · Wertstellung ${date(t.value_day)}</p><div id="dialogError" role="alert"></div>
    ${t.status==='active'&&!link&&(t.external_transfer||!t.no_category)&&t.cents&&(t.external_transfer||type(t)!=='Erstattung')?`<p class="subtle">Transaktionsart: ${esc(type(t))}${t.external_transfer?` · Eigenes Konto: ${esc(t.decision.own_account)}`:''}</p>`:''}
    ${!t.reviewed&&t.proposal_category?`<p>Ungeprüft · Vorschlag: ${esc(t.proposal_category)}</p>`:''}${t.status!=='active'||t.no_category||type(t)==='Erstattung'?`<label>Kategorie<select disabled><option>${t.no_category?'Keine Kategorie erforderlich':type(t)==='Erstattung'?'Kategorie der ursprünglichen Ausgabe':'Zuerst Importfall klären'}</option></select></label>`:`<form id="catForm" class="controls">${!link&&t.cents?'<label>Transaktionsart<button type="button" data-do="edit-type">Ändern …</button></label>':''}${select('catEdit','Kategorie',allowed,allowed.includes(current)?current:'',unc)}<button class="accent">Nur diese Buchung ändern</button></form>`}
    ${t.cost_editable?`<form id="costEditForm" class="controls">${select('costEdit','Kostenart',state.costs,t.cost,'Vorschlag verwenden')}<button>Kostenart speichern</button><small>${esc(t.cost_source)}</small></form>`:''}
    ${mismatch?'<p class="warning">Die gespeicherte Kategorie passt nicht zur Transaktionsart. Bitte wähle eine zulässige Kategorie.</p>':''}
    ${t.status==='active'&&!t.no_category&&type(t)!=='Erstattung'? `<details><summary>Kategorisierungsregel erstellen</summary><form id="ruleForm"><div class="controls"><label>Text enthält<input id="ruleQuery" value="${esc(t.party)}" minlength="3" required></label><label class="check"><input id="retro" type="checkbox"> Auch offene Vorschläge im Bestand aktualisieren</label><button data-do="rule-preview" type="button">Vorschau</button><button class="accent" id="ruleSave" disabled>Regel speichern</button></div><div id="rulePreview"></div></form></details>`:''}
    ${t.status==='active'&&!t.no_category?`<details ${t.tax_status?'open':''}><summary>Steuerkennzeichen</summary><form id="taxForm" class="controls">${select('taxGroup','Steuergruppe',state.tax,t.tax_group,'Bitte wählen')}<label>Teilbetrag in €<input id="taxAmount" type="number" min="0.01" step="0.01" max="${Math.abs(t.cents)/100}" value="${(t.tax_cents||Math.abs(t.cents))/100}"></label><label>Notiz<input id="taxNote" maxlength="1000" value="${esc(t.tax_note)}"></label><button class="accent">Bestätigen</button>${t.tax_status?'<button type="button" data-do="tax-clear">Entfernen</button>':''}</form></details>`:''}
    ${link?`<p>${esc(type(t))} mit <button data-open="${link.other}">#${link.other}</button>${link.kind==='transfer'?` · <button data-do="release-transfer">Umbuchungspaar auflösen</button>`:''}</p>`:''}${t.external_transfer?'<p><button data-do="edit-type">Transaktionsart ändern</button></p>':''}<p><a href="/assistant?booking=${t.id}"><u>Im Finanzassistenten ansehen</u></a></p><button data-trash="single" data-id="${t.id}">In den Papierkorb</button>`;
  if($('catEdit')&&(mismatch||!t.reviewed&&!allowed.includes(current))){
    $('catEdit').insertAdjacentHTML('afterbegin','<option value="__choose">Kategorie auswählen</option>');$('catEdit').value='__choose';
  }
  if(!$('details').open)$('details').showModal();
}
function drill(el) {
  const key=el.dataset.drill;
  const end=key.length===4?`${key}-12-31`:`${key}-${new Date(Number(key.slice(0,4)),Number(key.slice(5)),0).getDate()}`;
  filters={lAccount:account,lCat:el.dataset.cat||'',lType:el.dataset.drillAll?'':'Geldfluss',from:key.length===4?`${key}-01-01`:`${key}-01`,to:end};page=0;location.hash='ledger';
}
function exportLedger(){
 const rows=[['Datum','Konto','Gegenpartei','Normalisierter Händler','Verwendungszweck','Betrag EUR','Transaktionsart','Kategorie','Kostenart','Prüfstatus'],...filteredRows.map(t=>[date(t.day),t.account,t.party,t.merchant,t.memo,(t.cents/100).toFixed(2).replace('.',','),type(t),t.category,t.cost,bookingStatus(t)])];
 downloadCSV(rows,'saldolens-buchungen.csv');
}
function downloadCSV(rows,name){
 const q=v=>{let s=String(v??'');if(/^[=+@\-\t\r\n]/.test(s.trimStart())&&!/^-?\d+,\d{2}$/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"';};
 const url=URL.createObjectURL(new Blob(['\uFEFF'+rows.map(r=>r.map(q).join(';')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
 const link=document.createElement('a');link.href=url;link.download=name;link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function exportTax() {
  const quote=s=>{s=String(s??''); if(/^[=+@\-\t\r\n]/.test(s.trimStart()) && !/^-?\d+,\d{2}$/.test(s))s="'"+s;return '"'+s.replaceAll('"','""')+'"';};
  const eur=c=>(c/100).toFixed(2).replace('.',',');
  const rows=[['Datum','Konto','Gegenpartei','Verwendungszweck','Buchungsbetrag EUR','Steuergruppe','Steuerbetrag EUR','Status','Notiz'],...taxRows().map(t=>[date(t.day),t.account,t.party,t.memo,eur(t.cents),t.tax_group,eur(t.tax_cents),taxTab==='confirmed'?'Bestätigt':'Vorschlag',t.tax_note])];
  const url=URL.createObjectURL(new Blob(['\uFEFF'+rows.map(r=>r.map(quote).join(';')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
  const a=document.createElement('a');a.href=url;a.download=`saldolens-steuer-${taxYear}-${taxTab}.csv`;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
}
const refreshDashboard=()=>{if(state&&!$('details').open)load().catch(e=>notice(e.message,true));};
window.addEventListener('hashchange',()=>{batchSelection.clear();batchDraft=null;++batchRevision;refreshDashboard();});
window.addEventListener('pageshow',e=>{if(e.persisted)refreshDashboard();});
window.addEventListener('focus',refreshDashboard);
document.addEventListener('keydown',e=>{if(e.target.matches('svg [data-drill]')&&(e.key==='Enter'||e.key===' ')){e.preventDefault();drill(e.target);}});
document.addEventListener('click',e=>{
  const sort=e.target.closest('[data-sort]')?.dataset.sort;
  if(sort){ledgerSort={key:sort,dir:ledgerSort.key===sort?-ledgerSort.dir:(['day','cents','absolute'].includes(sort)?-1:1)};page=0;if(sort==='absolute')return ledger();return ledgerResults();}
  if(e.target.closest('[data-do=ledger-export]'))return exportLedger();
  const single=e.target.closest('[data-do="edit-type"],[data-do="release-transfer"]')?.dataset.do;
  if(single==='edit-type'){batchSelection.clear();batchSelection.add(selected.id);updateBatchSelection();return batchDialog('type',selected.external_transfer?'normal':'external-transfer');}
  if(single==='release-transfer'){if(window.confirm('Umbuchungspaar auflösen? Beide Buchungen zählen danach wieder als normale Einnahme bzw. Ausgabe.'))return save({op:single,id:selected.id,confirmed:true});return;}
  const batch=e.target.closest('[data-do^="batch-"]')?.dataset.do;
  if(e.target.closest('[data-do=manual-series]')){
    $('details').innerHTML=`<h2>Manuelle Zahlungsserie aus ${batchSelection.size} Buchung(en)</h2><form id="manualSeries" class="controls"><label>Anbieter / Bezeichnung<input name="name" maxlength="120" required></label>${select('seriesKind','Art',state.series_kinds,'Vertrag')}${select('seriesCadence','Rhythmus',['Unbekannt','Wöchentlich','Monatlich','Quartalsweise','Halbjährlich','Jährlich'],'Unbekannt')}<button class="accent">Serie bestätigen</button></form><p>Nur Ausgaben ohne vorhandene Serienzuordnung. Der Rhythmus bleibt ohne deine Angabe unbekannt.</p><button data-do="close">Schließen</button><p id="dialogError" role="alert"></p>`;
    $('details').showModal();return;
  }
  if(batch==='batch-open')return batchDialog();
  if(batch==='batch-undo'){if(window.confirm('Letzte Prüfänderung rückgängig machen?'))return save({op:'undo'});return;}
  if(batch==='batch-clear'||batch==='batch-filtered'){
    batchSelection.clear();if(batch==='batch-filtered')filteredRows.forEach(t=>batchSelection.add(t.id));return ledgerResults();
  }
  const b=e.target.closest('[data-drill],[data-open],[data-page],[data-review],[data-tax],[data-do],[data-link],[data-duplicate],[data-delete]');if(!b||b.disabled)return;
  const d=b.dataset;
  if(d.drill)return drill(b);
  if(d.open)return open(+d.open);
  if(d.page){page+=+d.page;return ledgerResults();}
  if(d.review){reviewTab=d.review;reviewLimit=30;return review();}
  if(d.tax){taxTab=d.tax;return tax();}
  if(d.duplicate)return save({op:'duplicate',id:+d.duplicate,keep:d.keep==='1'});
  if(d.link)return save({op:d.link,id:+d.a,other:+d.b});
  if(d.delete)return save({op:'rule-delete',id:+d.delete});
  if(d.do==='more'){reviewLimit+=30;review();}
  if(d.do==='clear'){batchSelection.clear();filters={};page=0;ledger();}
  if(d.do==='close')$('details').close();
  if(d.do==='tax-export')exportTax();
  if(d.do==='tax-clear')save({op:'tax',id:selected.id,status:'none'});
  if(d.do==='unlink'){const l=linked.get(selected.id);save({op:'unlink',id:selected.id,other:l.other,kind:l.kind});}
  if(d.do==='rule-preview'){
    const q=norm($('ruleQuery').value), c=$('catEdit').value;
    const rows=q.length>=3?state.tx.filter(t=>t.status==='active'&&!t.manual&&!t.no_category&&state.categories.includes(c)&&categoryFits(c,t.cents)&&ruleText(t).includes(q)):[];
    $('rulePreview').innerHTML=q.length<3||!c?'<p>Bitte mindestens drei Zeichen und eine Kategorie wählen.</p>':`<p>${rows.length} passende aktive Buchungen ohne manuelle Kategorie. Ziel: ${esc(c)}.</p><ul>${rows.slice(0,8).map(t=>`<li>${date(t.day)} · ${esc(t.party||t.kind)} · ${money(t.cents)}</li>`).join('')}</ul>`;
    $('ruleSave').disabled=q.length<3||!state.categories.includes(c);
  }
});
document.addEventListener('input',e=>{
  if(e.target.id==='batchOwn')return invalidateBatch();
  if(e.target.id==='q'){batchSelection.clear();filters.q=e.target.value;page=0;ledgerResults();}
  if(['ruleQuery','catEdit'].includes(e.target.id)){ $('ruleSave').disabled=true;$('rulePreview').textContent=''; }
});
const selection = form => new FormData(form).getAll('include').map(Number);
function selectedPairs(form) {
  return selection(form).map(i=>state.transfer_series[+form.dataset.series][i]);
}
document.addEventListener('group-selection', e=>{
  const form=e.target;
  if(form.dataset.series==null)return;
  const amount=selectedPairs(form).reduce((sum,p)=>sum+Math.max(tx.get(p.a).cents,tx.get(p.b).cents),0);
  form.querySelector('[data-impact]').textContent=`Auswahl · Einnahmen und Nettoausgaben beider Konten sinken jeweils um ${money(amount)}.`;
});
document.addEventListener('change',async e=>{
  const {id,value}=e.target;
  if(e.target.dataset.bookingSelect){const key=+e.target.dataset.bookingSelect;e.target.checked?batchSelection.add(key):batchSelection.delete(key);updateBatchSelection();return;}
  if(id==='visibleSelect'){const add=e.target.checked;visibleRows.forEach(t=>add?batchSelection.add(t.id):batchSelection.delete(t.id));ledgerResults();$('visibleSelect').focus();return;}
  if(id==='batchField')return batchOptions();
  if(id==='batchTarget')return invalidateBatch();
  if(id==='files'){
    const files=[...e.target.files];e.target.value='';if(!files.length)return;
    let added=0,dupes=0,open=0,failed=0,known=0,hidden=0,firstError='';
    for(const file of files){try{const r=await post('/api/import',file,{'X-Import-Name':encodeURIComponent(file.name)});added+=r.added;dupes+=r.duplicates;open+=r.review;known+=r.known?1:0;hidden+=r.trashed||0;}catch(err){failed++;firstError ||= `${file.name}: ${err.message}`;}}
    await load();notice(`Import: ${added} neu · ${dupes} Dubletten · ${open} zur Prüfung · ${known} bereits importierte Dateien${hidden?' · '+hidden+' bereits im Papierkorb (nicht reaktiviert)':''}${failed?` · ${failed} fehlgeschlagen. ${firstError}`:'.'}`,!!failed);return;
  }
  if(id==='year'){year=value;overview();} if(id==='account'){account=value;overview();}
  if(id==='grain'){grain=value;overview();} if(id==='chartCat'){chartCat=value;overview();}
  if(id==='taxYear'){taxYear=value;tax();}
  if(['lAccounts','lCats','lMerchant','lCost','lMin','lMax','lType','lStatus','from','to'].includes(id)){batchSelection.clear();
    if(id==='lAccounts')delete filters.lAccount;if(id==='lCats')delete filters.lCat;
    filters[id]=e.target.multiple?[...e.target.selectedOptions].map(o=>o.value):value;
    page=0; if(e.target.multiple){ledger();return;}ledgerResults();
  }
});
document.addEventListener('submit',e=>{
  e.preventDefault();const id=selected?.id;
  if(e.target.id==='manualSeries')return save({op:'manual-series',ids:[...batchSelection],name:new FormData(e.target).get('name'),kind:$('seriesKind').value,cadence:$('seriesCadence').value});
  if(e.target.id==='batchSetup')return;
  if(e.target.id==='batchApply'&&batchDraft){
    const button=e.target.querySelector('button');if(button.disabled)return;
    button.disabled=true;const payload={...batchDraft,confirm_open:true,confirm_type:true,confirmed_own:batchDraft.value==='external-transfer'};
    const revision=batchRevision;
    return save(payload).finally(()=>{if(button.isConnected&&revision===batchRevision)button.disabled=false;});
  }
  if(e.target.id==='merchantSearch'){
    merchantQuery=new FormData(e.target).get('party');reviewLimit=30;return review();
  }
  if(e.target.dataset.suggestion!=null){
    const group=state.suggestions[+e.target.dataset.suggestion];
    return save({op:'category-suggestion',category:group.category,selected:selection(e.target)});
  }
  if(e.target.dataset.series!=null){
    return save({op:'transfer-series',pairs:state.transfer_series[+e.target.dataset.series],selected:selectedPairs(e.target)});
  }
  if(e.target.dataset.merchant!=null){
    const group=state.category_groups.find(g=>g.ids[0]===+e.target.dataset.merchant);
    const category=e.target.querySelector('select').value;
    if(!category){notice('Bitte zuerst eine Kategorie auswählen.',true);return;}
    return save({op:'category-group',...group,category,selected:selection(e.target)});
  }
  if(e.target.id==='categoryForm')save({op:'category-add',name:new FormData(e.target).get('name')});
  if(e.target.id==='costEditForm')return save({op:'analysis-cost',ids:[id],value:$('costEdit').value});
  if(e.target.id==='catForm'){
    if($('catEdit').value==='__choose'){$('dialogError').textContent='Bitte eine Kategorie auswählen.';return;}
    return save({op:'categorize',id,category:$('catEdit').value});
  }
  if(e.target.id==='ruleForm'&&!$('ruleSave').disabled)save({op:'rule',query:$('ruleQuery').value,category:$('catEdit').value,retro:$('retro').checked});
  if(e.target.id==='taxForm')save({op:'tax',id,status:'confirmed',group:$('taxGroup').value,cents:Math.round(Number($('taxAmount').value)*100),note:$('taxNote').value});
  if(e.target.id==='linkForm')save({op:$('linkKind').value,id,other:Number($('linkId').value)});
});
load().catch(e=>{notice(e.message,true);$('content').textContent='Dashboard konnte nicht geladen werden.';});
