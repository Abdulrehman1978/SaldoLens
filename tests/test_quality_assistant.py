from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

from quality_assistant import JOBS, decide, get, job_command, job_status
from quality_review import first_pass, write_json
from quality_v2 import VERSION
from review_app import bootstrap, existing_ledger
from review_dashboard import dashboard, change
from review_engine import apply
from .test_finance import A, modern
from .test_review import dated


def fixture(root, publish=True, external=False):
    path=root/'review.sqlite3'
    records=[dated('-15',d,party='EDEKA',memo='Einkauf') for d in (3,4)]
    records += [dated('-18',5,party='EDEKA',memo='Anderer Einkauf'),dated('-50',6,party='Lidl',memo='Einkauf')]
    if external:records.append(dated('-50',7,party='Eigenes Konto',memo='Übertrag'))
    (root/'a.csv').write_bytes(modern(A,*records));bootstrap(path,root)
    with closing(existing_ledger(path)) as db:
        apply(db,dict(op='classify',ids=[1,2,3],category='Alltag / Shopping'))
        if external:change(db,dict(op='external-transfer',id=5,own_account='Eigenes Konto',confirmed_own=True))
    if publish:
        blind=first_pass(path,root/'quality',None);blind['version']=VERSION
        write_json(root/'quality'/'blind.json',blind)
    return path


def report(path,mode='second'):return get(path,mode=mode)['report']


def command(path,decision,ids=(),expected=None,**fields):
    r=expected or report(path,fields.get('mode','second')); available={x['id']:x for x in r['items']}
    with closing(existing_ledger(path)) as db:
        return decide(db,path,dict(decision=decision,run=r['run'],selection={str(i):available[i]['revision'] for i in ids},**fields))


class AssistantTests(TestCase):
    def test_group_exclusion_keep_reopen_rerun_stale_and_atomic_undo(self):
        with TemporaryDirectory() as folder:
            path=fixture(Path(folder));r=report(path)
            rows={x['id']:x for x in r['items']}; self.assertEqual(set(rows),{1,2,3});self.assertEqual(rows[1]['group'],rows[2]['group']);self.assertNotEqual(rows[1]['group'],rows[3]['group'])
            with self.assertRaises(ValueError):command(path,'adopt',[1,3],field='category')
            command(path,'later',[1]);self.assertEqual(report(path)['counts']['later'],1)
            command(path,'reopen',[1]);self.assertEqual(report(path)['counts']['open'],3)
            command(path,'keep',[1]);self.assertEqual(report(path)['counts']['done'],1)
            f=path.parent/'quality'/'blind.json';b=json.loads(f.read_text(encoding='utf8'));b['run']='new-run';write_json(f,b)
            self.assertEqual(report(path)['counts']['done'],1)
            with self.assertRaises(ValueError):command(path,'adopt',[2],expected=r,field='category')
            command(path,'undo',event=report(path)['undo']);self.assertEqual(report(path)['counts']['open'],3)
            self.assertEqual(command(path,'adopt',[1],field='category')['changed'],1)
            with closing(existing_ledger(path)) as db:
                t={t['id']:t for t in dashboard(db)['tx']};self.assertEqual(t[1]['category'],'Alltag / Lebensmittel');self.assertEqual(t[2]['category'],'Alltag / Shopping')
                last=json.loads(db.execute('SELECT data FROM review_actions ORDER BY id DESC LIMIT 1').fetchone()[0]);self.assertEqual(set(last['quality']['cases']),{'1'})
            self.assertEqual(report(path)['resolved'][0]['action'],'adopt')
            command(path,'undo',event=report(path)['undo']);self.assertEqual(report(path)['counts']['open'],3)
            self.assertEqual(command(path,'adopt',[1,2],field='category')['changed'],2)
            self.assertEqual(report(path)['counts']['done'],2)

    def test_manual_missing_category_series_undo_tax_and_protected_pair(self):
        with TemporaryDirectory() as folder:
            path=fixture(Path(folder));before=report(path)
            command(path,'edit',[4],mode='manual',field='category',value='Alltag / Haushalt')
            self.assertEqual(report(path,'manual')['counts']['done'],1)
            command(path,'edit',[3],field='tax',value='Spenden',cents=100,note='Beleg');
            with closing(existing_ledger(path)) as db:
                t=next(t for t in dashboard(db)['tx'] if t['id']==3);self.assertEqual((t['tax_cents'],t['tax_note']),(100,'Beleg'))
            command(path,'undo',event=report(path)['undo'])
            command(path,'edit',[2],field='recurring',value='Vertrag',name='Testserie',cadence='Monatlich')
            with closing(existing_ledger(path)) as db:
                v=dashboard(db);self.assertTrue(any(s['merchant']=='Testserie' and s['ids']==[2] for s in v['series']))
            command(path,'undo',event=report(path)['undo'])
            with closing(existing_ledger(path)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM manual_series').fetchone()[0],0)
                change(db,dict(op='external-transfer',id=1,own_account='Depot',confirmed_own=True))
            with self.assertRaises(ValueError):command(path,'adopt',[1],expected=before,field='category')
            with closing(existing_ledger(path)) as db:
                t=next(t for t in dashboard(db)['tx'] if t['id']==1);self.assertTrue(t['external_transfer'])

    def test_no_run_and_actual_worker_lifecycle(self):
        # A real child process, with a deliberately slow deterministic local model fixture.
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            path=fixture(Path(folder),publish=False)
            self.assertEqual(get(path)['available'],4);self.assertIsNone(report(path))
            with closing(existing_ledger(path)) as db:ledger_before=list(db.iterdump())
            script='''from pathlib import Path
from time import sleep
import sys
from quality_worker import run
class Model:
 model='fixture'; digest='fixture'; failures=0; attempts=0
 def __init__(self,name):pass
 def infer_one(self,data):
  self.attempts+=1; sleep(.30); return dict(art='Ausgabe',category='Alltag / Lebensmittel',cost='Unklar',tax='',saving='Unklar',evidence='Text')
 def metadata(self):return {}
 def telemetry(self):pass
 def unload(self):pass
sys.exit(run(Path(sys.argv[1]),Path(sys.argv[2]),Model))
'''
            spawn=subprocess.Popen
            def fixture_process(args,**kwargs):return spawn([sys.executable,'-c',script,*args[3:]],**kwargs)
            def wait(predicate):
                end=monotonic()+12
                while monotonic()<end:
                    status=job_status(path)
                    if predicate(status):return status
                    sleep(.04)
                self.fail(str(job_status(path)))
            with patch('quality_assistant.subprocess.Popen',side_effect=fixture_process):
                try:
                    job_command(path,'start');self.assertEqual(job_status(path)['status'],'running')
                    wait(lambda s:s.get('label')=='Zusatzbewertungen' and s['done']>=1)
                    job_command(path,'pause'); wait(lambda s:s['status']=='paused')
                    proc,job=JOBS[path];self.assertEqual(proc.wait(4),0)
                    saved=len(json.loads((job/'production.json').read_text(encoding='utf8'))['values']);self.assertIn(saved,(1,2,3))
                    JOBS.pop(path);job_command(path,'resume');wait(lambda s:s['status']=='complete')
                    self.assertEqual(report(path)['count'],4);self.assertIsNone(report(path)['counts'].get('adopt'))
                    self.assertEqual(len(json.loads((job/'production.json').read_text(encoding='utf8'))['values']),4)
                    with closing(existing_ledger(path)) as db:self.assertEqual(list(db.iterdump()),ledger_before)
                finally:
                    if path in JOBS:
                        proc,job=JOBS.pop(path);(job/'pause').touch();proc.wait(5)