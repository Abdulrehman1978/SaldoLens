from http.server import HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import re
import subprocess
import threading
import unittest

from finance import ROOT
from quality_review import first_pass, write_json
from quality_v2 import VERSION
from review_app import IntegratedHandler
from test_quality_assistant import fixture
from test_review_browser import find_chrome

SCRIPT=r'''
(async()=>{
 const wait=async f=>{for(let i=0;i<170;i++){if(f())return;await new Promise(r=>setTimeout(r,35));}throw Error('timeout at '+stage);};
 let stage='start';
 const find=s=>document.querySelector(s);
 const click=s=>{const el=find(s);if(!el||el.disabled)throw Error(s);el.click();};
 const change=(s,v)=>{const el=find(s);if(!el)throw Error(s);el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));};
 const msg=s=>find('#qaMessage')?.textContent.includes(s);
 const ollama=s=>find('#qaOllama strong')?.textContent===`Ollama: ${s}`;
 if(sessionStorage.getItem('ollama-reload')){
   stage='reload status';await wait(()=>ollama('Nicht erreichbar'));document.body.dataset.qualityResult='ok';return;
 }
 await wait(()=>find('[data-qa=models]'));if(!find('#qaHome').textContent.includes('5 Buchungen'))throw Error('missing count');
 await wait(()=>ollama('Nicht erkannt'));
 if(!find('[data-target=qaPullCommand]')||!find('#qaPullCommand').textContent.includes('ollama pull')||!find('[data-qa=models]').disabled)throw Error('missing installation help');
 click('[data-scope=pre]');await wait(()=>find('[data-scope=pre]').getAttribute('aria-pressed')==='true'&&ollama('Nicht erkannt'));
 click('[data-scope=second]');await wait(()=>find('[data-scope=second]').getAttribute('aria-pressed')==='true');
 stage='autostart';await fetch('/fixture-ollama-off');click('[data-qa=ollama-check]');await wait(()=>ollama('Nicht gestartet')&&!find('[data-qa=models]').disabled);
 stage='no models';await fetch('/fixture-ollama-empty');click('[data-qa=ollama-check]');await wait(()=>find('#qaOllama').textContent.includes('kein lokales Modell installiert')&&find('[data-qa=models]').disabled);
 stage='incompatible';await fetch('/fixture-ollama-incompatible');click('[data-qa=ollama-check]');await wait(()=>find('#qaOllama').textContent.includes('Kein Textgenerierungsmodell')&&find('[data-qa=models]').disabled);
 stage='idle status polling';await fetch('/fixture-ollama-ready');await wait(()=>ollama('Bereit')&&!find('[data-qa=models]').disabled);
 click('[data-qa=models]');await wait(()=>find('#qaModel'));
 if(find('#qaModel').value!=='qwen3.5:9b')throw Error('preferred model not selected');
 change('#qaModel','qwen3:4b');click('[data-qa=close-models]');
 await fetch('/fixture-ollama-unreachable');await wait(()=>ollama('Nicht erreichbar')&&find('[data-qa=models]').disabled);
 await fetch('/fixture-publish');await showQuality();
 stage='results';await wait(()=>find('.qa-card'));
 if(!find('#qaHome').textContent.includes('Offene Hinweise'))throw Error('missing summary');
 if(document.documentElement.scrollWidth>innerWidth+1)throw Error('horizontal page overflow');
 if(find('details.panel')?.open)throw Error('technical details expanded');
 click('[data-filter=checked]');await wait(()=>find('#qaList .pager').textContent.includes('5 Buchungen'));
 click('[data-filter=pending]');await wait(()=>find('#qaList .pager').textContent.includes('3 Hinweise'));
 click('[data-filter=limits]');await wait(()=>find('#qaList .pager').textContent.includes('1 Buchungen'));
 click('[data-qa=guided]');await wait(()=>find('.qa-card'));
 stage='keep and undo';click('[data-qa=keep]');await wait(()=>msg('erledigt'));
 click('[data-filter=done]');await wait(()=>find('#qaList .pager').textContent.includes('1 Hinweise'));
 click('[data-qa=undo]');await wait(()=>msg('rückgängig'));
 stage='list and group';click('[data-qa=list]');await wait(()=>find('[data-qa=open][data-id="1"]'));
 click('[data-qa=open][data-id="1"]');await wait(()=>find('[data-qa-member="2"]'));
 click('[data-qa-member="2"]');if(!find('fieldset legend').textContent.includes('1 von 2'))throw Error('selection count');
 window.confirm=()=>{throw Error('unexpected confirmation dialog');};
 click('[data-qa=adopt]');await wait(()=>msg('1 Buchung gespeichert'));
 let data=await fetch('/api/state').then(r=>r.json());
 if(data.tx.find(t=>t.id===1).category!=='Alltag / Lebensmittel'||data.tx.find(t=>t.id===2).category!=='Alltag / Shopping')throw Error('wrong group members changed');
 stage='later';click('[data-qa=later]');await wait(()=>msg('zurückgestellt'));
 click('[data-qa=list]');change('#qaFilter','later');await wait(()=>find('[data-qa=open]'));
 click('[data-qa=open]');await wait(()=>find('[data-qa=reopen]'));
 click('[data-qa=reopen]');await wait(()=>msg('wieder geöffnet'));
 stage='manual';click('[data-qa=edit]');await wait(()=>find('#qaValue'));change('#qaValue','Alltag / Haushalt');click('#qaSaveEdit');await wait(()=>msg('1 Buchung gespeichert'));
 data=await fetch('/api/state').then(r=>r.json());if(!data.tx.some(t=>t.category==='Alltag / Haushalt'))throw Error('missing manual edit');
 if(document.documentElement.scrollWidth>innerWidth+1)throw Error('horizontal page overflow');
 stage='pre and manual';await fetch('/fixture-pre');click('[data-scope=pre]');await wait(()=>find('[data-qa=decline]'));
 if(find('.qa-card').textContent.includes('Meine Entscheidung'))throw Error('fake reference on pre-review');
 click('[data-qa=decline]');await wait(()=>find('#qaEdit')&&!find('.qa-pair'));
 change('#qaValue','Alltag / Lebensmittel');click('#qaSaveEdit');await wait(()=>!find('.qa-card'));
 stage='page change';location.hash='overview';await wait(()=>!find('#qaOllama'));
 await fetch('/fixture-ollama-ready');location.hash='quality';await wait(()=>ollama('Bereit'));
 await fetch('/fixture-ollama-unreachable');sessionStorage.setItem('ollama-reload','1');location.reload();
})().catch(e=>document.body.dataset.qualityResult=e.message);
'''


class QualityBrowserTest(unittest.TestCase):
    @unittest.skipUnless(find_chrome(),'Chrome nicht verfügbar')
    def test_assistant_at_mobile_and_desktop(self):
        class Fixture(IntegratedHandler):
            def do_GET(self):
                if self.path=='/' and self.allowed():
                    html=(ROOT/'web/index.html').read_bytes().replace(b'</head>',b'<script defer src="/fixture.js"></script></head>')
                    self.send(200,html,'text/html; charset=utf-8')
                elif self.path=='/fixture.js' and self.allowed():self.send(200,SCRIPT.encode(),'text/javascript')
                elif self.path in ('/quality/ollama','/quality/progress') and self.allowed():
                    state=getattr(self.server,'service_status','missing')
                    candidates=[dict(name='embed:latest',reason='Kein Textgenerierungsmodell.',capabilities=['embedding'])] if state in ('incompatible','ready') else []
                    if state=='ready':candidates.extend(dict(name=n,size=1000000000,capabilities=['completion']) for n in ('qwen3:4b','qwen3.5:9b'))
                    self.json(dict(job={'status':'idle'},ollama=dict(state='ready' if state in ('empty','incompatible') else state,
                        endpoint='http://127.0.0.1:11447',can_start=state=='off',autostart=state=='off',models=candidates,pull_command='ollama pull qwen3:4b')))
                elif self.path.removeprefix('/fixture-ollama-') in ('ready','unreachable','off','empty','incompatible') and self.allowed():
                    self.server.service_status=self.path.removeprefix('/fixture-ollama-');self.json({'ok':True})
                elif self.path=='/fixture-pre' and self.allowed():
                    dest=self.server.db_path.parent/'quality';blind=json.loads((dest/'blind.json').read_text(encoding='utf8'));blind.update(run='pre-fixture',scope='pre',selection=[4])
                    write_json(dest/'pre-blind.json',blind);self.json({'ready':True})
                elif self.path=='/fixture-publish' and self.allowed():
                    dest=self.server.db_path.parent/'quality';blind=first_pass(self.server.db_path,dest,None);blind['version']=VERSION
                    write_json(dest/'blind.json',blind);self.json({'ready':True})
                else:super().do_GET()
        for width in (540,1280):
            with self.subTest(width=width), TemporaryDirectory(ignore_cleanup_errors=True) as folder:
                root=Path(folder);path=fixture(root,publish=False,external=True)
                with HTTPServer(('127.0.0.1',0),Fixture) as server:
                    server.db_path=path;thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
                    try:
                        args=[str(find_chrome()),'--headless','--disable-gpu','--disable-background-networking','--no-first-run',
                              f'--window-size={width},930',f'--user-data-dir={root / "chrome"}','--virtual-time-budget=24000','--dump-dom',f'http://127.0.0.1:{server.server_port}/#quality']
                        dom=subprocess.run(args,capture_output=True,timeout=32).stdout.decode(errors='replace')
                        self.assertIn('data-quality-result="ok"',re.findall(r'data-quality-result="[^"]*"',dom))
                    finally:server.shutdown();thread.join()
