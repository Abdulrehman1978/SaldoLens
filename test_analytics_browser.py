from pathlib import Path
from tempfile import TemporaryDirectory
from http.server import HTTPServer
from contextlib import closing
import subprocess
import threading
import unittest

from finance import ROOT
from review_app import IntegratedHandler, bootstrap, existing_ledger
from review_engine import apply
from review_dashboard import dashboard
from test_finance import A, modern
from test_review import dated
from test_review_browser import find_chrome

SCRIPT=r'''
const wait=async f=>{for(let i=0;i<110;i++){if(f())return;await new Promise(r=>setTimeout(r,35));}throw Error('timeout: '+location.hash);};
const choose=(id,value)=>{const el=document.getElementById(id);if(!el)throw Error(id);el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}));};
const click=s=>{const el=document.querySelector(s);if(!el)throw Error(s);el.click();};
const contains=(sel,text)=>document.querySelector(sel)?.textContent.includes(text);
(async()=>{
 if(location.pathname==='/assistant'){
  await wait(()=>document.querySelector('[data-op=start]'));click('nav a[href="/#analytics"]');return;
 }
 if(sessionStorage.getItem('done')==='yes'){
  await wait(()=>document.querySelector('#periodLabel'));
  if(!document.querySelector('#anaFrom'))throw Error('period lost');
  click('[data-analysis-tab=cost]');await wait(()=>contains('#content','Kostenstruktur'));
  if(!contains('#content','Regelmäßig variabel'))throw Error('cost missing');
  const ring=document.querySelector('.cost-ring a[data-chart-tip]');
  if(!ring||JSON.parse(ring.dataset.chartTip).value!==document.querySelector('.cost-ring + .table-wrap tbody tr:nth-child(2) td:nth-child(2)').textContent)throw Error('ring and table disagree');
  if(getComputedStyle(ring.querySelector('circle')).fill!=='none'||!JSON.parse(ring.dataset.chartTip).status.includes('%'))throw Error('ring center or tooltip');
  const d=await fetch('/api/state').then(r=>r.json());
  if(!d.tx.filter(t=>t.merchant==='Netflix').every(t=>t.cost==='Regelmäßig variabel'&&t.cost_source==='Festgelegt'))throw Error('cost not persisted');
  if(!d.series.some(s=>s.status==='Bestätigt'))throw Error('contract not persisted');
  document.body.dataset.analyticsResult='navigation-ok';return;
 }
 if(location.search==='?restart'){
  const d=await fetch('/api/state').then(r=>r.json());
  if(!d.series.some(s=>s.status==='Bestätigt')||!d.tx.some(t=>t.cost_source==='Festgelegt'))throw Error('data missing after restart');
  document.body.dataset.analyticsResult='restart-ok';return;
 }
 await wait(()=>document.querySelector('#periodLabel'));
 const avg=()=>document.querySelector('#monthlyAverage');
 if(!avg()||document.querySelector('#anaAverageMonths').value!=='12')throw Error('default monthly average');
 for(const n of ['3','6','12','24']){
  choose('anaAverageMonths',n);
  if(!avg().textContent.includes('1 von '+n+' Kalendermonaten'))throw Error('monthly window coverage '+n);
 }
 const averageRange=avg().querySelector('a[data-analytics-filter]').dataset.analyticsFilter;
 for(const unit of ['month','quarter']){
   click(`[data-period-unit=${unit}]`);const start=period()[0];
   click('[data-period-step="-1"]');if(period()[0]>=start)throw Error('previous '+unit);
   click('[data-period-step="1"]');if(period()[0]!==start)throw Error('next '+unit);
 }
 click('[data-period-unit=year]');if(!document.querySelector('#periodLabel').textContent.match(/^\d{4}$/))throw Error('year label');
 const bar=document.querySelector('.period-control'), heading=document.querySelector('main h1');
 if(bar.getBoundingClientRect().top<heading.getBoundingClientRect().bottom||bar.scrollWidth>bar.clientWidth+1)throw Error('period filter layout');
 const originalDate=Date, originalRows=state.tx, originalPeriods=state.periods, originalAna={...ana};
 try{
  window.Date=class extends originalDate{constructor(...args){super(...(args.length?args:['2026-11-20T12:00:00']));}};
  ana.preset='calendar';ana.unit='month';ana.anchor='2026-11-20';ana.account='';ana.compare='previous';
  const [from,to]=period(),previous=comparisonPeriod(from,to);
  if(to!=='2026-11-20'||previous.join()!=='2026-10-01,2026-10-20')throw Error('November/October alignment');
  const base=originalRows.find(t=>t.category==='Freizeit / Abos');
  state.tx=[{...base,day:'2026-11-03',analysis_amounts:[0,2000,0,-2000]},{...base,day:'2026-10-03',analysis_amounts:[0,1200,0,-1200]},{...base,day:'2026-10-25',analysis_amounts:[0,5500,0,-5500]}];
  state.periods=[];detailsMode='categories';renderFinance(true);
  const values=()=>[...[...document.querySelectorAll('#content tbody tr')].find(tr=>tr.textContent.includes('Freizeit / Abos')).cells].map(c=>c.dataset.key);
  if(values()[4]!=='1200'||values()[5]!=='800'||!contains('#content','Vorläufiger Vergleich'))throw Error('provisional observed values');
  click('[data-analysis-tab=cost]');
  const costRow=[...document.querySelectorAll('#content tbody tr')].find(tr=>tr.cells[0].textContent.trim()==='Fixkosten');
  if(costRow.cells[4].dataset.key!=='1200'||costRow.cells[5].dataset.key!=='800')throw Error('cost comparison');
  state.periods=state.accounts.map(account=>({account,start:'2026-10-01',end:'2026-11-20'}));detailsMode='categories';renderFinance(true);
  if(values()[5]!=='800'||contains('#content','Vorläufiger Vergleich'))throw Error('fully covered comparison');
 }finally{window.Date=originalDate;state.tx=originalRows;state.periods=originalPeriods;ana=originalAna;renderFinance(false);}
 if(avg().querySelector('a[data-analytics-filter]').dataset.analyticsFilter!==averageRange)throw Error('average period changed with calendar');
 click('[data-period-action=all]');if(period()[0]!==state.tx.at(-1).day||period()[1]!==state.tx[0].day)throw Error('entire range');
 window.stateFixtureTransfer=state.links;
 state.links=[{a:state.tx[0].id,b:state.tx[1].id,kind:'transfer'}];
 const transfer=transferSummary(state.tx.slice(0,2));
 if(transfer.internal!==1||transfer.volume!==Math.abs(state.tx[0].cents))throw Error('transfer counted twice');
 state.links=window.stateFixtureTransfer;
 click('[data-period-action=custom]');choose('anaFrom','2025-01-01');choose('anaTo','2025-06-30');
 if(!document.querySelector('.analysis-plot svg'))throw Error('chart missing');
 const [f,t]=period();const inPeriod=state.tx.filter(r=>r.day>=f&&r.day<=t);
 for(const interval of ['day','week','month','quarter','year']){
   choose('anaGrain',interval);
   const b=binsFor(f,t,inPeriod);
   if(b.reduce((n,x)=>n+x.rows.length,0)!==inPeriod.length||JSON.stringify(b.reduce((acc,x)=>acc.map((v,i)=>v+x.totals[i]),[0,0,0,0]))!==JSON.stringify(rollup(inPeriod)))throw Error('interval sum '+interval);
 }
 if(!contains('#content','Keine Vergleichsdaten erfasst.'))throw Error('missing coverage guard');
 const before=document.querySelector('.metric strong').textContent;
 choose('anaTo','2025-02-28');if(before===document.querySelector('.metric strong').textContent)throw Error('period did not update totals');
 choose('anaTo','2025-01-31');choose('anaGrain','auto');
 if(document.querySelectorAll('.analysis-plot svg a').length<4)throw Error('month automatic cadence');
 const graph=document.querySelector('[data-graph]'),links=graph.querySelectorAll('a');
 const tooltip=links[0].querySelector('title').textContent;
 const toggle=document.querySelector('[data-chart-style]');toggle.value='line';toggle.dispatchEvent(new Event('change',{bubbles:true}));
 const legend=document.querySelector('[data-chart-toggle="0"]');legend.click();
 if(!links[0].classList.contains('series-hidden'))throw Error('legend did not hide series');legend.click();
 links[0].dispatchEvent(new FocusEvent('focusin',{bubbles:true}));
 if(!document.querySelector('.chart-tooltip strong')?.textContent.includes('Einnahmen')||JSON.parse(links[0].dataset.analyticsFilter).lFlow!=='income')throw Error('series tooltip or drilldown');
 if(graph.dataset.graph!=='line'||!graph.querySelector('.chart-line')||links[0].querySelector('title').textContent!==tooltip||!links[0].dataset.analyticsFilter)throw Error('chart style lost values or drilldown');
 choose('anaFrom',monthStart(localToday(),-11));choose('anaTo',localToday());choose('anaGrain','month');
 const [recentFrom,recentTo]=period();
 const months=binsFor(recentFrom,recentTo,[]);
 if(months.length!==12||months.at(-1).to!==localToday())throw Error('last twelve months');
 const fixture={status:'active',analysis_amounts:[1000,500,0,500]};
 const probeDates=[monthStart(recentTo,-4),monthStart(recentTo,-3),monthStart(recentTo,-2),monthStart(recentTo,-1),monthStart(recentTo)];
 const probe=probeDates.map((s,i)=>({from:s,to:i===4?recentTo:addDays(monthStart(s,1),-1),label:s,complete:i<2,rows:i===3?[]:[fixture]}));
 const el=document.createElement('div');el.innerHTML=miniGraph(probe,['Einnahmen','Ausgaben','Überschuss'],b=>b.rows.length?[1000,500,500]:[0,0,0],{lFlow:'household'});
 if(!el.querySelector('.chart-line:not(.chart-partial)').getAttribute('d').includes(' L')||!el.querySelector('.chart-line.chart-partial').getAttribute('d').includes(' L'))throw Error('missing line segments');
 const items=[...el.querySelectorAll('svg a')];
 if(items.length!==12||!items.at(-1).querySelector('.chart-dot.chart-partial')||!items.at(-1).querySelector('title').textContent.includes('Möglicherweise')||!items.at(-1).dataset.analyticsFilter)throw Error('gaps or current month status');
 choose('anaFrom','2025-01-01');choose('anaTo','2025-01-31');choose('anaGrain','auto');
 const axis=[...document.querySelectorAll('.analysis-plot svg text[text-anchor=middle]')].map(el=>el.getBoundingClientRect());
 if(axis.some((r,i)=>i&&r.left<axis[i-1].right))throw Error('overlapping axis labels');
 if(!document.querySelector('.analysis-plot svg a title')?.textContent.includes('Zeitraum erfasst'))throw Error('tooltip lacks data status');
 choose('anaGrain','month');if(!document.querySelector('.single-period'))throw Error('single period presentation');
 choose('anaTo','2025-06-30');
 document.querySelector('nav a[href="#analytics"]').click();await wait(()=>document.querySelector('#anaMain'));
 choose('anaCategoryFlow','saving');
 const savings=[...document.querySelectorAll('#content tbody tr')].find(r=>r.textContent.includes('Finanzen / Sparen & Anlage'));
 if(savings?.cells[2].dataset.key!=='7300208')throw Error('saving category disagrees with reference');
 savings.querySelector('a').click();await wait(()=>contains('#ledgerSummary','2 Treffer'));
 if(!contains('#ledgerSummary','73.002,08'))throw Error('saving drilldown total');
 click('nav a[href="#analytics"]');await wait(()=>document.querySelector('#anaCategoryFlow'));
 choose('anaCategoryFlow','income');
 const salary=[...document.querySelectorAll('#content tbody tr')].find(r=>r.textContent.includes('Einnahmen / Gehalt'));
 if(+salary.cells[7].dataset.key!==150000/4)throw Error('income monthly average');
 choose('anaCategoryFlow','expense');choose('anaMain','Freizeit');
 const abo=[...document.querySelectorAll('#content tbody tr')].find(r=>r.textContent.includes('Freizeit / Abos'));
 if(+abo.cells[7].dataset.key!==5000/4||JSON.parse(abo.cells[7].querySelector('a').dataset.analyticsFilter).lFlow!=='expense')throw Error('expense monthly average or drilldown');
 const avgSort=document.querySelector('[data-analysis-sort="7"]');avgSort.click();if(avgSort.closest('th').getAttribute('aria-sort')!=='ascending')throw Error('monthly sort');
 if(!contains('#content','Vergleichszeitraum')||!contains('#content','Unterschied (€)'))throw Error('comparison columns');
 const sort=document.querySelector('[data-analysis-sort="2"]');sort.click();
 const keys=[...sort.closest('table').tBodies[0].rows].map(r=>+r.cells[2].dataset.key);
 if(keys.some((x,i)=>i&&x<keys[i-1]))throw Error('analysis sort not numeric');
 sort.click();if(sort.closest('th').getAttribute('aria-sort')!=='descending')throw Error('sort toggle');
 const cat=[...document.querySelectorAll('[data-analytics-filter]')].find(a=>a.textContent.includes('Freizeit / Abos'));
 cat.click();await wait(()=>document.querySelector('#ledgerSummary'));
 if(!contains('#ledgerSummary','4 Treffer'))throw Error('wrong category drilldown');
 choose('lMerchant','Netflix');choose('lMin','9');
 click('[data-sort=cents]');click('[data-sort=cents]');
 const dates=[...document.querySelectorAll('#ledgerResults tbody tr')].map(tr=>tr.cells[1].textContent);
 if(dates.length!==4||!dates[0].includes('04.'))throw Error('filtered sort failed');
 let captured;
 URL.createObjectURL=b=>{captured=b;return 'blob:fixture';};
 const originalClick=HTMLAnchorElement.prototype.click;HTMLAnchorElement.prototype.click=function(){};
 click('[data-do=ledger-export]');const csv=await captured.text();HTMLAnchorElement.prototype.click=originalClick;
 if(csv.split('\r\n').length!==5||csv.includes('Gehalt'))throw Error('CSV filter');
 click('#visibleSelect');if(!contains('#batchCount','4 ausgewählt'))throw Error('selection failed');
 click('[data-do=batch-open]');choose('batchField','cost');choose('batchTarget','Regelmäßig variabel');
 await wait(()=>!document.querySelector('#batchApply button').disabled);document.querySelector('#batchApply').requestSubmit();
 await wait(()=>!document.querySelector('#details').open&&contains('#ledgerResults','Festgelegt'));
 click('nav a[href="#analytics"]');await wait(()=>document.querySelector('[data-analysis-tab=contracts]'));
 click('[data-analysis-tab=contracts]');choose('anaContractFilter','Abonnement');click('[data-contract-trend]');
 if(!document.querySelector('#contractTrend .analysis-plot'))throw Error('contract trend');
 const field=document.querySelector('[data-contract]');if(!field)throw Error('series missing');
 field.value='Bestätigt';field.dispatchEvent(new Event('change',{bubbles:true}));
 await wait(()=>document.querySelector('[data-contract]')!==field&&contains('#notice','Gespeichert')&&document.querySelector('[data-contract]')?.value==='Bestätigt');
 if([...document.querySelector('#anaContractStatus').options].some(o=>o.value==='Zu klären'))throw Error('obsolete contract status');
 if(document.querySelector('[data-contract]').selectedOptions[0].textContent!=='Bestätigt')throw Error('status display mismatch');
 sessionStorage.setItem('done','yes');click('nav a[href="#assistant"]');
 await wait(()=>document.querySelector('#qaHome [data-qa=scope]'));
 location.replace('/?verify#analytics');
})().catch(e=>document.body.dataset.analyticsResult=e.message);
'''


class AnalyticsBrowser(unittest.TestCase):
    @unittest.skipUnless(find_chrome(),'Chrome nicht verfügbar')
    def test_analytics_flow_cost_contract_and_restart(self):
        class Fixture(IntegratedHandler):
            def do_GET(self):
                path=self.path.split('?',1)[0]
                if path in ('/','/assistant') and self.allowed():
                    html=(ROOT/'web'/('index.html' if path=='/' else 'review.html')).read_bytes()
                    html=html.replace(b'</head>',b'<script defer src="/analysis-test.js"></script></head>')
                    self.send(200,html,'text/html; charset=utf-8')
                elif path=='/analysis-test.js' and self.allowed(): self.send(200,SCRIPT.encode(),'text/javascript')
                else: super().do_GET()
        with TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root=Path(tmp)
            for width in (540,1280):
                with self.subTest(width=width):
                    tmpdir=root/str(width);tmpdir.mkdir(); path=tmpdir/'review.sqlite3'
                    def at(month, amount, **fields): return dated(amount,3,**fields).replace('03.01.2025',f'03.{month:02}.2025')
                    (tmpdir/'one.csv').write_bytes(modern(A,*(at(m,str(-10-m),party='Netflix',memo='Abo') for m in range(1,5)),at(4,'1000',memo='Gehalt'),at(1,'500',memo='Gehalt'),at(2,'-49970',party='DKB',memo='ETF'),at(4,'-23032,08',party='DKB',memo='Anlage')))
                    bootstrap(path,tmpdir)
                    with closing(existing_ledger(path)) as db:
                        rows=dashboard(db)['tx']
                        apply(db,dict(op='classify',ids=[t['id'] for t in rows if t['party']=='Netflix'],category='Freizeit / Abos'))
                        apply(db,dict(op='classify',ids=[t['id'] for t in rows if t['party']=='DKB'],category='Finanzen / Sparen & Anlage'))
                        apply(db,dict(op='classify',ids=[t['id'] for t in rows if t['cents']>0],category='Einnahmen / Gehalt'))
                    for route,expected in [('/','navigation-ok'),('/?restart','restart-ok')]:
                        with HTTPServer(('127.0.0.1',0),Fixture) as server:
                            server.db_path=path
                            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                            try:
                                p=subprocess.run([str(find_chrome()),'--headless','--disable-gpu','--disable-background-networking','--no-first-run',f'--window-size={width},850',f'--user-data-dir={tmpdir / "chrome"}', '--virtual-time-budget=11000','--dump-dom',f'http://127.0.0.1:{server.server_port}{route}'],capture_output=True,timeout=35)
                                result=p.stdout.decode(errors='replace')
                                import re
                                self.assertIn(f'data-analytics-result="{expected}"',result, re.findall(r'data-analytics-result="[^"]*"',result))
                            finally:
                                server.shutdown();thread.join()
