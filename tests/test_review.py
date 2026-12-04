import json
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import HTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from fresh_import import import_source, open_ledger
from review_app import ReviewHandler, bootstrap
from review_engine import apply, dataset, learning_preview, prepare, safe_preview, scan, state
from .test_finance import A, B, booking, modern


def dated(n, day, **fields):
    return booking(n,**fields).replace('02.01.2025',f'{day:02}.01.2025')


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.db=open_ledger(':memory:'); self.addCleanup(self.db.close); prepare(self.db)

    def load(self, a, b=()):
        import_source(self.db,'a.csv',modern(A,*a))
        if b: import_source(self.db,'b.csv',modern(B,*b))
        scan(self.db)
        return dataset(self.db)

    def test_recurring_transfers_discovered_without_history_and_reversible(self):
        s=self.load([dated('-4000',2,memo='Miete etc.'),dated('-4000',15,memo='Miete etc.')],
                    [dated('4000',6),dated('4000',20)])
        self.assertEqual((s['total'],s['done'],s['income'],s['expenses']),(4,0,400000*2,400000*2))
        series,=s['series']; self.assertEqual(len(series),2)
        apply(self.db,dict(op='link-many',pairs=[[series[0]['a'],series[0]['b']]]))
        s=dataset(self.db); self.assertEqual((s['done'],s['income'],s['expenses']),(2,400000,400000))
        apply(self.db,dict(op='undo')); self.assertEqual(dataset(self.db)['done'],0)

    def test_competing_transfers_low_evidence_and_mutually_exclusive(self):
        s=self.load([dated('-50',2,peer=B,memo='Sparplan')], [dated('50',2,peer=A),dated('50',3,peer=A)])
        self.assertEqual(len(s['pairs']),2); self.assertTrue(all(p['confidence']=='niedrig' for p in s['pairs']))
        p,q=s['pairs']; apply(self.db,dict(p,op='link'))
        with self.assertRaises(ValueError): apply(self.db,dict(q,op='link'))
        self.assertEqual(dataset(self.db)['income'],5000)

    def test_recurring_rent_and_parental_benefit_are_not_refunds(self):
        s=self.load([dated('-350',d,party='Beispiel',memo='Miete') for d in (2,12,22)]+
                    [dated('1577,39',26,party='Beispiel',memo='Elterngeld'),
                     dated('350',27,party='Beispiel',memo='Elterngeld')])
        self.assertEqual(s['pairs'],[])

    def test_generic_credit_and_recurring_rent_do_not_create_refund_chains(self):
        payments=[dated('-350',d,party='Beispiel',memo='Miete') for d in (2,12,22)]
        s=self.load(payments+[dated('350',26,party='Beispiel',memo='Gutschrift'),
                              dated('100',27,party='Beispiel',memo='Erstattung')])
        self.assertEqual(s['pairs'],[])

    def test_specific_reference_disambiguates_recurring_expenses_and_multiple_refunds(self):
        def ref(row, reference): return row+reference
        expenses=[ref(dated('-350',d,party='Beispiel',memo='Miete'),f'ZAHLUNG{d:04}') for d in (2,12,22)]
        refunds=[ref(dated(n,d,party='Beispiel',memo='Mieter Rückzahlung'),'ZAHLUNG0022') for n,d in [('70',25),('40',27)]]
        s=self.load(expenses+refunds)
        self.assertEqual(len(s['pairs']),2)
        self.assertTrue(all(p['reference'] for p in s['pairs']))
        self.assertEqual(len({p['a'] for p in s['pairs']}),1)
        for p in s['pairs']:
            apply(self.db,dict(op='relationship-review',a=p['a'],b=p['b'],proposed='refund',kind='refund'))
        self.assertEqual(dataset(self.db)['expenses'],94000)

    def test_repeated_refund_family_rejections_suppress_weak_future_matches(self):
        s=self.load([dated('-350',2,party='Beispiel',memo='Miete')]+
                    [dated(n,d,party='Beispiel',memo='Erstattung') for n,d in [('50',12),('60',15),('70',19)]])
        self.assertEqual(len(s['pairs']),3)
        p=s['pairs'][0]
        apply(self.db,dict(op='relationship-review',a=p['a'],b=p['b'],proposed='refund',kind='none'))
        scan(self.db); w=learning_preview(self.db,dataset(self.db)); self.assertEqual(len(w['pairs']),2)
        q=w['pairs'][0]
        apply(self.db,dict(op='learn-relationship',kind='none',pairs=[[q['a'],q['b'],'refund']]))
        scan(self.db); self.assertEqual(dataset(self.db)['pairs'],[])
        self.assertEqual(dataset(self.db)['done'],0)
        apply(self.db,dict(op='undo')); scan(self.db); self.assertEqual(len(dataset(self.db)['pairs']),2)

    def test_competing_credits_can_be_reviewed_in_one_reversible_action(self):
        s=self.load([dated('-50',2),dated('-60',3,memo='Andere Ware'),dated('20',5,memo='Erstattung')])
        pairs=s['pairs']; self.assertEqual(len(pairs),2)
        requested=[[p['a'],p['b'],p['kind']] for p in pairs]
        with self.assertRaises(ValueError): apply(self.db,dict(op='reject-credit',credit=pairs[0]['b'],pairs=requested[:1]))
        apply(self.db,dict(op='reject-credit',credit=pairs[0]['b'],pairs=requested))
        self.assertFalse(dataset(self.db)['pairs']); self.assertEqual(dataset(self.db)['done'],0)
        apply(self.db,dict(op='undo')); self.assertEqual(len(dataset(self.db)['pairs']),2)

    def test_partial_refunds_cannot_exceed_expense(self):
        s=self.load([dated('-100',2), dated('40',5,memo='Erstattung'), dated('70',6,memo='Erstattung')])
        self.assertEqual(len(s['pairs']),2)
        p,q=s['pairs']; apply(self.db,dict(p,op='link'))
        with self.assertRaises(ValueError): apply(self.db,dict(q,op='link'))
        self.assertEqual(dataset(self.db)['done'],1)

    def test_refund_origin_cannot_later_be_removed_as_transfer(self):
        s=self.load([dated('-100',2),dated('40',5,memo='Erstattung')],[dated('100',2)])
        refund=next(p for p in s['pairs'] if p['kind']=='refund')
        transfer=next(p for p in s['pairs'] if p['kind']=='transfer')
        apply(self.db,dict(refund,op='link'))
        with self.assertRaises(ValueError): apply(self.db,dict(transfer,op='link'))
        self.assertEqual(dataset(self.db)['expenses'],6000)

    def test_platform_labels_need_a_purchase_purpose_and_do_not_train_opaque_orders(self):
        s=self.load([dated('-15',2,party='Amazon',memo='Bestellung 1234'),
                     dated('-15',3,party='Amazon',memo='Bestellung 5678'),
                     dated('-40',4,party='PayPal',memo='Bahnticket'),
                     dated('-10',5,party='PayPal',memo='Apotheke'),
                     dated('15',6,party='Amazon',memo='Erstattung 5678')])
        opaque=[r for r in s['rows'] if r['party']=='Amazon']
        self.assertTrue(all(not r['proposal']['category'] for r in opaque))
        self.assertFalse(s['pairs'])
        self.assertTrue(all(len(g['ids'])==1 for g in s['groups']))
        outputs={r['memo']:r['proposal']['category'] for r in s['rows']}
        self.assertEqual(outputs['Bahnticket'],'Mobilität / Verkehr')
        self.assertEqual(outputs['Apotheke'],'Gesundheit / Apotheke & Behandlung')
        apply(self.db,dict(op='classify',ids=[opaque[-1]['id']],category='Alltag / Shopping'))
        scan(self.db)
        self.assertFalse(next(r for r in dataset(self.db)['rows'] if r['memo']=='Bestellung 5678')['proposal']['category'])

    def test_reclassify_same_account_as_reversal_and_undo(self):
        s=self.load([dated('-100',2),dated('100',3,memo='Erstattung')])
        p,=s['pairs']; payload=dict(op='relationship-review',a=p['a'],b=p['b'],proposed=p['kind'])
        with self.assertRaises(ValueError): apply(self.db,dict(payload,kind='transfer'))
        apply(self.db,dict(payload,kind='reversal'))
        self.assertIn((p['a'],p['b'],'reversal'),state(self.db)[1]); s=dataset(self.db)
        self.assertEqual((s['done'],s['income'],s['expenses']),(2,0,0))
        apply(self.db,dict(op='undo')); self.assertEqual(len(dataset(self.db)['pairs']),1)

    def test_other_counterpart_persists_actual_pair_and_rejects_original(self):
        s=self.load([dated('-100',2,party='Einzug'),dated('100',4,party='Andere')],[dated('100',2)])
        p,=s['pairs']; replacement=next(r for r in s['rows'] if r['day']=='2025-01-04')
        apply(self.db,dict(op='relationship-review',a=p['a'],b=p['b'],proposed=p['kind'],kind='reversal',other=replacement['id']))
        decisions,links,rejected,_=state(self.db)
        self.assertIn((p['a'],replacement['id'],'reversal'),links)
        self.assertIn((p['a'],p['b'],'transfer'),rejected)
        self.assertNotIn(p['b'],decisions)
        self.assertEqual(dataset(self.db)['income'],10000)

    def test_relationship_rejection_is_reused_only_after_explicit_selection(self):
        s=self.load([dated('-50',day,party='Absender',memo='Wiederholt') for day in (2,12,22)],
                    [dated('50',day,party='Empfänger') for day in (2,12,22)])
        p=s['pairs'][0]
        apply(self.db,dict(op='relationship-review',a=p['a'],b=p['b'],proposed=p['kind'],kind='none'))
        s=dataset(self.db); self.assertEqual((s['done'],len(s['pairs'])),(0,2))
        w=learning_preview(self.db,s); self.assertEqual(len(w['pairs']),2)
        q=w['pairs'][0]
        apply(self.db,dict(op=w['op'],kind='none',pairs=[[q['a'],q['b'],q['kind']]]))
        s=dataset(self.db); self.assertEqual((s['done'],len(s['pairs']),s['income']),(0,1,15000))
        apply(self.db,dict(op='undo')); self.assertEqual(len(dataset(self.db)['pairs']),2)

    def test_correction_reclassifies_only_selected_similar_cases(self):
        s=self.load([dated('-20',day,party='Restaurant',memo='Essen') for day in (2,3,4)])
        i=s['rows'][0]['id']; apply(self.db,dict(op='classify',ids=[i],category='Alltag / Shopping'))
        scan(self.db); s=dataset(self.db); w=learning_preview(self.db,s)
        self.assertEqual(len(w['ids']),2)
        apply(self.db,dict(op=w['op'],ids=w['ids'][:1])); s=dataset(self.db)
        self.assertEqual(s['done'],2)
        self.assertEqual(sum(r['decision'] is None for r in s['rows']),1)

    def test_safe_gate_checks_held_out_merchants_and_undoes_one_batch(self):
        rows=[dated('-20',2,party=f'Restaurant {chr(97+i//26)}{chr(97+i%26)}lokal') for i in range(230)]
        s=self.load(rows+[dated('-40',3,party='Restaurant Pilot'),dated('-42',4,party='Restaurant Offen'),
                          dated('-10',1,party='PayPal',memo='Restaurant')])
        self.assertFalse(safe_preview(s)['enabled'])
        data=[]
        for r in s['rows']:
            if r['day']=='2025-01-02': data.append((json.dumps(dict(op='classify',ids=[r['id']],category='Freizeit / Gastronomie',tax='')),))
        self.db.executemany('INSERT INTO review_actions(data) VALUES (?)',data); self.db.commit()
        s=dataset(self.db); preview=safe_preview(s)
        self.assertTrue(preview['enabled']); self.assertEqual(len(preview['approved']),2)
        with self.assertRaises(ValueError): apply(self.db,dict(op='safe-classify',token='stale'))
        apply(self.db,dict(op='safe-classify',token=preview['token']))
        self.assertEqual(dataset(self.db)['done'],232)
        apply(self.db,dict(op='undo')); self.assertEqual(dataset(self.db)['done'],230)
        # An error in a held-out merchant closes the gate, even when most examples are right.
        import hashlib
        row=next(r for r in s['rows'] if r['day']=='2025-01-02' and hashlib.sha256(r['party'].lower().encode()).digest()[0]%3==0)
        self.db.execute('INSERT INTO review_actions(data) VALUES (?)',(json.dumps(dict(op='classify',ids=[row['id']],category='Alltag / Shopping',tax='')),))
        self.assertFalse(safe_preview(dataset(self.db))['enabled'])

    def test_category_reject_feedback_and_exceptions(self):
        s=self.load([dated('-10',2,party='Apotheke'),dated('-10',3,party='Apotheke'),dated('-999',4,party='Apotheke')])
        group,=s['groups']; outlier,=group['exceptions']; other=next(i for i in group['ids'] if i!=outlier)
        category=s['rows'][0]['proposal']['category']; self.assertTrue(category)
        apply(self.db,dict(op='reject-category',ids=[outlier],category=category))
        self.assertEqual(next(r for r in dataset(self.db)['rows'] if r['id']==outlier)['proposal']['category'],'')
        apply(self.db,dict(op='classify',ids=[other],category='Alltag / Shopping'))
        scan(self.db); s=dataset(self.db)
        self.assertEqual(s['done'],1)
        self.assertTrue(all(r['proposal']['category']=='Alltag / Shopping' for r in s['rows'] if r['id']!=other))
        self.assertEqual(next(r for r in s['rows'] if r['id']==other)['proposal']['category'],category)

    def test_confirmed_distinct_purposes_can_group_same_merchant_without_skipped_members(self):
        s=self.load([dated('-20',d,party='Restaurant Muster',memo=m) for d,m in ((2,'Mittagessen'),(3,'Abendessen'),(4,'Mittagessen'),(5,'Abendessen'),(6,'Reservierung'))])
        ids={r['day']:r['id'] for r in s['rows']}
        apply(self.db,dict(op='classify',ids=[ids['2025-01-02'],ids['2025-01-03']],category='Freizeit / Gastronomie'))
        scan(self.db); target={ids['2025-01-04'],ids['2025-01-05']}
        self.assertIn(target,[set(g['ids']) for g in dataset(self.db)['groups']])
        apply(self.db,dict(op='defer',ids=[ids['2025-01-05']])); scan(self.db)
        self.assertNotIn(target,[set(g['ids']) for g in dataset(self.db)['groups']])

    def test_skip_members_survive_rescan_and_can_resume_one_at_a_time(self):
        s=self.load([dated('-10',2,party='Apotheke'),dated('-12',3,party='Apotheke'),dated('-25',4,party='Andere')])
        ids=next(g['ids'] for g in s['groups'] if len(g['ids'])==2)
        apply(self.db,dict(op='defer',ids=ids)); scan(self.db)
        updated=dataset(self.db)
        self.assertEqual({r['id'] for r in updated['rows'] if r['deferred']},set(ids))
        self.assertEqual((updated['done'],updated['income'],updated['expenses']),(s['done'],s['income'],s['expenses']))
        apply(self.db,dict(op='resume',ids=ids[:1])); self.assertEqual(state(self.db)[3],set(ids[1:]))


class HttpEndToEnd(unittest.TestCase):
    def test_fresh_import_scan_review_new_import_restart_and_undo(self):
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder); path=folder/'review.sqlite3'
            (folder/'one.csv').write_bytes(modern(A,dated('-10',2,party='Apotheke'),dated('-20',3,memo='Intern')))
            (folder/'two.csv').write_bytes(modern(B,dated('20',3)))
            self.assertEqual(bootstrap(path,folder),(3,1))
            def connect_http():
                server=HTTPServer(('127.0.0.1',0),ReviewHandler); server.db_path=path
                thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
                base=f'http://127.0.0.1:{server.server_port}'
                def call(route,body=None,token=None):
                    with urlopen(Request(base+route,data=body,headers={'X-Local-Token':token} if token else {}),timeout=5) as res: return res.read()
                def stop(): server.shutdown(); thread.join(); server.server_close()
                return call,stop
            call,stop=connect_http()
            try:
                self.assertIn(b'Vollpr',call('/')); self.assertIn(b'data-op="start"',call('/review.js'))
                initial=json.loads(call('/review/state')); self.assertEqual(initial['done'],0)
                self.assertTrue(initial['complete']); self.assertTrue(all(r['proposal'] for r in initial['rows']))
                token=initial['token']; p,=initial['pairs']
                with self.assertRaises(HTTPError) as err: call('/review/action',b'{}')
                self.assertEqual(err.exception.code,403)
                err.exception.close()
                call('/review/action',json.dumps(dict(p,op='link')).encode(),token)
                s=json.loads(call('/review/state')); self.assertEqual((s['done'],s['income'],s['expenses']),(2,0,1000))
                r=next(r for r in s['rows'] if not r['decision'])
                call('/review/action',json.dumps(dict(op='classify',ids=[r['id']],category='Alltag / Shopping')).encode(),token)
                call('/review/import',modern(A,dated('-25',10,party='Apotheke')),token)
                s=json.loads(call('/review/state')); self.assertEqual(s['done'],3)
                self.assertEqual(next(r for r in s['rows'] if not r['decision'])['proposal']['category'],'Alltag / Shopping')
            finally: stop()
            call,stop=connect_http()
            try:
                s=json.loads(call('/review/state')); self.assertEqual(s['done'],3)
                call('/review/action',b'{"op":"undo"}',s['token'])
                self.assertEqual(json.loads(call('/review/state'))['done'],2)
            finally: stop()
            with closing(open_ledger(path)) as db: self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(),[])


if __name__=='__main__': unittest.main()
