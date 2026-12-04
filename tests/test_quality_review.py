from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from quality_review import (benchmark, compare, evaluation_sample, first_pass, raw_rows, record_keep,
                            report_for, score_sample, token)
from review_app import bootstrap, existing_ledger
from review_engine import apply
from .test_finance import A, modern
from .test_review import dated


class QualityReviewTest(unittest.TestCase):
    def test_blind_inference_does_not_read_proposals_or_human_decisions(self):
        with TemporaryDirectory() as folder:
            root=Path(folder); dbpath=root/'review.sqlite3'; out=root/'quality'
            (root/'one.csv').write_bytes(modern(A,dated('-15',2,party='EDEKA',memo='Einkauf'),dated('-12',3,party='Apotheke',memo='Kartenzahlung')))
            bootstrap(dbpath,root)
            first=first_pass(dbpath,out,None)
            with closing(existing_ledger(dbpath)) as db:
                rows=raw_rows(db); i=rows[0]['id']; initial=token(rows)
                apply(db,dict(op='classify',ids=[i],category='Alltag / Shopping'))
                with db: db.execute('DELETE FROM proposals')
            before=dbpath.read_bytes()
            second=first_pass(dbpath,out,None)
            self.assertEqual(second['raw_hash'],initial)
            self.assertEqual(second['predictions'],first['predictions'])
            self.assertEqual(dbpath.read_bytes(),before)
            result=report_for(dbpath)
            mismatch=next(t for t in result['items'] if t['id']==i)
            self.assertEqual(mismatch['model']['category'],'Alltag / Lebensmittel')
            self.assertIn('category',mismatch['diff'])
            record_keep(dbpath,dict(run=result['run'],ids=[i]))
            self.assertEqual(report_for(dbpath)['kept'],[i]); self.assertEqual(dbpath.read_bytes(),before)
            record_keep(dbpath,dict(run=result['run'],ids=[i],undo=True));self.assertEqual(report_for(dbpath)['kept'],[])
            blind=json.loads((out/'blind.json').read_text(encoding='utf8'))
            sheet=evaluation_sample(dbpath,blind,size=2)
            self.assertTrue(all('human' not in r and r['expected']['category'] is None for r in sheet['rows']))
            next(r for r in sheet['rows'] if r['id']==i)['expected']['category']='Alltag / Haushalt'
            score=score_sample(sheet,blind,compare(dbpath,blind,include_human=True))
            self.assertEqual(score['category']['beide_falsch'],1)
            with closing(existing_ledger(dbpath)) as db, db: db.execute('UPDATE bookings SET memo=? WHERE id=?',('Abweichende Rohdaten',i))
            with self.assertRaises(ValueError): report_for(dbpath)

    def test_explicitly_empty_category_is_not_a_financial_audit_error(self):
        from audit_finances import run_audit
        with TemporaryDirectory() as folder:
            root=Path(folder);dbpath=root/'review.sqlite3'
            (root/'case.csv').write_bytes(modern(A,dated('0',3)))
            bootstrap(dbpath,root)
            with closing(existing_ledger(dbpath)) as db:
                apply(db,dict(op='classify',ids=[1],category=''))
            self.assertEqual(run_audit(dbpath,root)['counts']['FEHLER'],0)

    def test_synthetic_fixture_reports_abstention_separately(self):
        result=benchmark(None)
        self.assertTrue(result['synthetic']); self.assertEqual(result['scores']['Regeln']['n'],26)
        self.assertGreater(result['scores']['Regeln']['category_abstentions'],0)
        self.assertIn('Typisierter N-Gramm-Klassifikator + Regeln',result['scores'])
