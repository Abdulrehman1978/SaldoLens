import tempfile
import unittest
from pathlib import Path
from contextlib import closing

from review_app import bootstrap, existing_ledger
from review_dashboard import dashboard, change
from review_engine import apply, scan
from .test_finance import A, B, modern
from .test_review import dated


class BookingToolsTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        root=Path(temp.name); self.path=root/'review.sqlite3'
        (root/'a.csv').write_bytes(modern(A,dated('-300',2,memo='Sparplan'),dated('-20',4,party='Edeka'),dated('-80',5),dated('-45',9,party='Fremder Empfänger')))
        (root/'b.csv').write_bytes(modern(B,dated('80',5)))
        bootstrap(self.path,root)

    def test_external_transfer_needs_explicit_owner_preserves_rows_and_undo(self):
        with closing(existing_ledger(self.path)) as db:
            before=dashboard(db); row=next(r for r in before['tx'] if r['memo']=='Sparplan')
            action=dict(op='external-transfer',id=row['id'],own_account='Mein Depot')
            with self.assertRaises(ValueError): apply(db,action)
            apply(db,dict(action,confirmed_own=True)); scan(db)
            after=dashboard(db); t=next(r for r in after['tx'] if r['id']==row['id'])
            self.assertTrue(t['external_transfer'] and t['reviewed']); self.assertEqual(t['decision']['own_account'],'Mein Depot')
            self.assertEqual(after['total'],before['total']); self.assertEqual(after['expenses'],before['expenses']-30000)
            self.assertFalse(any(r['external_transfer'] for r in after['tx'] if r['id']!=row['id']))
            apply(db,dict(op='undo')); self.assertEqual(dashboard(db)['expenses'],before['expenses'])

    def test_stale_bulk_selection_and_mismatched_confirmed_ids_fail(self):
        with closing(existing_ledger(self.path)) as db:
            r=next(t for t in dashboard(db)['tx'] if t['cents']==-2000)
            req=dict(ids=[r['id']],field='category',value='Alltag / Shopping',versions={str(r['id']):r['batch_version']})
            p=change(db,dict(op='batch-preview',**req))
            with self.assertRaisesRegex(ValueError,'Bestätigte Buchungen'):
                change(db,dict(op='batch-apply',token=p['token'],confirmed_ids=[],confirm_open=True,**req))
            apply(db,dict(op='classify',ids=req['ids'],category='Alltag / Lebensmittel'))
            with self.assertRaisesRegex(ValueError,'Auswahl hat sich geändert'):
                change(db,dict(op='batch-apply',token=p['token'],confirmed_ids=req['ids'],confirm_open=True,**req))
            self.assertEqual(next(t for t in dashboard(db)['tx'] if t['id']==r['id'])['category'],'Alltag / Lebensmittel')

    def test_category_direction_enforced_for_single_and_batch_and_rules(self):
        with closing(existing_ledger(self.path)) as db:
            rows=dashboard(db)['tx']; income=next(t['id'] for t in rows if t['cents']>0); expense=next(t['id'] for t in rows if t['cents']==-2000)
            for i,cat in ((income,'Alltag / Shopping'),(expense,'Einnahmen / Kapital')):
                with self.assertRaisesRegex(ValueError,'Transaktionsart'):
                    apply(db,dict(op='classify',ids=[i],category=cat))
                with self.assertRaisesRegex(ValueError,'Transaktionsart'):
                    change(db,dict(op='categorize',id=i,category=cat))
                with self.assertRaises(ValueError):
                    change(db,dict(op='batch-preview',ids=[i],field='category',value=cat))
            with self.assertRaises(ValueError):
                change(db,dict(op='batch-preview',ids=[income,expense],field='category',value='Alltag / Shopping'))
            change(db,dict(op='rule',query='Edeka',category='Einnahmen / Kapital',retro=True));scan(db)
            self.assertNotEqual(next(t for t in dashboard(db)['tx'] if t['id']==expense)['proposal_category'],'Einnahmen / Kapital')
            apply(db,dict(op='classify',ids=[expense],category='Alltag / Shopping'))
            with self.assertRaisesRegex(ValueError,'Transaktionsart'):
                change(db,dict(op='categorize',id=expense,category='Einnahmen / Gehalt'))

    def test_batch_type_restore_prior_category_and_release_link(self):
        with closing(existing_ledger(self.path)) as db:
            s=dashboard(db); row=next(r for r in s['tx'] if r['cents']==-2000); i=row['id']
            change(db,dict(op='categorize',id=i,category='Alltag / Lebensmittel'))
            req=dict(ids=[i],field='type',value='external-transfer',own_account='Depot')
            p=change(db,dict(op='batch-preview',**req)); self.assertEqual(p['delta'],[0,-2000])
            with self.assertRaises(ValueError): change(db,dict(op='batch-apply',token=p['token'],confirm_type=True,**req))
            change(db,dict(op='batch-apply',token=p['token'],confirm_type=True,confirmed_own=True,**req))
            self.assertIsNone(next(r for r in dashboard(db)['tx'] if r['id']==i)['category'])
            req.update(value='normal'); p=change(db,dict(op='batch-preview',**req))
            change(db,dict(op='batch-apply',token=p['token'],confirm_type=True,**req))
            s=dashboard(db); self.assertEqual(next(r for r in s['tx'] if r['id']==i)['category'],'Alltag / Lebensmittel'); self.assertEqual(s['done'],1)
            a=next(r['id'] for r in s['tx'] if r['cents']==-8000); b=next(r['id'] for r in s['tx'] if r['cents']==8000)
            apply(db,dict(op='manual-transfer',id=a,other=b)); p=change(db,dict(op='batch-preview',ids=[a,b],field='type',value='normal'))
            self.assertEqual(p['eligible'],[])
            with self.assertRaises(ValueError): apply(db,dict(op='release-transfer',id=a))
            apply(db,dict(op='release-transfer',id=a,confirmed=True)); self.assertEqual(dashboard(db)['links'],[])
            self.assertEqual(dashboard(db)['income'],8000)
            apply(db,dict(op='undo')); self.assertEqual(dashboard(db)['income'],0)

    def test_shared_batch_preview_and_undo_never_touch_relationships(self):
        with closing(existing_ledger(self.path)) as db:
            s=dashboard(db); a=next(r['id'] for r in s['tx'] if r['cents']==-8000); b=next(r['id'] for r in s['tx'] if r['cents']==8000)
            apply(db,dict(op='manual-transfer',id=a,other=b)); base=dashboard(db)
            self.assertEqual((base['income'],base['expenses'],base['done']),(0,36500,2))
            with self.assertRaises(ValueError): apply(db,dict(op='external-transfer',id=a,own_account='Mein Depot',confirmed_own=True))
            regular=next(r for r in base['tx'] if r['cents']==-2000); i=regular['id']
            change(db,dict(op='categorize',id=i,category='Alltag / Lebensmittel'))
            request=dict(ids=[a,b,i,next(r['id'] for r in base['tx'] if r['cents']==-4500)],field='category',value='Alltag / Shopping')
            p=change(db,dict(op='batch-preview',**request)); self.assertEqual((p['open'],set(p['skipped'])),(1,{a,b}))
            with self.assertRaises(ValueError): change(db,dict(op='batch-apply',token=p['token'],**request))
            change(db,dict(op='batch-apply',token=p['token'],confirm_open=True,**request)); scan(db)
        with closing(existing_ledger(self.path)) as db:
            s=dashboard(db); self.assertEqual((s['done'],s['income'],s['expenses']),(4,0,36500))
            self.assertEqual(next(r for r in s['tx'] if r['id']==i)['category'],'Alltag / Shopping')
            apply(db,dict(op='undo')); t=dashboard(db)
            self.assertEqual(t['done'],3); self.assertEqual(t['links'],s['links']); self.assertEqual(t['expenses'],s['expenses'])
            self.assertEqual(next(r for r in t['tx'] if r['id']==i)['category'],'Alltag / Lebensmittel')
            request.update(field='tax',value='Gesundheit'); p=change(db,dict(op='batch-preview',**request))
            change(db,dict(op='batch-apply',token=p['token'],**request)); tax=dashboard(db)
            self.assertEqual(tax['done'],3); self.assertEqual(next(r for r in tax['tx'] if r['id']==i)['tax_cents'],2000)
            apply(db,dict(op='undo')); self.assertIsNone(next(r for r in dashboard(db)['tx'] if r['id']==i)['tax_status'])
