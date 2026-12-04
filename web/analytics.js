'use strict';
// All analysis views and booking subtotals use this same projection.
const financeFlows=t=>t.analysis_amounts;
function transferSummary(rows){
 const ids=new Set(rows.filter(t=>t.status==='active').map(t=>t.id));
 const internal=state.links.filter(p=>p.kind==='transfer'&&(ids.has(p.a)||ids.has(p.b)));
 const external=rows.filter(t=>ids.has(t.id)&&t.external_transfer);
 const internalVolume=internal.reduce((n,p)=>n+Math.abs(tx.get(p.a).cents),0),externalVolume=external.reduce((n,t)=>n+Math.abs(t.cents),0);
 return {internal:internal.length,external:external.length,internalVolume,externalVolume,volume:internalVolume+externalVolume};
}
const rollup=rows=>rows.reduce((a,t)=>financeFlows(t).map((v,i)=>a[i]+v),[0,0,0,0]);
const dateUTC=s=>new Date(s+'T00:00:00Z');
const iso=d=>d.toISOString().slice(0,10);
const addDays=(s,n)=>iso(new Date(dateUTC(s).getTime()+n*86400000));
const dayCount=(a,b)=>Math.round((dateUTC(b)-dateUTC(a))/86400000)+1;
const monthStart=(s,n=0)=>iso(new Date(Date.UTC(+s.slice(0,4),+s.slice(5,7)-1+n,1)));
const yearBack=s=>{const y=+s.slice(0,4)-1,m=+s.slice(5,7),d=+s.slice(8);return iso(new Date(Date.UTC(y,m-1,Math.min(d,new Date(Date.UTC(y,m,0)).getUTCDate()))));};
const localToday=()=>{const d=new Date();return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;};
const monthLabel=new Intl.DateTimeFormat('de-DE',{month:'long',year:'numeric',timeZone:'UTC'});
const monthShort=new Intl.DateTimeFormat('de-DE',{month:'short',year:'numeric',timeZone:'UTC'});
const timeUnits={month:'Monat',quarter:'Quartal',year:'Jahr'};
const unitMonths={month:1,quarter:3,year:12};
const unitStart=(s,unit)=>monthStart(s,-((+s.slice(5,7)-1)%unitMonths[unit]));
const todayOrLatest=()=>state.tx[0]?.day>localToday()?state.tx[0].day:localToday();
const stored=(()=>{try{return JSON.parse(sessionStorage.getItem('kontoblick-analysis'))||{};}catch{return {};}})();
let ana={preset:'calendar',unit:'month',anchor:'',account:'',compare:'previous',grain:'auto',averageMonths:'12',...stored};
if(!['calendar','custom','all'].includes(ana.preset))ana.preset='calendar';
const activeAnchor=()=>ana.anchor||state.tx.find(t=>t.status==='active')?.day||localToday();
let detailsMode='categories', categorySort='amount', categoryFlow='expense', merchantFlow='', merchantCategory='', contractFilter='', contractStatus='', contractMerchant='', contractCadence='', parentOnly=false, mainCategory='', catSearch='', chosenCategories=[], merchantSearch='', merchantSort='volume';
const persistAnalysis=()=>sessionStorage.setItem('kontoblick-analysis',JSON.stringify(ana));
function period(){
 const today=localToday();
 if(ana.preset==='all')return [state.tx.at(-1)?.day||today,state.tx[0]?.day||today];
 if(ana.preset==='custom')return [ana.from||today,ana.to||today];
 const from=unitStart(activeAnchor(),ana.unit);
 const end=addDays(monthStart(from,unitMonths[ana.unit]),-1);
 return [from,ana.unit==='month'&&from===monthStart(today)?today:end];
}
function comparisonPeriod(from,to){
 if(ana.compare==='year')return [yearBack(from),yearBack(to)];
 if(ana.preset!=='calendar')return [addDays(from,-dayCount(from,to)),addDays(from,-1)];
 const start=monthStart(from,-unitMonths[ana.unit]);
 if(ana.unit==='month'&&from===monthStart(localToday())){
  return [start,[addDays(start,+to.slice(8)-1),addDays(from,-1)].sort()[0]];
 }
 return [start,addDays(from,-1)];
}
function periodLabel(from,to){
 if(ana.preset==='all')return 'Gesamter Zeitraum';
 if(ana.preset==='custom')return `${date(from)} – ${date(to)}`;
 return ana.unit==='month'?monthLabel.format(dateUTC(from)):ana.unit==='quarter'?`${Math.ceil(+from.slice(5,7)/3)}. Quartal ${from.slice(0,4)}`:from.slice(0,4);
}
function coveredDays(from,to){
 const accounts=ana.account?[ana.account]:state.accounts;
 to=to<localToday()?to:localToday();
 const all=dayCount(from,to);if(all<1||all>37000||!accounts.length)return 0;
 const ranges=accounts.map(a=>state.periods.filter(p=>p.account===a&&p.start&&p.end).sort((a,b)=>a.start.localeCompare(b.start)));
 let covered=0;
 for(let i=0;i<all;i++){const d=addDays(from,i);if(ranges.every(pp=>pp.some(p=>p.start<=d&&p.end>=d)))covered++;}
 return covered;
}
const inScope=(r,from,to)=>r.day>=from&&r.day<=to&&(!ana.account||r.account===ana.account);
const hCat=t=>category(t);
const fmtPct=(a,b)=>b>0?`${(a/b*100).toLocaleString('de-DE',{maximumFractionDigits:1})} %`:'–';
const signed=c=>(c>0?'+':'')+money(c);
const dlink=(from,to,extra={})=>`href="#ledger" data-analytics-filter="${esc(JSON.stringify({from,to,lAccount:ana.account,...extra}))}"`;
function analyticControls(){
 const [from,to]=period(), anchor=unitStart(activeAnchor(),ana.unit), size=unitMonths[ana.unit];
 const first=state.tx.at(-1)?.day||localToday(), prev=addDays(anchor,-1), next=monthStart(anchor,size);
 return `<div class="period-control"><div class="controls period-units" aria-label="Zeiteinheit">${Object.entries(timeUnits).map(([key,label])=>`<button data-period-unit="${key}" aria-pressed="${ana.preset==='calendar'&&ana.unit===key}">${label}</button>`).join('')}</div><div class="period-step"><button data-period-step="-1" aria-label="Vorherige Periode" ${ana.preset==='calendar'&&prev>=first?'':'disabled'}>‹</button><strong id="periodLabel">${esc(periodLabel(from,to))}</strong><button data-period-step="1" aria-label="Nächste Periode" ${ana.preset==='calendar'&&next<=todayOrLatest()?'':'disabled'}>›</button></div><div class="controls period-actions"><button data-period-action="current">Aktuell</button><button data-period-action="all" aria-pressed="${ana.preset==='all'}" title="Gesamter Zeitraum">Gesamt</button><button data-period-action="custom" aria-label="Eigenen Zeitraum wählen" aria-expanded="${ana.preset==='custom'}">▦</button></div>${ana.preset==='custom'?`<label>Von<input id="anaFrom" type="date" value="${esc(from)}"></label><label>Bis<input id="anaTo" type="date" value="${esc(to)}"></label>`:''}<div class="controls period-filters">${select('anaAccount','Konto',state.accounts,ana.account,'Alle Konten')}<label>Vergleich<select id="anaCompare">${opt('previous','Vorheriger Zeitraum',ana.compare)}${opt('year','Gleicher Zeitraum im Vorjahr',ana.compare)}</select></label></div></div>`;
}
let graphStyle=localStorage.getItem('kontoblick-chart')==='line'?'line':'bar';
function miniGraph(bins, labels, value, cut, previous=null, seriesCuts=[]){
 const details=(b,j,n)=>({period:`${date(b.from)} – ${date(b.to)}`,series:labels[j],value:money(n),status:b.complete?'Zeitraum erfasst':'Möglicherweise fehlen Buchungen',comparison:previous&&b.comparison?.[j]!=null?money(b.comparison[j]):''});
 const picker=`<label class="chart-style">Diagrammart<select data-chart-style>${opt('bar','Balken',graphStyle)}${opt('line','Linien',graphStyle)}</select></label>`;
 if(!bins.length||!bins.some(b=>b.rows.length))return '<p>Für diesen Zeitraum sind keine passenden Buchungen erfasst.</p>';
 const status=b=>b.complete?'Zeitraum erfasst':'Möglicherweise fehlen Buchungen';
 if(bins.length===1){const b=bins[0];return `${picker}<div class="controls single-values">${labels.map((l,i)=>`<a class="metric single-period" ${dlink(b.from,b.to,{...cut,...seriesCuts[i]})}><strong>${esc(l)} · ${money(value(b)[i])}</strong><span>${date(b.from)}–${date(b.to)}</span><small>${status(b)}${previous?` · Vergleich: ${money(previous[i])}`:''} · Buchungen ansehen →</small></a>`).join('')}</div>`;}
 const max=bins.reduce((n,b)=>value(b).reduce((m,v)=>Math.max(m,Math.abs(v)),n),1);
 const w=Math.max(680,bins.length*60), step=(w-88)/bins.length, every=Math.max(1,Math.ceil(104/step));
 const pointX=(i,j)=>(88+step*(i+.5))+(j===undefined?0:(j-(labels.length-1)/2)*Math.min(17,step/Math.max(1,labels.length))), pointY=n=>166-125*n/max;
 const points=bins.map(b=>value(b));
 const observed=b=>b.complete||b.rows.some(t=>t.status==='active');
 const lines=labels.map((_,j)=>[false,true].map(partial=>{
  const path=bins.map((b,i)=>{
   if(!i||!observed(b)||!observed(bins[i-1])||partial===(b.complete&&bins[i-1].complete))return '';
   return `M${pointX(i-1,j)} ${pointY(points[i-1][j])} L${pointX(i,j)} ${pointY(points[i][j])}`;
  }).join(' ');
  return `<path class="chart-line ${partial?'chart-partial ':''}k${j%6}" data-series-index="${j}" d="${path.trim()}"/>`;
 }).join('')).join('');
 return `<section class="chart-widget">${picker}<div class="controls chart-legend">${labels.map((x,i)=>`<button data-chart-toggle="${i}" aria-pressed="true"><span class="series-key k${i%6}"></span> ${esc(x)}</button>`).join('')}</div><p class="subtle">* möglicherweise unvollständig · hohl und gestrichelt: beobachtete Werte · Lücke: keine erfassten Werte</p><div class="analysis-plot" data-graph="${graphStyle}"><svg width="${w}" height="330" viewBox="0 0 ${w} 330" role="group" aria-label="Finanzverlauf">${[1,.5,0,-.5,-1].map(f=>`<line x1="88" y1="${pointY(max*f)}" x2="${w}" y2="${pointY(max*f)}"/><text x="82" y="${pointY(max*f)+5}" text-anchor="end">${esc(new Intl.NumberFormat('de-DE',{notation:'compact',maximumFractionDigits:1}).format(max*f/100))} €</text>`).join('')}${lines}${bins.map((b,i)=>{
 const v=points[i], wide=step*.8/Math.max(1,v.length), x=pointX(i)-step*.4;
 const marks=observed(b)?v.map((n,j)=>{
  const tip=details(b,j,n), px=pointX(i,j), y=pointY(n), by=Math.min(y,166), bh=Math.max(3,Math.abs(y-166));
  return `<a ${dlink(b.from,b.to,{...cut,...seriesCuts[j]})} data-series-index="${j}" data-chart-tip="${esc(JSON.stringify(tip))}" aria-label="${esc(`${tip.period}: ${tip.series} ${tip.value}. ${tip.status}`)}"><title>${esc(`${tip.period} · ${tip.series}: ${tip.value} · ${tip.status}`)}</title><rect class="chart-bar chart-hit" x="${x+wide*j}" y="${by-5}" width="${Math.max(wide,3)}" height="${bh+10}" fill="transparent"/><rect class="chart-bar k${j%6}" x="${x+wide*j+1}" y="${by}" width="${Math.max(1,wide-2)}" height="${bh}" rx="2"/><circle class="chart-dot chart-hit" cx="${px}" cy="${y}" r="11" fill="transparent"/><circle class="chart-dot ${b.complete?'':'chart-partial '}k${j%6}" cx="${px}" cy="${y}" r="5"/></a>`;
 }).join(''):'';
 return marks+(i%every===0?`<text x="${Math.min(w-36,Math.max(120,pointX(i)))}" y="323" text-anchor="middle">${esc(b.label)}${b.complete?'':'*'}</text>`:'');
 }).join('')}</svg></div></section>`;
}
let chartTooltip;
function showChartTip(e){
 const mark=e.target.closest('[data-chart-tip]');if(!mark||mark.contains(e.relatedTarget))return;
 const tip=JSON.parse(mark.dataset.chartTip);
 if(!chartTooltip){chartTooltip=document.createElement('div');chartTooltip.className='chart-tooltip';chartTooltip.setAttribute('role','tooltip');document.body.append(chartTooltip);}
 chartTooltip.innerHTML=`<small>${esc(tip.period)}</small><strong>${esc(tip.series)} · ${esc(tip.value)}</strong><small>${esc(tip.status)}${tip.comparison?` · Vergleich: ${esc(tip.comparison)}`:''}</small>`;
 chartTooltip.hidden=false;
 const rect=mark.getBoundingClientRect();chartTooltip.style.left=`${Math.max(8,Math.min(innerWidth-chartTooltip.offsetWidth-8,rect.left+rect.width/2))}px`;
 chartTooltip.style.top=`${rect.top>chartTooltip.offsetHeight+12?rect.top-chartTooltip.offsetHeight-8:Math.min(innerHeight-chartTooltip.offsetHeight-8,rect.bottom+8)}px`;
}
function hideChartTip(e){const mark=e.target.closest?.('[data-chart-tip]');if(chartTooltip&&(!mark||!mark.contains(e.relatedTarget)))chartTooltip.hidden=true;}
for(const event of ['pointerover','focusin'])document.addEventListener(event,showChartTip);
for(const event of ['pointerout','focusout','click','scroll'])document.addEventListener(event,hideChartTip,true);
function weekLabel(s){
 const d=dateUTC(s);d.setUTCDate(d.getUTCDate()+3-(d.getUTCDay()+6)%7);
 return `KW ${Math.ceil((((d-Date.UTC(d.getUTCFullYear(),0,1))/86400000)+1)/7)}`;
}
function binsFor(from,to,rows){
 const n=dayCount(from,to), mode=ana.grain==='auto'?(n<=18?'day':n<=62?'week':n<=730?'month':n<=3650?'quarter':'year'):ana.grain;
 const bins=[];let pos=from;
 while(pos<=to){
  const d=dateUTC(pos), m=d.getUTCMonth();let next;
  if(mode==='day')next=addDays(pos,1);
  else if(mode==='week')next=addDays(pos,7-(d.getUTCDay()+6)%7);
  else if(mode==='month')next=monthStart(pos,1);
  else if(mode==='quarter')next=monthStart(pos,3-m%3);
  else next=`${d.getUTCFullYear()+1}-01-01`;
  const end=next>to?to:addDays(next,-1), part=rows.filter(t=>t.day>=pos&&t.day<=end);
  bins.push({from:pos,to:end,rows:part,totals:rollup(part),complete:coveredDays(pos,end)===dayCount(pos,end),label:mode==='day'?date(pos).slice(0,5):mode==='week'?weekLabel(pos):mode==='month'?monthShort.format(d):mode==='quarter'?`Q${1+Math.floor(m/3)} ${pos.slice(0,4)}`:pos.slice(0,4)});
  pos=next;
 }
 return bins;
}
function categoryAmounts(rows,flow='expense'){const out=new Map();for(const t of rows){const amount=financeFlows(t)[flow==='saving'?2:flow==='income'?0:1];if(amount)out.set(hCat(t),(out.get(hCat(t))||0)+amount);}return out;}
// Same month rule as the dashboard projection: full calendar months or months with observations.
function averageBasis(rows,from,to){
 const full=new Set(state.monthly.scopes[ana.account]?.covered||[]);
 const observed=new Set(rows.filter(t=>t.status==='active').map(t=>t.day.slice(0,7)));
 let requested=0,complete=0,months=0;
 for(let start=monthStart(from);start<=to;start=monthStart(start,1)){
  requested++;
  const key=start.slice(0,7),covered=full.has(key)&&from<=start&&to>=addDays(monthStart(start,1),-1);
  if(covered)complete++;
  if(covered||observed.has(key))months++;
 }
 const unreviewed=rows.filter(t=>!t.reviewed&&['active','pending'].includes(t.status)).length;
 return {requested,complete,months,unreviewed,provisional:complete!==requested||unreviewed>0};
}
const averageValue=(cents,basis)=>basis.months?cents/basis.months:null;
const averageText=(cents,basis)=>basis.months?`${money(averageValue(cents,basis))} / Monat`:'–';
function averageNote(b){
 return `${b.complete} von ${b.requested} Kalendermonaten vollständig belegt · ${b.months} in der Berechnung. ${b.provisional?'Vorläufig: Es zählen nur erfasste Beträge, auch in Teilmonaten. Fehlende Werte werden nicht hochgerechnet. Nicht belegte Monate ohne erfasste Buchungen zählen nicht.':'Belegte Monate ohne Buchungen zählen mit null.'}${b.unreviewed?` ${b.unreviewed} ungeprüfte Buchungen bzw. offene Importfälle.`:''}`;
}
function averagePanel(){
 const w=state.monthly.scopes[ana.account]?.windows[ana.averageMonths];if(!w)return '';
 const card=(label,amount,extra)=>`<a class="metric" ${dlink(w.start,w.end,extra)}><span>${label}</span><strong>${averageText(amount,w)}</strong></a>`;
 return `<section class="panel" id="monthlyAverage"><div class="section-head"><h2>Monatlicher Durchschnitt</h2><label>Zeitraum<select id="anaAverageMonths">${['3','6','12','24'].map(n=>opt(n,`${n} Monate`,ana.averageMonths)).join('')}</select></label></div><p>${date(w.start)}–${date(w.end)} · unabhängig vom Zeitraum oben. Das Fenster endet mit dem jüngsten vollständig belegten vergangenen Monat, sofern vorhanden.</p><p>${esc(averageNote(w))}</p><div class="metrics analytics-metrics">${card('Haushaltseinnahmen',w.income,{lFlow:'income'})}${card('Haushaltsausgaben nach Erstattungen',w.expense,{lFlow:'expense'})}${card(w.surplus<0?'Fehlbetrag':'Überschuss',w.surplus,{lFlow:'household'})}</div><div class="controls">${state.costs.map(k=>`<a class="button" ${dlink(w.start,w.end,{lFlow:'expense',lCost:k})}>${esc(k)}: ${averageText(w.costs[k],w)}</a>`).join('')}</div></section>`;
}
function renderFinance(detailed=false){
 const [from,to]=period(), n=dayCount(from,to);
 $('scope').innerHTML=analyticControls();
 if(!Number.isFinite(n)||n<1||n>37000){$('content').innerHTML='<p>Bitte einen gültigen Zeitraum bis höchstens 100 Jahre wählen.</p>';return;}
 const previous=comparisonPeriod(from,to);
 const rows=state.tx.filter(t=>inScope(t,from,to));const baseline=state.tx.filter(t=>inScope(t,...previous));
 const sums=rollup(rows), prior=rollup(baseline), covered=coveredDays(from,to), priorCovered=coveredDays(...previous);
 const complete=covered===n, priorComplete=priorCovered===dayCount(...previous);
 const compare=priorComplete||baseline.some(t=>t.status==='active');
 const currentKnown=complete||rows.some(t=>t.status==='active');
 const provisional=compare&&(!complete||!priorComplete);
 const uncertain=rows.filter(t=>!t.reviewed&&t.status!=='excluded');
 const unreviewed=uncertain.reduce((a,t)=>a+Math.abs(t.cents),0);
 const confirmed=rollup(rows.filter(t=>t.reviewed));
 const unclear=rows.filter(t=>t.status==='active'&&t.reviewed&&!t.no_category&&!t.category&&t.cents).length;
 const hints=rows.filter(t=>t.status==='active'&&t.flow_kind!=='saving'&&t.saving_hint&&!t.no_category);
 function metric(label,value,before,extra){
  return `<a class="metric" ${dlink(from,to,extra)}><span>${label}</span><strong>${money(value)}</strong><small>${compare&&currentKnown&&before!==null?`${signed(value-before)} zum Vergleich${provisional?' (vorläufig)':''}${before>0?' · '+fmtPct(value-before,before):''}`:'Beobachteter Wert'}</small></a>`;
 }
 const transfers=transferSummary(rows);
 const summary=`<div class="warning"><strong>${covered===n?'Zeitraum durch Bankexporte belegt':'Für diesen Zeitraum liegen möglicherweise nicht alle Buchungen vor.'}</strong><br> ${date(from)}–${date(to)} · ${covered} von ${n} Tagen durch fehlerfreie Bankexporte belegt${to>localToday()?' · künftige Tage sind nicht erfasst':''} · Vergleich ${date(previous[0])}–${date(previous[1])}: ${priorCovered} von ${dayCount(...previous)} Tagen belegt. ${!compare?'Keine Vergleichsdaten erfasst.':provisional?'Vorläufiger Vergleich: Nur erfasste Buchungen, keine Hochrechnung. Striche bedeuten fehlende Werte.':'Vergleich der beobachteten Werte bei vollständiger Abdeckung.'}<br>${uncertain.length} ungeprüft / Importfälle · ${money(unreviewed)} Bruttovolumen · ${fmtPct(rows.filter(t=>t.reviewed).length,rows.length)} geprüft. ${unclear} geprüfte Bewegungen ohne Kategorie. ${hints.length?`<a ${dlink(from,to,{lIds:hints.map(t=>t.id)})}><u>${hints.length} mögliche Spar-/Anlagefälle</u></a> ohne bestätigte Trennung; vorläufig noch nicht aus der Haushaltsrechnung herausgenommen.`:'Keine offenen Spar-/Anlagehinweise in diesem Zeitraum.'}<br>Nur geprüfte Buchungen: ${money(confirmed[0])} Einnahmen · ${money(confirmed[1])} Haushaltsausgaben nach Erstattungen. Die Karten darunter zeigen alle beobachteten, auch vorläufige Werte.</div>`;
 const bills=`<div class="metrics analytics-metrics">${metric('Einnahmen · Haushalt',sums[0],prior[0],{lFlow:'income'})}${metric('Haushaltsausgaben nach Erstattungen',sums[1],prior[1],{lFlow:'expense'})}${metric('Überschuss',sums[0]-sums[1],prior[0]-prior[1],{lFlow:'household'})}${metric('Sparen & Anlage · beobachtet',sums[2],null,{lFlow:'saving'})}${metric('Kontoveränderung durch Buchungen',sums[3],null,{})}${metric('Umbuchungsvolumen',transferSummary(rows).volume,null,{lType:'Umbuchung'})}</div>`;
 const grainPicker=`<label>Intervall<select id="anaGrain">${Object.entries({auto:'Automatisch',day:'Tag',week:'Kalenderwoche',month:'Monat',quarter:'Quartal',year:'Jahr'}).map(([k,v])=>opt(k,v,ana.grain)).join('')}</select></label>`;
 const bins=binsFor(from,to,rows);
 if(compare){
  for(const b of bins){
   const start=ana.compare==='year'?yearBack(b.from):addDays(previous[0],dayCount(from,b.from)-1);
   const end0=ana.compare==='year'?yearBack(b.to):addDays(previous[0],dayCount(from,b.to)-1),end=end0<previous[1]?end0:previous[1];
   const part=baseline.filter(t=>t.status==='active'&&t.day>=start&&t.day<=end);
   if(start>end||!part.length&&coveredDays(start,end)!==dayCount(start,end))continue;
   const v=rollup(part);b.comparison=[v[0],v[1],v[0]-v[1]];
  }
 }
 const explain=`<details class="panel"><summary>Wie werden die Kennzahlen berechnet?</summary><p>Einnahmen und Haushaltsausgaben lassen bekannte eigene Umbuchungen und getrennt erfasstes Sparen aus. Erstattungen mindern die Ausgaben; Stornos bleiben neutral. Der Überschuss ist die Differenz. Die Kontoveränderung ist die Summe der erfassten Kontobuchungen, kein Kontostand. Klicke auf eine Kennzahl für die Buchungen dahinter.</p><p>${transfers.internal} interne Umbuchungsvorgänge (${money(transfers.internalVolume)}), ${transfers.external} eigene externe Umbuchungen (${money(transfers.externalVolume)}). Ein internes Paar zählt auch dann nur einmal, wenn beide Buchungsseiten sichtbar sind.</p></details>`;
 const graph=`<section class="panel"><div class="section-head"><h2>Haushaltsverlauf</h2>${grainPicker}</div>${miniGraph(bins,['Einnahmen','Nettoausgaben','Überschuss'],b=>[...b.totals.slice(0,2),b.totals[0]-b.totals[1]],{lFlow:'household'},compare?[prior[0],prior[1],prior[0]-prior[1]]:null,[{lFlow:'income'},{lFlow:'expense'},{}])}</section>`;
 const measures=categoryAmounts(rows), base=categoryAmounts(baseline);
 const ctx={from,to,rows,baseline,bins,sums,measures,base,compare,complete,priorComplete,provisional};
 if(!detailed){$('content').innerHTML=summary+bills+averagePanel()+explain+graph+`<section class="panel"><div class="section-head"><h2>Was fällt auf?</h2><a class="button" href="#analytics">Zu den Analysen →</a></div>${signals(ctx)}</section>`;return;}
 $('content').innerHTML=summary+`<div class="tabs">${Object.entries({categories:'Kategorien',cost:'Kostenstruktur',merchants:'Händler / Gegenparteien',contracts:'Zahlungen & Verträge',trend:'Verlauf & Vergleich'}).map(([k,v])=>`<button data-analysis-tab="${k}" aria-pressed="${detailsMode===k}">${v}</button>`).join('')}</div>`+({categories:categoryView,cost:costView,merchants:merchantView,contracts:contractView,trend:()=>bills+graph+`<section class="panel"><h2>Auffälligkeiten</h2>${signals(ctx)}</section>`}[detailsMode])(ctx);
}
const cell=(html,key)=>({html,key});
function analysisTable(headers, rows){return `<div class="table-wrap"><table><thead><tr>${headers.map((h,i)=>`<th><button class="text-button" data-analysis-sort="${i}">${esc(h)} <span aria-hidden="true">↕</span></button></th>`).join('')}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>typeof c==='object'?`<td data-key="${esc(c.key)}" data-numeric="${typeof c.key==='number'}">${c.html}</td>`:`<td ${typeof c==='number'?`data-key="${c}" data-numeric="true"`:''}>${c}</td>`).join('')}</tr>`).join('')||`<tr><td colspan="${headers.length}">Keine passenden Daten.</td></tr>`}</tbody></table></div>`;}
function sortAnalysis(button){
 const th=button.closest('th'),table=th.closest('table'),body=table.tBodies[0],index=+button.dataset.analysisSort;
 const rows=[...body.rows];if(!rows.length||rows[0].cells.length<=index)return;
 const dir=th.getAttribute('aria-sort')==='ascending'?-1:1;
 table.querySelectorAll('th[aria-sort]').forEach(t=>{t.removeAttribute('aria-sort');t.querySelector('span').textContent='↕';});
 th.setAttribute('aria-sort',dir===1?'ascending':'descending');button.querySelector('span').textContent=dir===1?'↑':'↓';
 const key=r=>{const c=r.cells[index];return c.dataset.numeric==='true'?+c.dataset.key:c.dataset.key??c.querySelector('select')?.value??c.textContent.trim();};
 rows.sort((a,b)=>{const x=key(a),y=key(b);return dir*(typeof x==='number'&&typeof y==='number'?x-y:String(x).localeCompare(String(y),'de',{numeric:true}));});
 body.append(...rows);
}
function categoryView({from,to,bins,sums,rows:bookings,baseline,compare,complete,priorComplete,provisional}){
 const flow=categoryFlow, measures=categoryAmounts(bookings,flow),base=categoryAmounts(baseline,flow);
 const averages=averageBasis(bookings,from,to);
 const names=[...new Set([...state.categories.filter(k=>flow==='saving'?k==='Finanzen / Sparen & Anlage':k.startsWith('Einnahmen / ')===(flow==='income')&&(flow!=='expense'||k!=='Finanzen / Sparen & Anlage'||measures.has(k)||base.has(k))),...measures.keys(),...base.keys()])];
 const parents=[...new Set(names.map(c=>c.split(' / ')[0]))].sort();
 const rows=new Map();for(const c of names){if(mainCategory&&c.split(' / ')[0]!==mainCategory||catSearch&&!norm(c).includes(norm(catSearch)))continue;
  const key=parentOnly?c.split(' / ')[0]:c, r=rows.get(key)||{cats:[],net:0,prev:0,hasNow:complete,hasPrev:priorComplete};r.cats.push(c);r.hasNow||=measures.has(c);r.hasPrev||=base.has(c);r.net+=measures.get(c)||0;r.prev+=base.get(c)||0;rows.set(key,r);}
 const sorted=[...rows].sort(([a,x],[b,y])=>categorySort==='name'?a.localeCompare(b,'de'):categorySort==='asc'?x.net-y.net:categorySort==='delta'&&compare?(y.net-y.prev)-(x.net-x.prev):y.net-x.net);
 return `<section class="panel"><h2>Kategorien</h2><div class="controls"><label>Finanzbereich<select id="anaCategoryFlow">${opt('expense','Haushaltsausgaben',flow)}${opt('income','Einnahmen',flow)}${opt('saving','Sparen & Anlage',flow)}</select></label>${select('anaMain','Hauptkategorie',parents,mainCategory,'Alle')}<label>Unterkategorie suchen<input id="anaCatSearch" value="${esc(catSearch)}"></label><label class="check"><input id="anaParent" type="checkbox" ${parentOnly?'checked':''}> Nach Hauptkategorie gruppieren</label></div><p class="subtle">Spar- und Anlagebewegungen sind nicht Teil der Haushaltsausgaben. Wähle „Sparen &amp; Anlage“ für diese Beträge. Erkennbare Gebühren bleiben Haushaltsausgaben.</p><p class="subtle">Ø pro Monat für den oben ausgewählten Zeitraum. ${esc(averageNote(averages))}</p>${analysisTable(['Verlauf','Kategorie','Aktueller Zeitraum','Anteil',`Vergleichszeitraum${provisional?' (vorläufig)':''}`,'Unterschied (€)','Unterschied (%)','Ø pro Monat'],sorted.map(([k,r])=>[!parentOnly?`<input aria-label="${esc(k)} im Verlauf" type="checkbox" data-trend-cat="${esc(k)}" ${chosenCategories.includes(k)?'checked':''}>`:'',`<a ${dlink(from,to,{lCats:r.cats,lFlow:flow})}><u>${esc(k)}</u></a>`,r.hasNow?cell(money(r.net),r.net):'–',r.hasNow?cell(fmtPct(r.net,sums[flow==='saving'?2:flow==='income'?0:1]),r.net):'–',compare&&r.hasPrev?cell(money(r.prev),r.prev):'–',compare&&r.hasNow&&r.hasPrev?cell(signed(r.net-r.prev),r.net-r.prev):'–',compare&&r.hasNow&&r.hasPrev&&r.prev>0?cell(fmtPct(r.net-r.prev,r.prev),(r.net-r.prev)/r.prev):'–',r.hasNow&&averages.months?cell(`<a ${dlink(from,to,{lCats:r.cats,lFlow:flow})}>${averageText(r.net,averages)}</a>`,averageValue(r.net,averages)):'–']))}</section>${chosenCategories.length?`<section class="panel"><h2>Ausgewählte Kategorien im Verlauf</h2>${miniGraph(bins,chosenCategories,b=>{const m=categoryAmounts(b.rows,flow);return chosenCategories.map(c=>m.get(c)||0);},{lCats:chosenCategories,lFlow:flow},null,chosenCategories.map(c=>({lCats:[c]})))}</section>`:''}`;
}
function costRing(from,to,values){
 const positive=values.reduce((n,v)=>n+Math.max(0,v),0);let offset=0;
 if(!positive)return '<p>Keine positiven Netto-Kostenanteile für ein Ringdiagramm.</p>';
 return `<div class="cost-ring"><svg viewBox="0 0 120 120" role="group" aria-label="Kostenanteile nach Erstattungen"><circle cx="60" cy="60" r="44" fill="none" stroke="#e8eae9" stroke-width="18"/>${values.map((v,i)=>{
  if(v<=0)return '';const share=v/positive*100, start=offset;offset+=share;
  const gap=Math.min(1.25,share*.25), arc=share-gap;
  const tip={period:`${date(from)} – ${date(to)}`,series:state.costs[i],value:money(v),status:`${fmtPct(v,positive)} der positiven Netto-Kosten`};
  return `<a ${dlink(from,to,{lCost:state.costs[i],lFlow:'expense'})} data-chart-tip="${esc(JSON.stringify(tip))}" aria-label="${esc(state.costs[i])}: ${money(v)}"><title>${esc(state.costs[i])}: ${money(v)}</title><circle class="ring-segment k${i}" cx="60" cy="60" r="44" pathLength="100" stroke-dasharray="${arc} ${100-arc}" stroke-dashoffset="${-start-gap/2}" transform="rotate(-90 60 60)"/></a>`;
 }).join('')}</svg><ul>${values.map((v,i)=>`<li><span class="series-key k${i}"></span> <a ${dlink(from,to,{lCost:state.costs[i],lFlow:'expense'})}>${esc(state.costs[i])} · ${money(v)}${v>0?' · '+fmtPct(v,positive):''}</a></li>`).join('')}</ul>${values.some(v=>v<0)?'<p>Negative Nettoanteile (Erstattungsüberschuss) stehen in der Tabelle; der Ring verteilt nur positive Anteile.</p>':''}</div>`;
}
function costView({from,to,rows,bins,sums,baseline,compare,complete,priorComplete,provisional}){
 const costTotal=(ls,k)=>ls.filter(t=>t.cost===k).reduce((v,t)=>v+financeFlows(t)[1],0);
 const monthly=(k)=>state.series.filter(s=>s.status!='Beendet').reduce((a,s)=>{
  const last=s.ids.map(i=>tx.get(i)).filter(t=>inScope(t,from,to)).at(-1);
  return a+(last?.cost===k?Math.round(-last.cents*s.annual/12):0);
 },0);
 const months=new Set(rows.filter(t=>t.status==='active').map(t=>t.day.slice(0,7))).size;
 const has=(list,k)=>list.some(t=>t.cost===k&&financeFlows(t)[1]);
 const unclear=rows.filter(t=>t.cost==='Unklar'&&financeFlows(t)[1]);
 return `<section class="panel"><h2>Kostenstruktur</h2><p>Durchschnitt je Monat mit erfassten Buchungen (${months}); fehlende Monate zählen nicht als null. Hochrechnungen sind keine Zahlungen.</p><p><a ${dlink(from,to,{lCost:'Unklar',lFlow:'expense'})}><u>${unclear.length} unklare Buchungen · ${money(costTotal(rows,'Unklar'))}</u></a></p>${costRing(from,to,state.costs.map(k=>costTotal(rows,k)))}${analysisTable(['Kostenart','Gezahlt netto','Anteil','Ø je erfasstem Monat',`Vergleichszeitraum${provisional?' (vorläufig)':''}`,'Unterschied (€)' ,'Serien · rechnerisch pro Monat'],state.costs.map(k=>[`<a ${dlink(from,to,{lCost:k,lFlow:'expense'})}><u>${esc(k)}</u></a>`,cell(money(costTotal(rows,k)),costTotal(rows,k)),cell(fmtPct(costTotal(rows,k),sums[1]),costTotal(rows,k)),months?cell(money(costTotal(rows,k)/months),costTotal(rows,k)/months):'–',compare&&(priorComplete||has(baseline,k))?cell(money(costTotal(baseline,k)),costTotal(baseline,k)):'–',compare&&(complete||has(rows,k))&&(priorComplete||has(baseline,k))?cell(signed(costTotal(rows,k)-costTotal(baseline,k)),costTotal(rows,k)-costTotal(baseline,k)):'–',cell(money(monthly(k)),monthly(k))]))}${miniGraph(bins,state.costs,b=>state.costs.map(k=>costTotal(b.rows,k)),{lFlow:'expense'},null,state.costs.map(k=>({lCost:k})))}</section><section class="panel"><h2>Größte Kostentreiber</h2>${analysisTable(['Kategorie','Netto'],[...categoryAmounts(rows)].sort((a,b)=>b[1]-a[1]).slice(0,10).map(([k,v])=>[`<a ${dlink(from,to,{lCats:[k],lFlow:'expense'})}><u>${esc(k)}</u></a>`,cell(money(v),v)]))}</section>`;
}
function merchantView({from,to,rows,bins,baseline,compare}){
 const groups=new Map(), prev=new Map();
 const include=t=>(!merchantFlow||!!financeFlows(t)[merchantFlow==='income'?0:1])&&(!merchantCategory||hCat(t)===merchantCategory);
 for(const t of baseline.filter(include))prev.set(t.merchant,(prev.get(t.merchant)||0)+financeFlows(t)[1]);
 for(const t of rows.filter(include)){if(t.status!=='active')continue;const g=groups.get(t.merchant)||{rows:[],volume:0};g.rows.push(t);g.volume+=Math.abs(t.cents);groups.set(t.merchant,g);}
 const sorted=[...groups].filter(([k,g])=>!merchantSearch||norm(k).includes(norm(merchantSearch))||g.rows.some(t=>norm(t.party).includes(norm(merchantSearch)))).sort(([a,x],[b,y])=>merchantSort==='name'?a.localeCompare(b,'de'):merchantSort==='count'?y.rows.length-x.rows.length:y.volume-x.volume);
 return `<section class="panel"><h2>Händler / Gegenparteien</h2><div class="controls"><label>Finanzbereich<select id="anaMerchantFlow">${opt('','Alle',merchantFlow)}${opt('expense','Haushaltsausgaben',merchantFlow)}${opt('income','Einnahmen',merchantFlow)}</select></label>${select('anaMerchantCategory','Kategorie',[...state.categories,unc,unchecked],merchantCategory,'Alle')}<label>Händler suchen<input id="anaMerchant" value="${esc(merchantSearch)}"></label></div>${analysisTable(['Händler / Grundlage','Buchungen','Einnahmen','Ausgaben netto','Bruttovolumen / Ø','Hauptkategorie','Verlauf / Unterschied zum Vergleichszeitraum (€)'],sorted.map(([k,g])=>{
 const v=rollup(g.rows), cat=[...categoryAmounts(g.rows)].sort((a,b)=>b[1]-a[1])[0]?.[0]||'–';
 return [`<a ${dlink(from,to,{lMerchant:k,lFlow:merchantFlow,lCats:merchantCategory?[merchantCategory]:[]})}><u>${esc(k)}</u></a><br><small>${esc([...new Set(g.rows.map(t=>t.merchant_source))].join(' · '))}</small>`,g.rows.length,cell(money(v[0]),v[0]),cell(money(v[1]),v[1]),cell(`${money(g.volume)} / ${money(g.volume/g.rows.length)}`,g.volume),esc(cat),`<button data-merchant-trend="${esc(k)}">Verlauf</button>${compare?' · '+signed(v[1]-(prev.get(k)||0)):''}`];}))}<div id="merchantTrend"></div></section>`;
}
function contractView({from,to}){
 const eligible=state.series.flatMap(s=>{
  const visible=s.ids.map(i=>tx.get(i)).filter(t=>inScope(t,from,to));
  if(!visible.length)return [];
  const last=visible.at(-1), prev=s.ids.map(i=>tx.get(i)).filter(t=>t.day<last.day).at(-1);
  const delta=prev?prev.cents-last.cents:0;
  return [{...s,date:last.day,last:-last.cents,monthly:Math.round(-last.cents*s.annual/12),yearly:-last.cents*s.annual,
    change:prev&&Math.abs(delta)>=Math.max(100,-prev.cents*.05)?delta:0,changeIds:prev?[prev.id,last.id]:[]}];
 });
 return `<section class="panel"><h2>Wiederkehrende Zahlungen, Abos und Verträge</h2><div class="controls">${select('anaContractFilter','Art',state.series_kinds,contractFilter,'Alle relevanten Arten')}${select('anaContractStatus','Status',['Vorschlag','Bestätigt','Beendet','Abgelehnt'],contractStatus,'Alle außer abgelehnt')}${select('anaContractMerchant','Anbieter',[...new Set(eligible.map(s=>s.merchant))].sort(),contractMerchant,'Alle')}${select('anaContractCadence','Rhythmus',[...new Set(eligible.map(s=>s.cadence))],contractCadence,'Alle')}</div><p>Regelmäßigkeit ist kein Vertragsnachweis. Beträge pro Monat/Jahr sind Hochrechnungen des letzten beobachteten Betrags; das Ausbleiben einer Zahlung bedeutet keine Kündigung. Serienmerkmale beruhen auf der gesamten beobachteten Historie.</p>${analysisTable(['Anbieter · Typ','Status','Rhythmus','Zuletzt','Durchschnitt pro Monat / Jahr','Letzte Änderung','Verlauf / Festlegung'],eligible.filter(s=>(contractFilter?s.kind===contractFilter:s.kind!=='Gelegentliche Zahlung'||contractStatus==='Abgelehnt')&&(contractStatus?s.status===contractStatus:s.status!=='Abgelehnt')&&(!contractMerchant||s.merchant===contractMerchant)&&(!contractCadence||s.cadence===contractCadence)).sort((a,b)=>b.monthly-a.monthly).map(s=>[
 cell(`<button class="text-button" data-contract-trend="${s.id}">${esc(s.merchant)}</button><br>${esc([s.kind,s.product||s.category].filter(Boolean).join(' · '))} · <a ${dlink(from,to,{lIds:s.ids})}><u>Buchungen</u></a>`,s.merchant),esc(s.status),esc(s.cadence),cell(`${date(s.date)} · ${money(s.last)}`,s.date),s.annual?cell(`${money(s.monthly)} / ${money(s.yearly)}`,s.monthly):'–',s.change?cell(`<a ${dlink('','',{lIds:s.changeIds})}><u>${signed(s.change)}</u></a>`,s.change):cell('–',0),`<details><summary>Warum erkannt?</summary>${esc(s.reason)}</details><button data-contract-trend="${s.id}">Verlauf</button> <select aria-label="Art ${esc(s.merchant)}" data-series-kind="${s.id}" ${s.conflict?'disabled':''}>${state.series_kinds.map(k=>opt(k,k,s.kind)).join('')}</select> <select aria-label="Vertragsstatus ${esc(s.merchant)}" data-contract="${esc(s.id)}" ${s.conflict?'disabled':''}>${opt('','Vorschlag',s.status==='Vorschlag'?'':s.status)}${opt('Bestätigt',s.status==='Bestätigt'?'Bestätigt':s.kind==='Abonnement'?'Abo bestätigen':'Vertrag bestätigen',s.status)}${opt('Beendet',s.status==='Beendet'?'Beendet':'Als beendet markieren',s.status)}${opt('Abgelehnt',s.status==='Abgelehnt'?'Abgelehnt':'Ablehnen',s.status)}</select>`]))}<div id="contractTrend"></div></section>`;
}
function signals({from,to,rows,baseline,measures,base,compare,complete,priorComplete,provisional}){
 const changes=compare?[...new Set([...measures.keys(),...base.keys()])].filter(k=>(complete||measures.has(k))&&(priorComplete||base.has(k))).map(k=>[k,(measures.get(k)||0)-(base.get(k)||0)]).filter(([,v])=>Math.abs(v)>=5000):[];
 const drivers=[...changes.filter(([,v])=>v>0).sort((a,b)=>b[1]-a[1]).slice(0,3),...changes.filter(([,v])=>v<0).sort((a,b)=>a[1]-b[1]).slice(0,3)];
 const expenses=rows.filter(t=>financeFlows(t)[1]>0).sort((a,b)=>b.cents-a.cents);
 const median=expenses.length?-expenses[Math.floor(expenses.length/2)].cents:0;
 const outliers=expenses.filter(t=>-t.cents>=Math.max(30000,median*5)).reverse().slice(0,3);
 const series=state.series.filter(s=>s.date>=from&&s.date<=to&&(!ana.account||tx.get(s.ids[0]).account===ana.account)&&(s.change>0||tx.get(s.ids[0]).day>=from&&s.monthly>=5000)).slice(0,5);
 const items=[...drivers.map(([k,v])=>`<a ${dlink(from,to,{lCats:[k],lFlow:'expense'})}><u>${esc(k)}</u></a>: ${signed(v)} gegenüber Vergleich${provisional?' (vorläufig)':''}`),...outliers.map(t=>`<a ${dlink(from,to,{lIds:[t.id]})}><u>${esc(t.merchant)}</u></a>: ${money(-t.cents)} · mindestens 300 € und fünfmal so hoch wie die typische Einzelzahlung`),...series.map(s=>`<a ${dlink('','',{lIds:s.ids})}><u>${esc(s.merchant)}</u></a>: ${s.change>0?`${signed(s.change)} gegenüber letzter Zahlung`:'in diesem Zeitraum erstmals beobachtete Serie'}`)];
 return items.length?`<ul>${items.map(x=>`<li>${x}</li>`).join('')}</ul>`:'<p>Keine auffälligen Veränderungen nach den aktuellen Regeln.</p>';
}
document.addEventListener('click',e=>{
 const periodButton=e.target.closest('[data-period-unit],[data-period-step],[data-period-action]');
 if(periodButton){
  const {periodUnit,periodStep,periodAction}=periodButton.dataset;
  if(periodUnit){ana.anchor=activeAnchor();ana.unit=periodUnit;ana.preset='calendar';}
  if(periodStep){ana.anchor=monthStart(unitStart(activeAnchor(),ana.unit),+periodStep*unitMonths[ana.unit]);ana.preset='calendar';}
  if(periodAction==='current'){ana.anchor=localToday();ana.preset='calendar';}
  if(periodAction==='all')ana.preset='all';
  if(periodAction==='custom'&&ana.preset!=='custom'){[ana.from,ana.to]=period();ana.preset='custom';}
  persistAnalysis();return renderFinance(view()==='analytics');
 }
 const legend=e.target.closest('[data-chart-toggle]');
 if(legend){const key=legend.dataset.chartToggle, visible=legend.getAttribute('aria-pressed')==='true';legend.setAttribute('aria-pressed',String(!visible));
  legend.closest('.chart-widget').querySelectorAll(`[data-series-index="${key}"]`).forEach(el=>el.classList.toggle('series-hidden',visible));return;}
 const sorted=e.target.closest('[data-analysis-sort]');if(sorted)return sortAnalysis(sorted);
 const drill=e.target.closest('[data-analytics-filter]');if(drill){e.preventDefault();filters=JSON.parse(drill.dataset.analyticsFilter);batchSelection.clear();page=0;if(view()==='ledger')ledger();else location.hash='ledger';return;}
 const tab=e.target.closest('[data-analysis-tab]');if(tab){detailsMode=tab.dataset.analysisTab;renderFinance(true);return;}
 const contract=e.target.closest('[data-contract-trend]');if(contract){const s=state.series.find(v=>v.id===contract.dataset.contractTrend),[from,to]=period();const ids=new Set(s.ids), bins=binsFor(from,to,state.tx.filter(t=>ids.has(t.id)&&inScope(t,from,to)));$('contractTrend').innerHTML=`<h3>${esc(s.merchant)}</h3>${miniGraph(bins,['Tatsächliche Zahlungen'],b=>[b.totals[1]],{lIds:s.ids})}<h4>Zahlungshistorie</h4>${analysisTable(['Datum','Betrag'],bins.flatMap(b=>b.rows).sort((a,b)=>b.day.localeCompare(a.day)).map(t=>[cell(`<a ${dlink(t.day,t.day,{lIds:[t.id]})}><u>${date(t.day)}</u></a>`,t.day),cell(money(t.cents),t.cents)]))}`;$('contractTrend').scrollIntoView({block:'nearest'});return;}
 const merchant=e.target.closest('[data-merchant-trend]');if(merchant){const [from,to]=period(), k=merchant.dataset.merchantTrend;const bins=binsFor(from,to,state.tx.filter(t=>inScope(t,from,to)&&t.merchant===k&&(!merchantCategory||hCat(t)===merchantCategory)&&(!merchantFlow||!!financeFlows(t)[merchantFlow==='income'?0:1])));$('merchantTrend').innerHTML=`<h3>${esc(k)}</h3><p><a ${dlink(from,to,{lMerchant:k,lCats:merchantCategory?[merchantCategory]:[],lFlow:merchantFlow})}><u>Alle passenden Buchungen</u></a></p>${analysisTable(['Kategorie','Haushaltsausgaben','Einnahmen'],[...new Set(bins.flatMap(b=>b.rows.map(category)))].map(c=>[esc(c),...['expense','income'].map(flow=>{const v=bins.reduce((n,b)=>n+(categoryAmounts(b.rows,flow).get(c)||0),0);return cell(money(v),v);})]))}${miniGraph(bins,['Einnahmen','Nettoausgaben'],b=>b.totals.slice(0,2),{lMerchant:k,lFlow:merchantFlow,lCats:merchantCategory?[merchantCategory]:[]},null,[{lFlow:'income'},{lFlow:'expense'}])}`;$('merchantTrend').scrollIntoView({block:'nearest'});}
});
document.addEventListener('change',e=>{
 if(!state)return;const {id,value}=e.target;
 if(e.target.matches('[data-chart-style]')){graphStyle=value;localStorage.setItem('kontoblick-chart',value);document.querySelectorAll('[data-chart-style]').forEach(s=>s.value=value);document.querySelectorAll('[data-graph]').forEach(s=>s.dataset.graph=value);return;}
 const globals={anaFrom:'from',anaTo:'to',anaAccount:'account',anaCompare:'compare',anaGrain:'grain',anaAverageMonths:'averageMonths'};
 if(globals[id]){ana[globals[id]]=value;persistAnalysis();return renderFinance(view()==='analytics');}
 if(e.target.dataset.seriesKind)return save({op:'analysis-series-kind',series:e.target.dataset.seriesKind,value});
 if(e.target.dataset.contract)return save({op:'analysis-contract',series:e.target.dataset.contract,value});
 if(e.target.dataset.trendCat){const c=e.target.dataset.trendCat;chosenCategories=e.target.checked?[...chosenCategories,c]:chosenCategories.filter(x=>x!==c);return renderFinance(true);}
 if(id==='anaCategoryFlow'){categoryFlow=value;mainCategory='';chosenCategories=[];}else if(id==='anaContractFilter')contractFilter=value;else if(id==='anaContractStatus')contractStatus=value;else if(id==='anaContractMerchant')contractMerchant=value;else if(id==='anaContractCadence')contractCadence=value;else if(id==='anaMerchantFlow')merchantFlow=value;else if(id==='anaMerchantCategory')merchantCategory=value;else if(id==='anaCatSort')categorySort=value;else if(id==='anaMain')mainCategory=value;else if(id==='anaParent')parentOnly=e.target.checked;else if(id==='anaCatSearch')catSearch=value;else if(id==='anaMerchant')merchantSearch=value;else if(id==='anaMerchantSort')merchantSort=value;else return;
 renderFinance(true);
});