from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from audit_finances import run_audit
from quality_assistant import AssistantSession, get
from quality_models import check_model, models
from quality_review import write_json
from quality_worker import run
from review_app import bootstrap, existing_ledger
from review_dashboard import change, dashboard
from .test_finance import A, modern
from .test_quality_assistant import command, fixture, report
from .test_review import dated


class LocalFixture:
    attempts=0;failures=0
    def __init__(self,name):self.model=name;self.digest='fixture-'+name
    def infer_one(self,data):
        self.attempts+=1
        if set(data)&{'category','decision','reviewed','human','proposal'}:raise AssertionError('non-blind input')
        return dict(art='Ausgabe',category='Alltag / Lebensmittel',cost='Unklar',tax='',saving='Unklar',evidence='Text')
    def metadata(self):return {'digest':self.digest}
    def telemetry(self):pass
    def unload(self):pass


class AssistantModesTest(TestCase):
    def test_mixed_manual_pre_and_second_and_model_switch(self):
        with TemporaryDirectory() as folder:
            root=Path(folder);path=root/'review.sqlite3';out=root/'quality'
            (root/'a.csv').write_bytes(modern(A,*[dated(str(-i*13),i+2,party='Edeka',memo='Einkauf') for i in (1,2,3,4)]))
            bootstrap(path,root)
            self.assertEqual(get(path,mode='manual')['new_bookings'],4)
            self.assertIsNone(report(path,'pre'))
            command(path,'edit',[1],mode='manual',field='category',value='Alltag / Shopping')

            def launch(key,scope,name):
                job=out/'jobs'/key;job.mkdir(parents=True)
                write_json(job/'settings.json',dict(model=name,scope=scope));self.assertEqual(run(path,job,LocalFixture),0)
                return report(path,scope)
            pre=launch('pre-1','pre','sample:4b')
            self.assertEqual({x['id'] for x in pre['items']},{2,3,4})
            self.assertTrue(all(not x['reviewed'] and not x['current']['category'] for x in pre['items']))
            self.assertEqual(get(path,mode='manual')['new_bookings'],3)
            self.assertIsNone(report(path))
            command(path,'finalize',[2],mode='pre',field='category',art='Ausgabe',value='Alltag / Lebensmittel')
            command(path,'decline',[3],mode='pre')
            self.assertEqual(get(path,mode='manual')['new_bookings'],2)
            self.assertEqual(next(x for x in report(path,'pre')['items'] if x['id']==3)['disposition'],'decline')
            command(path,'edit',[3],mode='manual',field='category',value='Alltag / Haushalt')
            command(path,'finalize',[4],mode='pre',field='category',art='Ausgabe',value='Alltag / Shopping')
            second=launch('second-1','second','sample:9b')
            self.assertEqual({x['id'] for x in second['items'] if 'category' in x['diff']},{1,3,4})
            self.assertNotEqual(second['run'],pre['run']);self.assertNotEqual(second['model_digest'],pre['model_digest'])
            self.assertEqual(second['model_config']['options']['num_ctx'],2048)
            self.assertEqual(len(list((out/'runs').glob('*-blind.json'))),2)
            command(path,'keep',[1]); newer=launch('second-2','second','another:4b')
            self.assertTrue(any(x['id']==1 and x['disposition']=='keep' for x in newer['items']))
            with closing(existing_ledger(path)) as db:self.assertEqual(dashboard(db)['done'],4)
            self.assertEqual(run_audit(path,root)['counts']['FEHLER'],0)

    def test_fast_projection_rejects_external_edit(self):
        with TemporaryDirectory() as folder:
            path=fixture(Path(folder))
            session=AssistantSession(path,existing_ledger(path))
            try:
                r=session.state('second')['report']; case=next(x for x in r['items'] if x['id']==1)
                with closing(existing_ledger(path)) as db:change(db,dict(op='external-transfer',id=1,own_account='Depot',confirmed_own=True))
                with self.assertRaises(ValueError):session.save(dict(run=r['run'],decision='adopt',field='category',selection={'1':case['revision']}))
                with closing(existing_ledger(path)) as db:self.assertTrue(next(t for t in dashboard(db)['tx'] if t['id']==1)['external_transfer'])
            finally:session.close()

    def test_ollama_discovery_availability_and_structure_probe(self):
        valid=dict(name='sample:9b',digest='fixture-sample:9b',size=10,details=dict(context_length=4096),capabilities=['completion'])
        embed=dict(valid,name='embedding:latest',capabilities=['embedding'])
        tiny=dict(valid,name='tiny:latest',details=dict(context_length=512))
        remote=dict(valid,name='remote:latest',remote_model='remote')
        def api(path,data=None,**kw):return {'models':[valid,embed,tiny,remote]} if path=='/api/tags' else {'capabilities':['completion']}
        with patch('quality_models.local_request',side_effect=api), patch('quality_models.discover',return_value={'state':'ready','tags':[valid,embed,tiny,remote]}):
            self.assertTrue(models()['reachable'])
            self.assertEqual([m['name'] for m in models()['models'] if not m['reason']],['sample:9b'])
            self.assertEqual(check_model('sample:9b',LocalFixture).attempts,1)
            for name in ('absent:latest','tiny:latest','remote:latest','embedding:latest'):
                with self.assertRaises(ValueError):check_model(name,LocalFixture)
            with self.assertRaisesRegex(ValueError,'geändert'):check_model('sample:9b',LocalFixture,expected='other')
            class Bad(LocalFixture):
                def infer_one(self,data):raise ValueError('bad schema')
            with self.assertRaisesRegex(ValueError,'strukturierte JSON-Ausgabe'):check_model('sample:9b',Bad)
        with patch('quality_models.discover',return_value={'state':'off'}):self.assertEqual(models(),{'reachable':False,'models':[]})
