import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from finance import DB
from fresh_import import import_source, open_ledger, summary
from .test_finance import A, booking, modern


class FreshImportTests(unittest.TestCase):
    def setUp(self):
        self.db = open_ledger(':memory:')
        self.addCleanup(self.db.close)

    def test_idempotence_overlap_and_conflict_have_provenance(self):
        row = booking('-10,00',memo='Zweck')
        original = modern(A,row)
        self.assertTrue(import_source(self.db,'a.csv',original))
        self.assertFalse(import_source(self.db,'renamed.csv',original))
        self.assertTrue(import_source(self.db,'b.csv',modern(A,row,start='02.01.2025')))
        self.assertTrue(import_source(self.db,'c.csv',modern(A,booking('-10,00',memo='anderer Zweck'))))
        evidence = list(self.db.execute('SELECT * FROM source_rows ORDER BY source_id,line'))
        self.assertEqual([r['outcome'] for r in evidence], ['booking','overlap','suspect'])
        self.assertEqual(evidence[0]['booking_id'],evidence[1]['booking_id'])
        self.assertEqual(json.loads(evidence[0]['raw_json'])[5],'Zweck')
        pending = self.db.execute('SELECT * FROM duplicate_candidates').fetchone()
        self.assertEqual((pending['booking_id'],pending['candidate_id'],pending['exact_fingerprint']), (evidence[2]['booking_id'],evidence[0]['booking_id'],0))
        self.assertEqual(summary(self.db)['reviewed'],0)

    def test_repeated_same_file_rows_remain_distinct(self):
        row = booking('-10')
        import_source(self.db,'repeat.csv',modern(A,row,row))
        self.assertEqual(summary(self.db)['rows']['booking'],2)
        import_source(self.db,'overlap.csv',modern(A,row,start='02.01.2025'))
        self.assertEqual(summary(self.db)['rows']['suspect'],1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM duplicate_candidates').fetchone()[0],2)

    def test_bad_row_is_logged_and_good_rows_survive(self):
        import_source(self.db,'damaged.csv',modern(A,booking('-10'),booking('ungültig'),booking('15')))
        rows = list(self.db.execute('SELECT line,outcome,booking_id FROM source_rows ORDER BY line'))
        self.assertEqual([(r['line'],r['outcome']) for r in rows],[(4,'booking'),(5,'error'),(6,'booking')])
        self.assertIsNone(rows[1]['booking_id'])
        self.assertEqual(summary(self.db)['reviewed'],0)

    def test_multiline_record_tracks_physical_start_line(self):
        blob = modern(A,booking('-10',memo='"erste Zeile\nzweite Zeile"'),booking('10'))
        import_source(self.db,'multiline.csv',blob)
        rows = list(self.db.execute('SELECT line,raw_json FROM source_rows ORDER BY line'))
        self.assertEqual([r['line'] for r in rows],[4,6])
        self.assertEqual(json.loads(rows[0]['raw_json'])[5],'erste Zeile\nzweite Zeile')

    def test_legacy_encoding_and_amount(self):
        blob = f'Kontonummer:;{A} / Girokonto;\nVon:;01.01.2025;\nBis:;31.01.2025;\nBuchungstag;Wertstellung;Buchungstext;Auftraggeber / Begünstigter;Verwendungszweck;Kontonummer;BLZ;Betrag (EUR);Gläubiger-ID;Mandatsreferenz;Kundenreferenz;\n02.01.2025;03.01.2025;Überweisung;Testbüro;;2;12345678;-1.234,56;;;;\n'.encode('cp1252')
        import_source(self.db,'legacy.csv',blob)
        self.assertEqual(tuple(self.db.execute('SELECT format,encoding,period_start FROM sources').fetchone()),('legacy','cp1252','2025-01-01'))
        self.assertEqual(tuple(self.db.execute('SELECT cents,party FROM bookings').fetchone()),(-123456,'Testbüro'))

    def test_other_database_never_modified(self):
        with self.assertRaises(ValueError):
            open_ledger(DB)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'foreign.sqlite3'
            with closing(sqlite3.connect(path)) as db:
                db.execute('CREATE TABLE original (id INT)')
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                open_ledger(path)
            self.assertEqual(path.read_bytes(),before)
            fresh = Path(folder)/'fresh.sqlite3'
            with closing(open_ledger(fresh)) as db:
                import_source(db,'a.csv',modern(A,booking('10')))
            with closing(open_ledger(fresh)) as db:
                self.assertEqual(summary(db)['rows']['booking'],1)


if __name__ == '__main__':
    unittest.main()
