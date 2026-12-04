from contextlib import closing
from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import re
import subprocess
import threading
from unittest import TestCase, skipUnless

from finance import ROOT
from fresh_import import import_source
from quality_review import first_pass, write_json
from review_app import IntegratedHandler, bootstrap, existing_ledger
from review_engine import scan
from test_finance import A, modern
from test_review import dated
from test_review_browser import find_chrome

ORIGINAL=dated('-10',2,party='EDEKA')
UPLOAD=modern(A,ORIGINAL,dated('-100',3,party='Arztpraxis',memo='Behandlung'))
SCRIPT=r'''
(async()=>{
 let stage='start';const el=s=>document.querySelector(s);
 const wait=async f=>{for(let i=0;i<180;i++){if(f())return;await new Promise(r=>setTimeout(r,35));}throw Error('timeout '+stage);};
 const click=s=>{const x=el(s);if(!x||x.disabled)throw Error(s);x.click();};
 await wait(()=>el('[data-trash=history]'));
 stage='import preview';click('[data-trash=history]');await wait(()=>el('[data-source="2"]'));
 click('[data-trash=undo-import][data-source="2"]');await wait(()=>el('[data-trash=apply]'));
 if(!el('.trash-preview').textContent.includes('#2')||el('.trash-preview').textContent.includes('#1'))throw Error('wrong affected rows');
 click('[data-trash=apply]');await wait(()=>el('[data-trash=restore-import][data-source="2"]'));
 let v=await fetch('/api/state').then(x=>x.json());if(v.tx.length!==1||v.tx[0].id!==1)throw Error('active overlap lost');
 const data=await fetch('/fixture-csv').then(x=>x.blob());const r=await post('/api/import',data);if(r.added||r.trashed!==1||!r.known)throw Error('repeat report');
 stage='restore import';click('[data-trash=restore-import][data-source="2"]');await wait(()=>el('[data-trash=apply]'));click('[data-trash=apply]');
 await wait(()=>el('[data-trash=undo-import][data-source="2"]'));click('[data-do=close]');
 stage='remove selection';click('[data-booking-select="1"]');click('[data-booking-select="2"]');click('[data-trash=selected]');
 if(!el('[data-trash=apply]').textContent.includes('2 Buchungen'))throw Error('selection unclear');click('[data-trash=apply]');
 await wait(()=>el('#notice').textContent.includes('2 Buchungen entfernt'));if(batchSelection.size)throw Error('selection persisted');
 click('[data-trash=history]');await wait(()=>el('[data-trash-row="1"]'));click('[data-trash-row="1"]');click('[data-trash-row="2"]');click('[data-trash=restore-selected]');click('[data-trash=apply]');
 await wait(()=>el('#notice').textContent.includes('2 Buchungen wiederhergestellt'));click('[data-do=close]');
 stage='file upload';
 const transfer=new DataTransfer();transfer.items.add(new File(['unbekannt;csv'], 'Muster-Umsätze.csv'));
 el('#files').files=transfer.files;el('#files').dispatchEvent(new Event('change',{bubbles:true}));
 await wait(()=>el('#notice').textContent.includes('DKB-Girokonto'));
 const history=await fetch('/api/trash').then(x=>x.json());
 if(history.imports[0].name!=='Muster-Umsätze.csv'||!history.imports[0].error)throw Error('wrong import history');
 stage='pre fields';location.hash='quality';await wait(()=>el('[data-scope=pre]'));click('[data-scope=pre]');await wait(()=>el('#qaPreFinalize'));
 click('[data-target=qaPreArt]');click('[data-target=qaPreCategory]');
 v=await fetch('/api/state').then(x=>x.json());if(v.tx.some(x=>x.reviewed))throw Error('marked before completion');
 click('#qaFinishPre');await wait(()=>el('#qaMessage').textContent.includes('gespeichert'));
 v=await fetch('/api/state').then(x=>x.json());if(v.tx.find(x=>x.id===2).category!=='Gesundheit / Apotheke & Behandlung')throw Error('final choice missing');
 if(document.documentElement.scrollWidth>innerWidth+1)throw Error('horizontal overflow');
 document.body.dataset.trashResult='ok';
})().catch(err=>document.body.dataset.trashResult=err.message);
'''


class TrashBrowser(TestCase):
    @skipUnless(find_chrome(),'Chrome nicht verfügbar')
    def test_import_history_and_precheck_at_both_widths(self):
        class Fixture(IntegratedHandler):
            def do_GET(self):
                if self.path=='/' and self.allowed():
                    html=(ROOT/'web/index.html').read_bytes().replace(b'</head>',b'<script defer src="/fixture.js"></script></head>')
                    self.send(200,html,'text/html; charset=utf-8')
                elif self.path=='/fixture.js' and self.allowed():self.send(200,SCRIPT.encode(),'text/javascript')
                elif self.path=='/fixture-csv' and self.allowed():self.send(200,UPLOAD,'application/octet-stream')
                else:super().do_GET()
        for width in (540,1280):
            with self.subTest(width=width),TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                root=Path(folder);path=root/'review.sqlite3';(root/'old.csv').write_bytes(modern(A,ORIGINAL));bootstrap(path,root)
                with closing(existing_ledger(path)) as db:import_source(db,'upload.csv',UPLOAD);scan(db)
                out=root/'quality';blind=first_pass(path,out,None)
                blind.update(run='browser-pre',selection=[2]);blind['predictions'][2].update(category='Gesundheit / Apotheke & Behandlung',model_status='answered')
                write_json(out/'pre-blind.json',blind)
                with HTTPServer(('127.0.0.1',0),Fixture) as server:
                    server.db_path=path;thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                    try:
                        args=[str(find_chrome()),'--headless','--disable-gpu','--disable-background-networking','--no-first-run',
                              f'--window-size={width},930',f'--user-data-dir={root / "chrome"}','--virtual-time-budget=28000','--dump-dom',f'http://127.0.0.1:{server.server_port}/#ledger']
                        dom=subprocess.run(args,capture_output=True,timeout=37).stdout.decode(errors='replace')
                        self.assertIn('data-trash-result="ok"',re.findall(r'data-trash-result="[^"<>]*"',dom))
                    finally:server.shutdown();thread.join()
