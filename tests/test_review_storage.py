import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import HTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

from review_app import IntegratedHandler, bootstrap, initialize
from review_engine import apply, dataset, safe_preview, scan
from review_dashboard import dashboard
from review_storage import VERSION, check, copy_verified, daily_backup
from .test_finance import A, booking, modern


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name); self.path=self.root/'review.sqlite3'
        (self.root/'test.csv').write_bytes(modern(A,booking('-10',party='Apotheke'),booking('-20',party='Apotheke')))
        bootstrap(self.path,self.root)
        with closing(self.connect()) as db: db.execute('PRAGMA user_version=1')

    def connect(self):
        db=sqlite3.connect(self.path); db.row_factory=sqlite3.Row; return db

    def test_migration_backup_captures_wal_and_rescan_preserves_decisions(self):
        with closing(self.connect()) as db:
            db.execute('PRAGMA journal_mode=WAL')
            ids=[r['id'] for r in dataset(db)['rows']]
            apply(db,dict(op='classify',ids=ids[:1],category='Alltag / Shopping'))
            apply(db,dict(op='defer',ids=ids[1:]))
            raw=list(map(tuple,db.execute('SELECT * FROM review_actions ORDER BY id')))
            before=dataset(db)
            self.assertTrue(self.path.with_suffix('.sqlite3-wal').exists())
            archived=initialize(self.path)
        self.assertEqual(check(self.path),VERSION)
        restored=copy_verified(archived,self.root/'restored.sqlite3')
        with closing(sqlite3.connect(restored)) as read:
            self.assertEqual(read.execute('SELECT * FROM review_actions ORDER BY id').fetchall(),raw)
        with self.assertRaises(FileExistsError): copy_verified(archived,self.path)
        with closing(self.connect()) as db:
            scan(db); view=dataset(db)
            self.assertEqual(list(map(tuple,db.execute('SELECT * FROM review_actions ORDER BY id'))),raw)
            self.assertEqual([view[k] for k in ('done','income','expenses','total')],[before[k] for k in ('done','income','expenses','total')])
            self.assertTrue(next(r for r in view['rows'] if r['id']==ids[1])['deferred'])
            apply(db,dict(op='resume',ids=ids[1:]))
        with closing(self.connect()) as db:
            self.assertFalse(any(r['deferred'] for r in dataset(db)['rows']))

    def test_automatic_filter_does_not_hide_open_rows_or_confirmed_duplicates(self):
        from fresh_import import import_source
        with closing(self.connect()) as db:
            import_source(db,'later.csv',modern(A,booking('-10',party='PayPal',memo='Bestellung 100')))
            scan(db); view=dataset(db)
            pending=next(r['id'] for r in view['rows'] if r['import_status']=='pending_duplicate')
            apply(db,dict(op='duplicate',ids=[pending],keep=False))
            view=dataset(db)
            manual={i for g in view['groups'] for i in g['ids']}
            excluded_by_gate={i for ids in safe_preview(view)['excluded'].values() for i in ids}
            self.assertTrue(excluded_by_gate)
            self.assertTrue(excluded_by_gate<=manual)
            dashboard_rows={r['id']:r for r in dashboard(db)['tx']}
            self.assertEqual(set(dashboard_rows),manual|{pending})
            self.assertTrue(dashboard_rows[pending]['reviewed'])
            self.assertEqual(dashboard_rows[pending]['status'],'excluded')

    def test_missing_or_corrupt_is_not_recreated(self):
        empty=self.root/'missing.sqlite3'
        with self.assertRaisesRegex(ValueError,'fehlt'): initialize(empty)
        self.assertFalse(empty.exists())
        bad=self.root/'broken.sqlite3'; bad.write_bytes(b'not a database')
        with self.assertRaises(sqlite3.DatabaseError): initialize(bad)
        self.assertEqual(bad.read_bytes(),b'not a database')

    def test_rotation_does_not_delete_migration_backup(self):
        archived=initialize(self.path)
        folder=archived.parent
        for i in range(20): (folder/f'review-auto-20000101-{i:06}.sqlite3').touch()
        daily_backup(self.path)
        self.assertTrue(archived.exists())
        self.assertEqual(len(list(folder.glob('review-auto-*.sqlite3'))),14)

    def test_one_server_serves_both_and_skip_is_persistent(self):
        initialize(self.path)
        with HTTPServer(('127.0.0.1',0),IntegratedHandler) as server:
            server.db_path=self.path
            thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            def call(path, data=None, token=None):
                headers={'X-Local-Token':token} if token else {}
                with urlopen(Request(f'http://127.0.0.1:{server.server_port}'+path,data=data,headers=headers),timeout=5) as r:
                    return r.read()
            try:
                self.assertIn(b'Finanzassistent',call('/'))
                self.assertIn(b'data-view="tax"',call('/'))
                self.assertIn(b'aria-current="page"',call('/assistant'))
                s=json.loads(call('/review/state')); ids=s['groups'][0]['ids']
                from urllib.error import HTTPError
                for path,payload in [('/review/action',dict(op='classify',ids=ids[:1],category='Einnahmen / Kapital')),('/api/action',dict(op='categorize',id=ids[0],category='Einnahmen / Kapital')),('/api/action',dict(op='batch-preview',ids=ids,field='category',value='Einnahmen / Kapital'))]:
                    with self.assertRaises(HTTPError) as err:
                        call(path,json.dumps(payload).encode(),s['token'])
                    self.assertEqual(err.exception.code,400); err.exception.close()
                call('/review/action',json.dumps(dict(op='classify',ids=ids[:1],category='Gesundheit / Apotheke & Behandlung')).encode(),s['token'])
                before=json.loads(call('/api/state')); i=ids[0]
                self.assertEqual(next(r for r in before['tx'] if r['id']==i)['category'],'Gesundheit / Apotheke & Behandlung')
                call('/api/action',json.dumps(dict(op='categorize',id=i,category='Alltag / Shopping')).encode(),before['token'])
                after=json.loads(call('/api/state')); self.assertEqual(after['done'],1)
                self.assertEqual((after['income'],after['expenses']),(before['income'],before['expenses']))
                self.assertEqual(next(r for r in json.loads(call('/review/state'))['rows'] if r['id']==i)['effective_category'],'Alltag / Shopping')
                call('/api/action',json.dumps(dict(op='tax',id=i,status='confirmed',group='Gesundheit',cents=500,note='Teilbetrag')).encode(),before['token'])
                tax=next(r for r in json.loads(call('/api/state'))['tx'] if r['id']==i)
                self.assertEqual((tax['tax_status'],tax['tax_group'],tax['tax_cents']),('confirmed','Gesundheit',500))
                reviewed=next(r for r in json.loads(call('/review/state'))['rows'] if r['id']==i)
                self.assertEqual((reviewed['effective_category'],reviewed['effective_tax']),('Alltag / Shopping','Gesundheit'))
                self.assertEqual(json.loads(call('/api/state'))['done'],1)
                ids=ids[1:]
                call('/review/action',json.dumps(dict(op='defer',ids=ids)).encode(),s['token'])
                s=json.loads(call('/review/state')); self.assertEqual(s['done'],1)
                self.assertEqual({r['id'] for r in s['rows'] if r['deferred']},set(ids))
            finally:
                server.shutdown(); thread.join()
        with closing(self.connect()) as db:
            rows=dataset(db)['rows']
            self.assertTrue(next(r for r in rows if r['id']==ids[0])['deferred'])
            self.assertEqual(next(r for r in rows if r['id']==i)['decision']['category'],'Alltag / Shopping')
