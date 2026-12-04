from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from audit_finances import run_audit
from booking_trash import import_members, move, state
from fresh_import import import_source
from quality_assistant import get
from quality_review import first_pass
from review_app import bootstrap, existing_ledger
from review_dashboard import change, dashboard
from review_engine import apply, dataset, scan
from .test_finance import A,B,modern
from .test_review import dated


def action(db,op,ids=None,source=None):
    if ids is None:rows=import_members(db,source,op)
    else:
        rows=state(db)['trash'] if op=='restore' else [{**r,'revision':r['batch_version']} for r in dashboard(db)['tx']]
        rows=[r for r in rows if r['id'] in ids]
    return move(db,dict(action=op,source=source,ids=[r['id'] for r in rows],versions={str(r['id']):r['revision'] for r in rows}))


class TrashTest(TestCase):
    def test_overlap_rollback_restore_repeat_and_persistent_decisions(self):
        with TemporaryDirectory() as d:
            root=Path(d);path=root/'review.sqlite3';old=dated('-10',2,party='EDEKA');new=dated('-20',3,party='Apotheke');other=dated('105',4,party='Gehalt')
            (root/'source.csv').write_bytes(modern(A,old));bootstrap(path,root)
            with closing(existing_ledger(path)) as db:
                blob=modern(A,old,new,other);self.assertTrue(import_source(db,'upload.csv',blob));scan(db)
                apply(db,dict(op='classify',ids=[2],category='Gesundheit / Apotheke & Behandlung',tax='Gesundheit'))
                change(db,dict(op='tax',id=2,status='confirmed',group='Gesundheit',cents=533,note='Teilbetrag'))
                change(db,dict(op='analysis-cost',ids=[2],value='Unregelmäßig'))
                first_pass(path,root/'quality',None)
                v=dashboard(db);baseline={r['id']:r for r in v['tx']}
                with self.assertRaises(ValueError):move(db,dict(action='trash',source=2,ids=[1,2,3],versions={}))
                self.assertEqual(action(db,'trash',source=2)['changed'],2)
                self.assertEqual({r['id'] for r in dashboard(db)['tx']},{1})
                self.assertEqual(get(path)['report']['count'],1)
                self.assertFalse(import_source(db,'same.csv',blob))
                # Similar file with a different digest must also link to the original trashed ID.
                self.assertTrue(import_source(db,'changed.csv',modern(A,new)+b'\n'))
                self.assertEqual(db.execute('SELECT count(*) FROM bookings').fetchone()[0],3)
                self.assertEqual(db.execute('SELECT outcome,booking_id FROM source_rows WHERE source_id=3 AND booking_id IS NOT NULL').fetchone()[:],('overlap',2))
                a=run_audit(path,root);self.assertEqual(a['counts']['FEHLER'],0,a['findings']);self.assertEqual((a['bookings'],a['active_bookings'],a['trashed_bookings']),(3,1,2))
            with closing(existing_ledger(path)) as db:
                self.assertEqual({r['id'] for r in state(db)['trash']},{2,3})
                self.assertEqual(action(db,'restore',source=2)['changed'],2)
                r=next(t for t in dashboard(db)['tx'] if t['id']==2)
                for key in ('category','tax_group','tax_cents','tax_note','cost','analysis_amounts','reviewed'):self.assertEqual(r[key],baseline[2][key])
                self.assertEqual(action(db,'trash',[2])['changed'],1)
                self.assertEqual(action(db,'restore',[2])['changed'],1)
                self.assertEqual(action(db,'trash',[1,3])['changed'],2)
                self.assertEqual(action(db,'restore',[1,3])['changed'],2)
                self.assertEqual(dashboard(db)['expenses'],3000)
            self.assertEqual(run_audit(path,root)['counts']['FEHLER'],0)

    def test_protected_relationship_and_series_and_independent_audit(self):
        with TemporaryDirectory() as d:
            root=Path(d);path=root/'review.sqlite3';(root/'a.csv').write_bytes(modern(A,dated('-60',2),dated('-15',3,party='Abo')));(root/'b.csv').write_bytes(modern(B,dated('60',2)))
            bootstrap(path,root)
            with closing(existing_ledger(path)) as db:
                apply(db,dict(op='manual-transfer',id=1,other=3))
                apply(db,dict(op='classify',ids=[2],category='Freizeit / Abos'))
                change(db,dict(op='manual-series',ids=[2],name='Test',kind='Abonnement',cadence='Monatlich'))
                for ids,why in (([1],'Umbuchung'),([1,3],'Umbuchung'),([2],'Zahlungsserie')):
                    with self.assertRaisesRegex(ValueError,why):action(db,'trash',ids)
                self.assertEqual(state(db)['trash'],[])
                with db:
                    db.execute("INSERT INTO trash_actions VALUES (1,'trash',NULL,'2026-01-01T00:00:00+00:00')")
                    db.execute('INSERT INTO trash_members VALUES (1,1)')
                audit=run_audit(path,root)
                self.assertTrue(any(f['message']=='Finanzbeziehung verweist in den Papierkorb' for f in audit['findings']),audit['findings'])
