from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from urllib.error import URLError
import json

from quality_review import connect_read,raw_rows,token
from quality_v2 import ModelV2, VERSION, candidate, checkpoint, inputs, objective_metrics, sample, score_independent, validate
from review_app import bootstrap,existing_ledger
from review_engine import apply
from .test_finance import A,B,modern
from .test_review import dated


class QualityV2Tests(TestCase):
    def fixture(self,root):
        (root/'a.csv').write_bytes(modern(A,dated('-28',2,party='EDEKA',memo='Kartenzahlung'),dated('-40',3,party='Unbekannt',memo='Überweisung'),dated('-32',4,party='EDEKA',memo='Kartenzahlung')))
        (root/'b.csv').write_bytes(modern(B,dated('-28',2,party='EDEKA',memo='Kartenzahlung')))
        path=root/'review.sqlite3';bootstrap(path,root);return path

    def test_sample_freezes_inputs_and_unknown_ownership_not_a_correction(self):
        with TemporaryDirectory() as folder:
            path=self.fixture(Path(folder))
            with closing(connect_read(path)) as db: rows=raw_rows(db)
            facts=inputs(rows); old=dict(items=[dict(id=1)]); pick=sample(rows,facts,old,{1},size=3)
            self.assertEqual(set(pick),{2,3,4}); self.assertEqual(pick,sample(rows,facts,old,{1},size=3))
            self.assertNotEqual(facts[1]['payload'],facts[3]['payload']); self.assertNotEqual(facts[1]['payload'],facts[4]['payload'])
            blind={str(r['id']):candidate(r,facts[r['id']]) for r in rows}
            with closing(existing_ledger(path)) as db:
                apply(db,dict(op='external-transfer',id=2,own_account='Eigenes Konto',confirmed_own=True))
                with db:db.execute('DELETE FROM proposals')
            before=path.read_bytes()
            with closing(connect_read(path)) as db:new=raw_rows(db)
            self.assertEqual(inputs(new),facts)
            r=validate(dict(version=VERSION,raw_hash=token(rows),predictions=blind),path)
            self.assertEqual(r['agreement']['art']['systemgrenze'],1)
            self.assertFalse(any(t['id']==2 for t in r['items']));self.assertEqual(path.read_bytes(),before)

    def test_schema_and_objective_guard(self):
        m=object.__new__(ModelV2); m.model='fixture:4b';m.attempts=0
        good=dict(art='Ausgabe',cat='Unklar',cost='Unklar',tax='Kein Hinweis',saving='Unklar',evidence='Nicht eindeutig')
        def request(path,payload):
            self.assertEqual(path,'/api/generate');self.assertFalse(payload['think']);self.assertEqual(payload['options']['temperature'],0)
            self.assertEqual(set(payload['format']['required']),set(good));return {'response':json.dumps(good)}
        m.request=request
        self.assertEqual(m.infer_one({'party':'?','cents':-20})['category'],'')
        m.request=lambda *a:{'response':json.dumps(dict(good,art='Halluzination'))}
        with self.assertRaises(ValueError):m.infer_one({})
        counted=objective_metrics([dict(id=1,cents=-20)],{1:dict(known_other=False,pairs=[],refund=[])},{'1':dict(art='Umbuchung',category='Einnahmen / Gehalt')})
        self.assertEqual((counted['category_direction_or_type_conflict'],counted['transfer_without_ownership_evidence']),(1,1))

    def test_independent_labels_distinguish_abstention_ambiguity_and_false_positives(self):
        row=dict(id=1,day='2026-01-01',cents=-323,party='Test',memo='Original',expected=dict(category='A',art=['Ausgabe','Erstattung'],cost={'not_decidable':True},tax=None))
        blind=dict(predictions={'1':dict(category='B',art='Ausgabe',cost='Unklar')})
        scored=score_independent(dict(rows=[row]),blind,{1:(row,dict(category='A',art='Erstattung'))})
        self.assertEqual(scored['category']['falsch positiver Korrekturvorschlag'],1)
        self.assertEqual(scored['art']['mehrere fachlich zulässig'],1)
        self.assertEqual(scored['cost']['nicht entscheidbar'],1)
        self.assertNotIn('tax',scored)

    def test_checkpoint_survives_network_failure_and_refuses_wrong_payload(self):
        class Stub:
            model='fixture:4b';digest='demo';failures=0;attempts=0
            def __init__(self,break_at):self.seen=[];self.break_at=break_at
            def infer_one(self,p):
                self.seen.append(p['x'])
                if p['x']==self.break_at:raise URLError('offline')
                return {'art':'unklar'}
            def telemetry(self):pass
            def metadata(self):return {}
        with TemporaryDirectory() as folder:
            path=Path(folder)/'checkpoint.json'; rows=[dict(id=i) for i in (1,2,3)]; facts={i:{'payload':{'x':i}} for i in (1,2,3)}
            with self.assertRaises(URLError):checkpoint(path,rows,facts,Stub(2))
            m=Stub(None);data=checkpoint(path,rows,facts,m);self.assertEqual(m.seen,[2,3]);self.assertEqual(len(data['values']),3)
            facts[1]['payload']['x']=999
            with self.assertRaises(ValueError):checkpoint(path,rows,facts,m)
