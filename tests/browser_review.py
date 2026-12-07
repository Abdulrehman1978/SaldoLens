"""Optional Chrome smoke test of the guided flow, using synthetic data only."""
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from http.server import HTTPServer

from finance import ROOT
from review_app import IntegratedHandler, ReviewHandler, bootstrap, existing_ledger
from review_engine import apply, dataset
from contextlib import closing
from .test_finance import A, modern
from .test_review import dated

SCRIPT = '''
const wait = async check => {
  for(let i=0;i<100;i++){if(check())return; await new Promise(r=>setTimeout(r,30));}
  throw Error('timeout');
};
(async()=>{
  const progress=()=>document.querySelector('#progressPanel h2').textContent;
  const started=performance.now();
  await wait(()=>document.querySelector('[data-op=start]'));
  if(document.querySelector('#work').textContent.includes('Optionale automatische Übernahme'))throw Error('technical panel still visible');
  if(document.querySelector('.task-grid').children.length!==4||!document.querySelector('.task-grid a[href="/?status=reviewed#ledger"]'))throw Error('task overview missing');
  document.querySelector('[data-task=batches]').click();
  const form=document.querySelector('#categoryForm');
  if(form.querySelectorAll('input:checked').length!==2)throw Error('outlier must be excluded');
  if(!document.querySelector('#work').textContent.includes('Ausnahme'))throw Error('missing outlier marker');
  const master=form.querySelector('[data-select-all]');
  const rows=[...form.querySelectorAll('[name=include]')];
  const submit=form.querySelector('[data-submit]');
  const count=n=>{if(!submit.textContent.trim().startsWith(n+' ')||submit.disabled!==(n===0))throw Error('wrong submit count');};
  if(!master.indeterminate)throw Error('expected mixed state');
  count(2);
  master.click();count(0);
  rows.find(r=>!r.hasAttribute('data-selection-exception')).click();count(1);
  if(!master.indeterminate)throw Error('individual selection must update mixed state');
  master.click();count(2);
  if(rows.find(r=>r.hasAttribute('data-selection-exception')).checked)throw Error('bulk selected outlier');
  form.querySelector('[data-select-exceptions]').click();count(3);
  if(master.indeterminate||!master.checked)throw Error('expected fully checked state');
  rows.find(r=>r.hasAttribute('data-selection-exception')).click();count(2);
  document.body.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true}));
  await wait(()=>progress().startsWith('2 von 3'));
  if(document.querySelector('#categoryForm input:checked').value===form.querySelector('input:checked').value)throw Error('no advance');
  document.body.dispatchEvent(new KeyboardEvent('keydown',{key:'u',bubbles:true}));
  await wait(()=>progress().startsWith('0 von 3'));
  document.querySelector('.card-pos [data-op=defer]').click();
  await wait(()=>document.querySelector('.card-pos')?.textContent.includes('ZUVOR ÜBERSPRUNGENE AUFGABEN'));
  if(!document.querySelector('#progressPanel').textContent.includes('3 übersprungen'))throw Error('skip not persisted in progress');
  document.querySelector('[data-op=resume]').click();
  await wait(()=>document.querySelector('#progressPanel').textContent.includes('0 übersprungen'));
  document.querySelector('[data-op=home]').click();
  document.querySelector('[data-task=batches]').click();
  if(!document.querySelector('#categoryForm'))throw Error('resumed group missing');
  const fixture=document.createElement('div');
  fixture.innerHTML=`<form>${groupSelection.format('bestätigen')}<div class="table-wrap">${Array.from({length:2500},(_,i)=>`<div><input type="checkbox" name="include" value="${i}" ${i===2498?'data-selection-exception':''}></div>`).join('')}</div><button type="button" data-submit data-singular="Paar" data-plural="Paare"></button></form><form>${groupSelection.format('übernehmen')}<input type="checkbox" name="include" checked><button type="button" data-submit data-singular="Buchung" data-plural="Buchungen"></button></form>`;
  document.body.append(fixture);groupSelection.init(fixture);
  const [big, other]=fixture.querySelectorAll('form');
  big.querySelector('[data-select-all]').click();
  if(!big.querySelector('[value="2499"]').checked||big.querySelector('[value="2498"]').checked)throw Error('large scroll list selection');
  if(!big.querySelector('[data-submit]').textContent.startsWith('2499 '))throw Error('large list count');
  big.querySelector('[data-select-all]').click();
  if(!other.querySelector('[name=include]').checked)throw Error('another form changed');
  document.body.dataset.browserResult='workflow-ok';
  document.body.dataset.syntheticMs=Math.round(performance.now()-started);
})().catch(e=>document.body.dataset.browserResult=e.message);
'''


def find_chrome():
    candidates = [Path(os.environ[k])/'Google/Chrome/Application/chrome.exe' for k in
                  ('ProgramFiles','ProgramFiles(x86)','LOCALAPPDATA') if os.environ.get(k)]
    if os.environ.get('CHROME_BIN'): candidates.insert(0,Path(os.environ['CHROME_BIN']))
    return next((p for p in candidates if p.is_file()),None)


BOOKING_SCRIPT = '''
const wait = async check => {
  for(let i=0;i<120;i++){if(check())return; await new Promise(r=>setTimeout(r,40));}
  throw Error('timeout');
};
(async()=>{
  if(location.pathname==='/assistant'){
    await wait(()=>document.querySelector('a[href="/?status=reviewed#ledger"]'));
    document.querySelector('a[href="/?status=reviewed#ledger"]').click();return;
  }
  await wait(()=>document.querySelector('#lStatus'));
  if(location.hash!=='#ledger'||document.querySelector('#lStatus').value!=='Geprüft')throw Error('review status navigation');
  const yes=()=>document.querySelector('#batchCount').textContent;
  document.querySelector('#visibleSelect').click();if(!yes().startsWith('40 ausgewählt'))throw Error('first page');
  document.querySelector('[data-page="1"]').click();
  if(!yes().startsWith('40 ausgewählt · 0'))throw Error('page retention');
  document.querySelector('#visibleSelect').click();if(!yes().startsWith('45 ausgewählt'))throw Error('second page');
  [...document.querySelectorAll('#ledgerResults [data-open]')].find(b=>b.closest('tr').cells[4].textContent==='Ausgabe').click();
  const category=document.querySelector('#catEdit');
  if(!category||[...category.options].some(o=>o.value.startsWith('Einnahmen / ')))throw Error('expense single category options');
  document.querySelector('#details [data-do=close]').click();
  const type=document.querySelector('#lType'); type.value='Umbuchung';type.dispatchEvent(new Event('change',{bubbles:true}));
  if(document.querySelectorAll('[data-booking-select]').length!==2||!yes().startsWith('0 ausgewählt'))throw Error('type filter');
  document.querySelector('[data-do=batch-filtered]').click();if(!yes().startsWith('2 ausgewählt'))throw Error('filtered transfer selection');
  document.querySelector('[data-do=batch-open]').click();
  const lockedTarget=document.querySelector('#batchTarget');lockedTarget.value='';lockedTarget.dispatchEvent(new Event('change',{bubbles:true}));
  await wait(()=>document.querySelector('#batchPreview h3')?.textContent.startsWith('0 von 2'));
  if(!document.querySelector('#batchApply button').disabled||!document.querySelector('#batchPreview details'))throw Error('locked transfers not protected');
  document.querySelector('#details [data-do=close]').click();
  type.value='Ausgabe';type.dispatchEvent(new Event('change',{bubbles:true}));
  document.querySelector('[data-do=batch-filtered]').click();
  if(!yes().startsWith('43 ausgewählt'))throw Error('filtered expense selection');
  document.querySelector('[data-do=batch-open]').click();
  if([...document.querySelector('#batchTarget').options].some(o=>o.value.startsWith('Einnahmen / ')))throw Error('expense batch category options');
  const target=document.querySelector('#batchTarget');target.value='Alltag / Shopping';target.dispatchEvent(new Event('change',{bubbles:true}));
  await wait(()=>!document.querySelector('#batchApply button').disabled);
  if(!document.querySelector('#batchPreview h3').textContent.startsWith('43 von 43'))throw Error('preview count');
  document.querySelector('#batchApply').requestSubmit();
  await wait(()=>!document.querySelector('#details').open&&document.querySelector('#ledgerResults').textContent.includes('Alltag / Shopping'));
  if(!yes().startsWith('0 ausgewählt')||document.querySelector('[data-booking-select]:checked'))throw Error('saved selection persisted');
  window.confirm=()=>true;document.querySelector('[data-do=batch-undo]').click();
  await wait(()=>!document.querySelector('#ledgerResults').textContent.includes('Alltag / Shopping'));
  document.querySelector('[data-do=batch-filtered]').click();
  document.querySelector('[data-do=batch-open]').click();
  const taxField=document.querySelector('#batchField');taxField.value='tax';taxField.dispatchEvent(new Event('change',{bubbles:true}));
  const taxTarget=document.querySelector('#batchTarget');taxTarget.value='Gesundheit';taxTarget.dispatchEvent(new Event('change',{bubbles:true}));
  await wait(()=>document.querySelector('#batchApply button').textContent==='43 Steuerkennzeichen ändern');
  document.querySelector('#batchApply').requestSubmit();await wait(()=>!document.querySelector('#details').open);
  const taxes=await fetch('/api/state').then(r=>r.json());if(taxes.tx.filter(t=>t.tax_status==='confirmed').length!==43)throw Error('tax batch missing');
  if(!yes().startsWith('0 ausgewählt'))throw Error('tax selection persisted');
  document.querySelector('[data-do=batch-undo]').click();
  await wait(()=>document.querySelector('#notice')?.textContent.includes('Gespeichert'));
  document.querySelector('[data-do=batch-filtered]').click();
  document.querySelector('[data-do=batch-open]').click();
  const field=document.querySelector('#batchField');field.value='type';field.dispatchEvent(new Event('change',{bubbles:true}));
  if(!document.querySelector('#batchApply button').disabled)throw Error('account required');
  const own=document.querySelector('#batchOwn');own.value='Mein Depot';own.dispatchEvent(new Event('input',{bubbles:true}));
  await wait(()=>document.querySelector('#batchApply button').textContent==='43 Umbuchungen bestätigen');
  if(document.querySelector('#batchApply input'))throw Error('obsolete confirmation checkbox');
  document.querySelector('#batchApply').requestSubmit();
  await wait(()=>!document.querySelector('#details').open&&document.querySelectorAll('[data-booking-select]').length===0);
  document.querySelector('[data-do=batch-undo]').click();
  await wait(()=>document.querySelectorAll('[data-booking-select]').length===40);
  const filter=document.querySelector('#lStatus');filter.value='Offen';filter.dispatchEvent(new Event('change',{bubbles:true}));
  await wait(()=>document.querySelectorAll('[data-booking-select]').length===2);
  const first=document.querySelector('[data-booking-select]');const firstId=+first.dataset.bookingSelect;first.click();
  const edit=async value=>{
    document.querySelector('[data-do=batch-open]').click();
    const t=document.querySelector('#batchTarget');t.value=value;t.dispatchEvent(new Event('change',{bubbles:true}));
    await wait(()=>!document.querySelector('#batchApply button').disabled);
    document.querySelector('#batchApply').requestSubmit();await wait(()=>!document.querySelector('#details').open);
  };
  await edit('Alltag / Shopping');await wait(()=>document.querySelectorAll('[data-booking-select]').length===1);
  if(!yes().startsWith('0 ausgewählt'))throw Error('filtered-out booking kept selected');
  document.querySelector('[data-booking-select]').click();await edit('Alltag / Lebensmittel');
  const final=await fetch('/api/state').then(r=>r.json());
  if(final.tx.find(r=>r.id===firstId).category!=='Alltag / Shopping')throw Error('invisible booking was edited again');
  document.body.dataset.browserResult='booking-tools-ok';
})().catch(e=>document.body.dataset.browserResult=e.message);
'''


ETF_SCRIPT = '''
(async()=>{
 const wait=async f=>{for(let i=0;i<100;i++){if(f())return;await new Promise(r=>setTimeout(r,40));}throw Error('timeout');};
 await wait(()=>document.querySelector('[data-task=batches]'));
 if(location.search==='?restart'){
   const view=await fetch('/api/state').then(r=>r.json());
   if(view.income!==500000||view.tx.filter(t=>t.external_transfer).length!==3)throw Error('transfer not persisted on restart');
   document.querySelector('#undo').click();await wait(()=>document.querySelector('#progressPanel h2').textContent.startsWith('0 von 4'));
   const restored=await fetch('/api/state').then(r=>r.json());
   if(restored.income!==2000000||restored.tx.some(t=>t.external_transfer))throw Error('undo did not restore totals');
   document.body.dataset.browserResult='restart-undo-ok';return;
 }
 document.querySelector('[data-task=batches]').click();
 const type=document.querySelector('#actualType');if(!type)throw Error('group lacks transaction type');
 const formFields=document.querySelector('#categoryForm');
 const category=formFields.elements.category,tax=formFields.elements.tax,normal=document.querySelector('#normalConfirm');
 const after=(a,b)=>Boolean(a.compareDocumentPosition(b)&Node.DOCUMENT_POSITION_FOLLOWING);
 if(!after(formFields.querySelector('table'),type)||!after(type,category)||!after(category,tax)||!after(tax,normal)||!after(normal,document.querySelector('#transferEditor')))throw Error('editing controls are out of order');
 if([...category.options].some(o=>!['','__choose','__transfer'].includes(o.value)&&!o.value.startsWith('Einnahmen / ')))throw Error('income category options');
 category.value='Einnahmen / Kapital';tax.value='Sonstiges';
 const change=value=>{type.value=value;type.dispatchEvent(new Event('change',{bubbles:true}));};
 change('transfer');
 if(!category.disabled||!tax.disabled||category.selectedOptions[0].textContent!=='Keine Kategorie erforderlich'||!normal.hidden)throw Error('transfer editor disabled state');
 change('normal');
 if(category.disabled||tax.disabled||normal.hidden||category.value!=='Einnahmen / Kapital'||tax.value!=='Sonstiges')throw Error('normal editor state was lost');
 change('transfer');
 const group=[...document.querySelectorAll('#categoryForm input[name=include]')];if(group.length!==4)throw Error('not a four-booking ETF group');
 group[0].click();
 if(!document.querySelector('#transferSelection').textContent.startsWith('3 ausgewählt'))throw Error('live transfer count');
 const ext=document.querySelector('#externalTransfer'), input=ext.elements.own_account, button=document.querySelector('#confirmExternal');
 const write=value=>{input.value=value;input.dispatchEvent(new Event('input',{bubbles:true}));};
 if(!button.disabled)throw Error('account required');
 write('   ');if(!button.disabled)throw Error('whitespace account accepted');
 write('Eigenes ETF-Depot');if(button.disabled||button.textContent!=='3 Umbuchungen bestätigen')throw Error('wrong selected count');
 const summary=document.querySelector('#transferSummary');
 if(!summary.textContent.includes('Eigenes ETF-Depot')||!summary.textContent.includes('15.000')||!summary.textContent.includes('keine Gegenbuchung'))throw Error('summary missing');
 const bounds=[input,summary,button].map(n=>n.getBoundingClientRect());
 if(bounds.some(x=>x.left<0||x.right>innerWidth)||bounds[0].bottom>bounds[1].top||bounds[1].bottom>bounds[2].top)throw Error('transfer layout overlap or overflow');
 ext.requestSubmit();
 await wait(()=>document.querySelector('#progressPanel h2').textContent.startsWith('3 von 4'));
 const view=await fetch('/api/state').then(r=>r.json());
 if(view.total!==4||view.income!==500000||view.tx.filter(t=>t.external_transfer).length!==3)throw Error('wrong ETF totals');
 document.querySelector('[data-op=home]').click();document.querySelector('[data-task=clarify]').click();
 const singleType=document.querySelector('#actualType');singleType.value='transfer';singleType.dispatchEvent(new Event('change',{bubbles:true}));
 const single=document.querySelector('#externalTransfer');single.elements.own_account.value='Eigenes ETF-Depot';single.elements.own_account.dispatchEvent(new Event('input',{bubbles:true}));
 const check=document.querySelector('#categoryForm input[name=include]');check.click();
 if(!document.querySelector('#confirmExternal').disabled)throw Error('empty selection accepted');
 check.click();if(document.querySelector('#confirmExternal').textContent!=='1 Umbuchung bestätigen')throw Error('single count');
 single.requestSubmit();await wait(()=>document.querySelector('#progressPanel h2').textContent.startsWith('4 von 4'));
 document.querySelector('#undo').click();await wait(()=>document.querySelector('#progressPanel h2').textContent.startsWith('3 von 4'));
 document.body.dataset.browserResult='etf-transfer-ok';
})().catch(e=>document.body.dataset.browserResult=e.message);
'''


CSV_FOCUS_SCRIPT = """
(function checkFocus() {
  if (!document.querySelector('#progressPanel h2')) {
    setTimeout(checkFocus, 50);
    return;
  }
  const input = document.querySelector('#csv');
  const label = input.closest('.import');
  input.focus({preventScroll: true});
  input.scrollIntoView({block: 'nearest'});
  const bounds = label.getBoundingClientRect();
  const outline = getComputedStyle(label);
  const edge = parseFloat(outline.outlineWidth) + parseFloat(outline.outlineOffset);
  const visible = bounds.top - edge >= 0 && bounds.bottom + edge <= innerHeight;
  document.body.dataset.browserResult =
    document.activeElement === input && outline.outlineStyle !== 'none' && visible
      ? 'csv-focus-visible'
      : `csv-focus-clipped: ${Math.round(bounds.top)}–${Math.round(bounds.bottom)} of ${innerHeight}`;
})();
"""


class BrowserTest(unittest.TestCase):
    @unittest.skipUnless(find_chrome(), 'Chrome nicht verfügbar: CHROME_BIN setzen')
    def test_csv_focus_indicator_visible_in_short_window(self):
        class FixtureHandler(IntegratedHandler):
            def do_GET(self):
                if self.path == '/assistant' and self.allowed():
                    script = b'<script defer src="/csv-focus-test.js"></script>'
                    html = (ROOT / 'web/review.html').read_bytes().replace(b'</head>', script + b'</head>')
                    self.send(200, html, 'text/html; charset=utf-8')
                elif self.path == '/csv-focus-test.js' and self.allowed():
                    self.send(200, CSV_FOCUS_SCRIPT.encode(), 'text/javascript')
                else:
                    super().do_GET()

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root = Path(folder)
            with HTTPServer(('127.0.0.1', 0), FixtureHandler) as server:
                server.db_path = root / 'synthetic.sqlite3'
                bootstrap(server.db_path, root)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    result = subprocess.run([
                        str(find_chrome()), '--headless', '--disable-gpu', '--disable-background-networking',
                        '--no-first-run', '--window-size=1280,360', f'--user-data-dir={root / "chrome"}',
                        '--virtual-time-budget=3000', '--dump-dom', f'http://127.0.0.1:{server.server_port}/assistant',
                    ], capture_output=True, timeout=30)
                    dom = result.stdout.decode(errors='replace')
                    self.assertIn('data-browser-result="csv-focus-visible"', dom)
                finally:
                    server.shutdown()
                    thread.join()

    @unittest.skipUnless(find_chrome(),'Chrome nicht verfügbar: CHROME_BIN setzen')
    def test_etf_group_external_transfer_with_preview_and_exception(self):
        class FixtureHandler(IntegratedHandler):
            def do_GET(self):
                if self.path.split('?',1)[0]=='/assistant' and self.allowed():
                    html=(ROOT/'web/review.html').read_bytes().replace(b'</head>',b'<script defer src="/etf-test.js"></script></head>')
                    self.send(200,html,'text/html; charset=utf-8')
                elif self.path=='/etf-test.js' and self.allowed(): self.send(200,ETF_SCRIPT.encode(),'text/javascript')
                else: super().do_GET()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root=Path(folder); path=root/'synthetic.sqlite3'
            (root/'etf.csv').write_bytes(modern(A,*(dated('5000',d,party='ETF Depot',memo='ETF Gutschrift') for d in (2,7,12,17))))
            bootstrap(path,root)
            def exercise(width,query,expected):
                with HTTPServer(('127.0.0.1',0),FixtureHandler) as server:
                    server.db_path=path
                    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                    try:
                        result=subprocess.run([str(find_chrome()),'--headless','--disable-gpu','--disable-background-networking',
                             '--no-first-run',f'--window-size={width},900',f'--user-data-dir={root / "chrome"}',
                             '--virtual-time-budget=14000','--dump-dom',f'http://127.0.0.1:{server.server_port}/assistant{query}'],capture_output=True,timeout=30)
                        self.assertIn(f'data-browser-result="{expected}"',result.stdout.decode(errors='replace'))
                    finally:
                        server.shutdown();thread.join()
            for width in (500,800,1280):
                with self.subTest(width=width):
                    exercise(width,'','etf-transfer-ok')
                    exercise(width,'?restart','restart-undo-ok')

    @unittest.skipUnless(find_chrome(),'Chrome nicht verfügbar: CHROME_BIN setzen')
    def test_reviewed_link_navigates_and_batch_selection_across_pages(self):
        class BrowserHandler(IntegratedHandler):
            def do_GET(self):
                path=self.path.split('?',1)[0]
                if path in ('/assistant','/') and self.allowed():
                    name='review.html' if path=='/assistant' else 'index.html'
                    html=(ROOT/'web'/name).read_bytes().replace(b'</head>',b'<script defer src="/booking-test.js"></script></head>')
                    self.send(200,html,'text/html; charset=utf-8')
                elif path=='/booking-test.js' and self.allowed(): self.send(200,BOOKING_SCRIPT.encode(),'text/javascript')
                else: super().do_GET()
        from .test_finance import B
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root=Path(folder); path=root/'synthetic.sqlite3'
            (root/'a.csv').write_bytes(modern(A,*(dated(f'-{i}',2) for i in range(1,44)),dated('-100',3),dated('-201',4),dated('-202',5)))
            (root/'b.csv').write_bytes(modern(B,dated('100',3)))
            bootstrap(path,root)
            with closing(existing_ledger(path)) as db:
                s=dataset(db); p,=s['pairs'];apply(db,dict(p,op='link'))
                apply(db,dict(op='classify',ids=[r['id'] for r in s['rows'] if r['id'] not in (p['a'],p['b']) and r['cents'] not in (-20100,-20200)],category='Alltag / Lebensmittel'))
            with HTTPServer(('127.0.0.1',0),BrowserHandler) as server:
                server.db_path=path
                thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                try:
                    result=subprocess.run([str(find_chrome()),'--headless','--disable-gpu','--disable-background-networking',
                         '--no-first-run',f'--user-data-dir={root / "chrome"}','--virtual-time-budget=14000','--dump-dom',
                         f'http://127.0.0.1:{server.server_port}/assistant'],capture_output=True,timeout=30)
                    html=result.stdout.decode(errors='replace')
                    self.assertIn('data-browser-result="booking-tools-ok"', html)
                finally:
                    server.shutdown();thread.join()

    @unittest.skipUnless(find_chrome(),'Chrome nicht verfügbar: CHROME_BIN setzen')
    def test_guided_batch_exception_advance_and_keyboard_undo(self):
        class FixtureHandler(ReviewHandler):
            def do_GET(self):
                if self.path=='/' and self.allowed():
                    html=(ROOT/'web/review.html').read_bytes().replace(b'</head>',b'<script defer src="/fixture.js"></script></head>')
                    self.send(200,html,'text/html; charset=utf-8')
                elif self.path=='/fixture.js' and self.allowed(): self.send(200,SCRIPT.encode(),'text/javascript')
                else: super().do_GET()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            root=Path(folder); path=root/'synthetic.sqlite3'
            (root/'batch.csv').write_bytes(modern(A,dated('-12',2,party='Apotheke'),dated('-13',3,party='Apotheke'),dated('-999',4,party='Apotheke')))
            bootstrap(path,root)
            with HTTPServer(('127.0.0.1',0),FixtureHandler) as server:
                server.db_path=path
                thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
                try:
                    res=subprocess.run([str(find_chrome()),'--headless','--disable-gpu','--disable-background-networking',
                        '--no-first-run','--no-default-browser-check',f'--user-data-dir={root / "chrome"}',
                        '--virtual-time-budget=9000','--dump-dom',f'http://127.0.0.1:{server.server_port}/'],capture_output=True,timeout=30)
                    dom=res.stdout.decode(errors='replace')
                    self.assertIn('data-browser-result="workflow-ok"', dom)
                finally:
                    server.shutdown(); thread.join()
