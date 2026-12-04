from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler, Request

import ollama_runtime as ollama
from quality_models import check_model
from quality_worker import read, run
from quality_review import write_json
from .test_quality_assistant import fixture
from .test_quality_modes import LocalFixture


class OllamaRuntimeTests(TestCase):
    def test_api_probe_distinguishes_ollama_from_port_occupant(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                value=self.server.reply.get(self.path,{})
                self.send_response(200);self.end_headers();self.wfile.write(json.dumps(value).encode())
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
            server.reply={'/api/version':{'version':'fixture'},'/api/tags':{'models':[]}}
            endpoint=f'http://127.0.0.1:{server.server_port}'
            thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                with patch.object(ollama,'ENDPOINTS',(endpoint,)):
                    self.assertEqual(ollama.probe(endpoint)['state'],'ready')
                    server.reply={};self.assertEqual(ollama.probe(endpoint)['state'],'blocked')
            finally:server.shutdown();thread.join()
        self.assertEqual(ollama.probe(endpoint)['state'],'off')
        with patch.object(ollama.socket,'create_connection',side_effect=TimeoutError),patch.object(ollama,'windows_listener',return_value=None):
            self.assertEqual(ollama.probe(endpoint)['state'],'connection')

    def test_native_service_reused_and_foreign_port_never_started_over(self):
        primary=ollama.URL; native='http://127.0.0.1:11434'
        with patch.object(ollama.sys,'platform','win32'),patch.object(ollama,'probe',side_effect=lambda e:dict(state='off' if e==primary else 'ready',endpoint=e)),TemporaryDirectory() as d:
            self.assertTrue(ollama.discover()['fallback'])
            with patch.object(ollama.subprocess,'Popen') as spawn:
                with ollama.runtime(Path(d),lambda:False,lambda state:None) as result:self.assertEqual(result,(native,False))
                spawn.assert_not_called()
        for state in ('blocked','connection'):
            with self.subTest(state=state),TemporaryDirectory() as d,patch.object(ollama,'discover',return_value=dict(state=state,endpoint=primary)),patch.object(ollama.subprocess,'Popen') as spawn:
                with self.assertRaises(ollama.RuntimeErrorLocal) as exc:ollama.launch(Path(d))
                self.assertEqual(exc.exception.kind,'connection');spawn.assert_not_called()

    def test_windows_start_uses_fixed_program_environment_and_owns_only_child(self):
        with TemporaryDirectory() as d:
            root=Path(d);exe=root/'Programs'/'Ollama'/'ollama.exe';exe.parent.mkdir(parents=True);exe.touch()
            process=Mock();process.poll.return_value=None; seen=[]
            with patch.object(ollama.sys,'platform','win32'),patch.dict(ollama.os.environ,{'LOCALAPPDATA':d}),patch.object(ollama,'discover',return_value={'state':'off'}),patch.object(ollama,'probe',return_value={'state':'ready'}),patch.object(ollama.subprocess,'Popen',return_value=process) as spawn:
                self.assertEqual(ollama.executable(),exe)
                with ollama.runtime(root,lambda:False,seen.append) as result:
                    self.assertEqual(result,(ollama.URL,True));process.terminate.assert_not_called()
                self.assertEqual(seen,['starting']);process.terminate.assert_called_once()
                args,kwargs=spawn.call_args;self.assertEqual(args[0],[str(exe),'serve']);self.assertFalse(kwargs['shell'])
                self.assertEqual(kwargs['env']['OLLAMA_HOST'],'127.0.0.1:11447');self.assertEqual(kwargs['env']['OLLAMA_NO_CLOUD'],'1')
                self.assertIn(str(exe),ollama.powershell())
                process.poll.return_value=1
                with self.assertRaises(ollama.RuntimeErrorLocal) as exc:ollama.launch(root)
                self.assertEqual(exc.exception.kind,'startup')

    def test_missing_installation_and_model_vs_connection_errors(self):
        with TemporaryDirectory() as d,patch.object(ollama,'discover',return_value={'state':'off','endpoint':ollama.URL}),patch.object(ollama,'executable',return_value=None):
            with self.assertRaises(ollama.RuntimeErrorLocal) as exc:ollama.launch(Path(d))
            self.assertEqual(exc.exception.kind,'installation')
            status=ollama.RuntimeControl(Path(d)).status({'status':'idle'});self.assertEqual(status['state'],'missing');self.assertIn('ollama pull qwen3:4b',status['pull_command'])
        with patch('quality_models.local_request',return_value={'models':[]}):
            with self.assertRaises(ollama.RuntimeErrorLocal) as exc:check_model('missing:latest',LocalFixture)
            self.assertEqual(exc.exception.kind,'model')
        for error,kind in ((URLError('offline'),'connection'),(HTTPError(ollama.URL,500,'model failed',{},None),'model')):
            with patch.object(ollama,'api',side_effect=error):
                with self.assertRaises(ollama.RuntimeErrorLocal) as exc:ollama.call(ollama.URL,'/api/generate')
                self.assertEqual(exc.exception.kind,kind)

    def test_http_start_rejects_missing_token_and_arbitrary_arguments(self):
        from review_app import IntegratedHandler, TOKEN
        class QuietHandler(IntegratedHandler):
            def log_message(self,*args):pass
        with ThreadingHTTPServer(('127.0.0.1',0),QuietHandler) as server:
            thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                url=f'http://127.0.0.1:{server.server_port}/quality/ollama/start'
                for headers,body,code in (({},b'{}',403),({'X-Local-Token':TOKEN},b'{"command":"anything"}',400)):
                    with self.assertRaises(HTTPError) as exc:build_opener(ProxyHandler({})).open(Request(url,data=body,headers=headers))
                    self.assertEqual(exc.exception.code,code);exc.exception.close()
                self.assertFalse(hasattr(server,'ollama_control'))
            finally:server.shutdown();thread.join()

    def test_runtime_state_does_not_inherit_historical_failure_or_readiness(self):
        with TemporaryDirectory() as d:
            control=ollama.RuntimeControl(Path(d)); old={'status':'error','error_kind':'connection','error':'old'}
            with patch.object(ollama,'executable',return_value=Path('fixture.exe')),patch.object(ollama,'discover',side_effect=[dict(state=s,endpoint=ollama.URL) for s in ('off','ready','off','ready')]):
                self.assertEqual(control.status(old)['state'],'off')
                self.assertEqual(control.status(old)['state'],'ready')
                self.assertEqual(control.status(old)['state'],'unreachable')
                self.assertEqual(control.status(old)['state'],'ready')

    def test_historical_error_without_checkpoint_is_not_resumable(self):
        from quality_assistant import job_command, job_status
        with TemporaryDirectory() as d:
            path=Path(d)/'review.sqlite3'; folder=path.parent/'quality'/'jobs'/'old';folder.mkdir(parents=True)
            write_json(folder.parent/'current.json','old')
            write_json(folder/'progress.json',dict(status='error',error='Timeout'))
            write_json(folder/'input.json',dict(hash='raw'))
            self.assertFalse(job_status(path)['resumable'])
            with self.assertRaisesRegex(ValueError,'Fortsetzungsstand'):job_command(path,'resume')
            write_json(folder/'production.json',dict(signature='run',values={'1':{}}))
            self.assertTrue(job_status(path)['resumable'])
            write_json(folder/'model.json',dict(unstable=True))
            self.assertFalse(job_status(path)['resumable'])

    def test_unavailable_inference_does_not_replace_checkpoint(self):
        from quality_assistant import job_command, job_status
        with TemporaryDirectory() as d:
            path=Path(d)/'review.sqlite3'; folder=path.parent/'quality'/'jobs'/'original';folder.mkdir(parents=True)
            write_json(folder.parent/'current.json','original')
            write_json(folder/'settings.json',dict(model='fixture:4b'))
            write_json(folder/'progress.json',dict(status='error',error_kind='connection',error='Unterbrochen'))
            write_json(folder/'model.json',dict(digest='same'));write_json(folder/'production.json',dict(signature='run',values={'1':{}}))
            (folder/'pause').touch();control=ollama.RuntimeControl(folder.parent.parent)
            for state,tags,kind in (('off',[],'installation'),('blocked',[],'connection'),('ready',[],'model'),
                    ('ready',[dict(name='fixture:4b',digest='updated',size=100)],'model')):
                service=dict(state=state,endpoint=ollama.URL,tags=tags)
                with self.subTest(state=state,kind=kind),patch.object(ollama,'executable',return_value=None),patch.object(ollama,'discover',return_value=service):
                    self.assertFalse(control.status(job_status(path))['resume_available'])
                    with self.assertRaises(ollama.RuntimeErrorLocal) as exc:job_command(path,'resume',control=control)
                    self.assertEqual(exc.exception.kind,kind)
                    self.assertEqual(read(folder.parent/'current.json'),'original');self.assertTrue((folder/'pause').exists())
            model=dict(name='fixture:4b',digest='same',size=100,capabilities=['completion'])
            with patch.object(ollama,'discover',return_value=dict(state='ready',endpoint=ollama.URL,tags=[model])):
                self.assertTrue(control.status(job_status(path))['resume_available'])
                control.require_inference('fixture:4b','same')

    def test_worker_error_domains_do_not_blame_ollama_for_database_or_disk(self):
        with TemporaryDirectory() as d:
            root=Path(d);p=fixture(root,publish=False);job=root/'quality'/'jobs'/'fixture';job.mkdir(parents=True)
            with patch('quality_worker.raw_rows',side_effect=sqlite3.DatabaseError):
                self.assertEqual(run(p,job,LocalFixture),4)
                self.assertEqual(read(job/'progress.json')['error_kind'],'database')
            from quality_worker import write_json
            def disk(path,value):
                if path.name=='model.json':raise OSError('disk error')
                write_json(path,value)
            with patch('quality_worker.write_json',side_effect=disk):
                self.assertEqual(run(p,job,LocalFixture),3)
                self.assertEqual(read(job/'progress.json')['error_kind'],'storage')
            class Offline(LocalFixture):
                def infer_one(self,data):raise ollama.RuntimeErrorLocal('connection','Nicht erreichbar')
            self.assertEqual(run(p,job,Offline),1)
            self.assertEqual(read(job/'progress.json')['error_kind'],'connection')
