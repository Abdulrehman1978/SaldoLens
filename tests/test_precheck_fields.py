from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from quality_review import write_json
from quality_worker import run
from review_app import bootstrap, existing_ledger
from review_dashboard import dashboard
from .test_finance import A, modern
from .test_quality_assistant import command, report
from .test_quality_modes import LocalFixture
from .test_review import dated


class PrecheckFieldsTest(TestCase):
    def test_explicit_completion_and_fields_and_undo(self):
        class Model(LocalFixture):
            def infer_one(self,data):
                self.attempts+=1
                party=data['party']
                if 'defekt' in party:raise ValueError('Schemafehler')
                category='Einnahmen / Gehalt' if 'gehalt' in party else 'Alltag / Shopping' if 'amazon' in party else ''
                return dict(art='Einnahme' if 'gehalt' in party else 'Ausgabe',category=category,cost='Unregelmäßig',tax='Gesundheit' if 'praxis' in party else '',
                            saving='Unklar',recurring='Hinweis',evidence='Text',reason='Einschätzung aus dem Originaltext')
        with TemporaryDirectory() as d:
            root=Path(d);path=root/'review.sqlite3';(root/'source.csv').write_bytes(modern(A,
                dated('-14,40',2,party='Amazon',memo='Bestellung'),dated('-100',3,party='Arztpraxis',memo='Karte'),
                dated('4459',4,party='Gehalt',memo='Entgelt'),dated('-12',5,party='Defekt')))
            bootstrap(path,root);job=root/'quality'/'jobs'/'pre';job.mkdir(parents=True)
            write_json(job/'settings.json',{'scope':'pre','model':'fixture:9b'});self.assertEqual(run(path,job,Model),0)
            pre=report(path,'pre');cases={x['id']:x for x in pre['items']}
            self.assertEqual(pre['patterns'],4);self.assertEqual(pre['patterns_completed'],3);self.assertEqual(pre['model_failures'],1)
            self.assertEqual(cases[1]['model']['category'],'');self.assertIn('Kaufzweck',cases[1]['model']['fields']['category']['reason'])
            self.assertEqual(cases[2]['model']['category'],'Gesundheit / Apotheke & Behandlung');self.assertEqual(cases[2]['model']['fields']['cost']['level'],'Unsicher')
            self.assertEqual(cases[3]['model']['category'],'Einnahmen / Gehalt');self.assertEqual(cases[3]['model']['cost'],'Unklar')
            self.assertEqual(cases[1]['model']['recurring'],'Unklar');self.assertEqual(cases[4]['model']['model_status'],'error')
            with closing(existing_ledger(path)) as db:self.assertEqual(dashboard(db)['done'],0)
            with self.assertRaises(ValueError):command(path,'finalize',[2],mode='pre',field='category',value='Gesundheit / Apotheke & Behandlung',art='Einnahme')
            # Keep the tax hint unconfirmed, while selecting the category and cost independently.
            command(path,'finalize',[2],mode='pre',field='category',value='Gesundheit / Apotheke & Behandlung',art='Ausgabe',cost='Unregelmäßig')
            with closing(existing_ledger(path)) as db:
                t=next(t for t in dashboard(db)['tx'] if t['id']==2)
                self.assertEqual((t['reviewed'],t['cost'],t['tax_status']),(True,'Unregelmäßig',None))
            command(path,'undo',mode='pre',event=report(path,'pre')['undo'])
            with closing(existing_ledger(path)) as db:self.assertEqual(dashboard(db)['done'],0)

    def test_all_unreviewed_rows_reach_model_without_the_second_review_budget(self):
        with TemporaryDirectory() as d:
            root=Path(d);path=root/'review.sqlite3'
            (root/'source.csv').write_bytes(modern(A,*[dated('-8',3,party=f'Geschäft {i}',memo='Karte') for i in range(603)]))
            bootstrap(path,root);job=root/'quality'/'jobs'/'pre';job.mkdir(parents=True)
            write_json(job/'settings.json',{'scope':'pre','model':'fixture:9b'});self.assertEqual(run(path,job,LocalFixture),0)
            results=json.loads((job/'production.json').read_text(encoding='utf8'))
            self.assertEqual(len(results['values']),603)
