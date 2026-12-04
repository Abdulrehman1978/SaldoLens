import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit_finances import run_audit
from review_app import bootstrap, existing_ledger
from review_dashboard import dashboard, change
from review_engine import apply, scan
from .test_finance import A,B,modern
from .test_review import dated


class FinanceAuditTest(unittest.TestCase):
    def test_tax_audit_checks_correction_undo_and_suppression(self):
        from unittest.mock import patch
        with TemporaryDirectory() as folder:
            root=Path(folder); path=root/'review.sqlite3'
            (root/'a.csv').write_bytes(modern(A,dated('-100',2,party='Apotheke'),dated('-70',3,party='Unbekannt')))
            bootstrap(path,root)
            with closing(existing_ledger(path)) as db:
                rows=dashboard(db)['tx']; i=next(r['id'] for r in rows if r['cents']==-10000)
                apply(db,dict(op='classify',ids=[i],category='Gesundheit / Apotheke & Behandlung',tax='Gesundheit'))
                change(db,dict(op='tax',id=i,status='confirmed',group='Gesundheit',cents=2200,note='Teilbetrag'))
                change(db,dict(op='tax',id=i,status='none'))
                self.assertEqual(run_audit(path,root)['counts']['FEHLER'],0)
                apply(db,dict(op='undo'))
                self.assertEqual(run_audit(path,root)['tax_audit']['visible_confirmed'],1)
                apply(db,dict(op='external-transfer',id=i,own_account='Eigenes Konto',confirmed_own=True))
                self.assertEqual(run_audit(path,root)['tax_audit']['suppressed_by_type'],1)
                apply(db,dict(op='undo'))
                def faulty(connection):
                    view=dashboard(connection)
                    next(r for r in view['tx'] if r['id']==i)['tax_cents']=10000
                    return view
                with patch('audit_finances.dashboard',faulty):
                    r=run_audit(path,root)
                error=next(x for x in r['findings'] if x['level']=='FEHLER')
                self.assertEqual((error['id'],error['expected'][1],error['actual'][1]),(i,2200,10000))
                clean=run_audit(path,root)
                self.assertEqual(clean['counts']['FEHLER'],0)
                self.assertEqual(len(clean['tax_audit']['equivalent_empty_group_ids']),1)
                self.assertEqual(len(clean['database']['snapshot_sha256']),64)
    def test_readonly_reconciliation_manual_series_and_detected_corruption(self):
        with TemporaryDirectory() as folder:
            root=Path(folder); path=root/'review.sqlite3'
            (root/'a.csv').write_bytes(modern(A, dated('-49970',2,memo='ETF Anlage'),dated('-23032,08',4,memo='Darlehen'),dated('-80',5),dated('-45',9,memo='Einmalige Musikschule'),dated('-15',12,memo='Rechnung'),dated('15',13,memo='Erstattung'),dated('-18',15,memo='Ware'),dated('6',17,memo='Erstattung')))
            (root/'b.csv').write_bytes(modern(B,dated('80',5),dated('100',6,memo='Gehalt')))
            bootstrap(path,root)
            with closing(existing_ledger(path)) as db:
                v=dashboard(db); rows={t['cents']:t['id'] for t in v['tx']}
                apply(db,dict(op='classify',ids=[rows[-4997000],rows[-2303208]],category='Finanzen / Sparen & Anlage'))
                apply(db,dict(op='manual-transfer',id=rows[-8000],other=rows[8000])); scan(db)
                for cents,kind in ((1500,'reversal'),(600,'refund')):
                    from review_engine import dataset
                    p=next(p for p in dataset(db)['pairs'] if p['b']==rows[cents] and p['a']==rows[-(1500 if cents==1500 else 1800)])
                    apply(db,dict(op='relationship-review',a=p['a'],b=p['b'],proposed='refund',kind=kind))
                change(db,dict(op='manual-series',ids=[rows[-4500]],name='Musikschule',kind='Vertrag',cadence='Unbekannt'));scan(db)
            original=path.read_bytes()
            r=run_audit(path,root);self.assertEqual(r['counts']['FEHLER'],0,r['findings']);self.assertEqual(path.read_bytes(),original)
            self.assertEqual(r['categories']['Finanzen / Sparen & Anlage'],[0,0,7300208,-7300208]);self.assertEqual((r['transfers'],r['reversals'],r['refunds']),(1,1,600))
            self.assertEqual(r['totals']['2025-01'],r['totals']['2025']);self.assertEqual(r['totals']['2025'],r['totals']['gesamt'])
            with closing(existing_ledger(path)) as db:
                manual=next(s for s in dashboard(db)['series'] if s.get('manual'));self.assertEqual((manual['ids'],manual['status']),([rows[-4500]],'Bestätigt'))
                with db:db.execute('UPDATE bookings SET cents=cents-1 WHERE id=?',(rows[-4997000],))
            r=run_audit(path,root)
            self.assertTrue(any(x['level']=='FEHLER' and x.get('id')==rows[-4997000] for x in r['findings']))
            self.assertGreater(r['counts']['FEHLER'],0)

    def test_insurance_stitch_requires_evidence_and_keeps_parallel_series(self):
        from analytics import stitch
        b={1:dict(id=1,day='2025-01-01',account='A',cents=-8800,memo='Police'),2:dict(id=2,day='2025-02-01',account='A',cents=-9600,memo='Beitrag'),3:dict(id=3,day='2025-02-01',account='A',cents=-9600,memo='Zweite Police')}
        base=dict(cadence='Monatlich',annual=12)
        series=[dict(base,id='a',merchant='Basler',ids=[1]),dict(base,id='b',merchant='Baloise',ids=[2]),dict(base,id='c',merchant='Baloise',ids=[3])]
        refs={1:'Bank / Police1 / Jan',2:'Bank / Police1 / Feb',3:'Bank / Police2 / Feb'}
        m=stitch(series,b,refs,{'a':'Bestätigt'},{});self.assertEqual(len(m),2)
        first=next(s for s in m if s['id']=='a'); self.assertEqual((first['ids'],first['change']),([1,2],800))
        self.assertEqual(len(stitch(series,b,refs,{'a':'Bestätigt','b':'Beendet'},{})),3)
