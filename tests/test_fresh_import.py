import json
import sqlite3
import tempfile
import unittest
from codecs import BOM_UTF8
from contextlib import closing
from pathlib import Path

from finance import DB
from fresh_import import import_source, open_ledger, summary
from review_app import bootstrap, existing_ledger
from review_dashboard import dashboard
from review_engine import apply, scan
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

    def test_utf8_bom_overlap_preserves_booking_and_both_source_rows(self):
        # Derselbe synthetische Export, einmal mit und einmal ohne UTF-8-BOM.
        row = booking('-1.234,56', party='Prüfbüro', memo='"Muster; Größe ""S"""')
        with_bom = modern(A, row)
        self.assertTrue(import_source(self.db, 'mit-bom.csv', with_bom))
        self.assertTrue(import_source(self.db, 'ohne-bom.csv', with_bom.removeprefix(BOM_UTF8)))

        bookings = self.db.execute('SELECT id, day, cents, party, memo FROM bookings').fetchall()
        self.assertEqual(len(bookings), 1)
        booking_id, day, cents, party, memo = bookings[0]
        self.assertEqual((day, cents, party, memo),
                         ('2025-01-02', -123456, 'Prüfbüro', 'Muster; Größe "S"'))

        evidence = self.db.execute('''
            SELECT s.name, r.line, r.outcome, r.booking_id
            FROM source_rows AS r JOIN sources AS s ON s.id = r.source_id
            ORDER BY s.id
        ''')
        self.assertEqual([tuple(r) for r in evidence], [
            ('mit-bom.csv', 4, 'booking', booking_id),
            ('ohne-bom.csv', 4, 'overlap', booking_id),
        ])

    def test_repeated_same_file_rows_remain_distinct(self):
        row = booking('-10')
        import_source(self.db,'repeat.csv',modern(A,row,row))
        self.assertEqual(summary(self.db)['rows']['booking'],2)
        import_source(self.db,'overlap.csv',modern(A,row,start='02.01.2025'))
        self.assertEqual(summary(self.db)['rows']['suspect'],1)
        self.assertEqual(self.db.execute('SELECT count(*) FROM duplicate_candidates').fetchone()[0],2)

    def test_invalid_dates_and_amounts_are_logged_without_losing_valid_rows(self):
        invalid_date = booking('-20').replace('02.01.2025', '31.02.2025')
        import_source(
            self.db,
            'damaged.csv',
            modern(A, booking('-10'), invalid_date, booking('12,345'), booking('1.2.3'), booking('15')),
        )
        rows = list(self.db.execute(
            'SELECT line,outcome,booking_id,error FROM source_rows ORDER BY line'
        ))
        self.assertEqual(
            [(row['line'], row['outcome']) for row in rows],
            [(4, 'booking'), (5, 'error'), (6, 'error'), (7, 'error'), (8, 'booking')],
        )
        for row in rows[1:4]:
            self.assertIsNone(row['booking_id'])
            self.assertEqual(row['error'], 'Nicht unterstützte Buchungszeile.')
        bookings = list(self.db.execute('SELECT day,cents FROM bookings ORDER BY id'))
        self.assertEqual([(row['day'], row['cents']) for row in bookings], [
            ('2025-01-02', -1000),
            ('2025-01-02', 1500),
        ])
        self.assertEqual(summary(self.db)['rows']['error'], 3)
        self.assertEqual(summary(self.db)['reviewed'], 0)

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

    def test_empty_metadata_only_and_missing_header_inputs_fail_cleanly(self):
        cases = [
            (
                'empty.csv',
                b'',
                'Buchungskopf nicht gefunden; Datei wurde nicht importiert.',
            ),
            (
                'metadata-only.csv',
                f'Girokonto;{A}\nZeitraum;01.01.2025 - 31.01.2025\n'.encode('utf-8-sig'),
                'Buchungskopf nicht gefunden; Datei wurde nicht importiert.',
            ),
            (
                'missing-header.csv',
                f'Girokonto;{A}\nDatum;Betrag\n02.01.2025;-10,00\n'.encode('utf-8-sig'),
                'Buchungskopf nicht gefunden; Datei wurde nicht importiert.',
            ),
            (
                'unsupported-header.csv',
                f'Girokonto;{A}\nBuchungsdatum;Unbekannt\n02.01.2025;-10,00\n'.encode('utf-8-sig'),
                'Exportformat, Konto oder Buchungskopf nicht unterstützt.',
            ),
        ]

        for name, blob, expected_error in cases:
            with self.subTest(name=name):
                self.assertTrue(import_source(self.db, name, blob))
                source = self.db.execute(
                    'SELECT format, account, error FROM sources WHERE name=?',
                    (name,),
                ).fetchone()
                self.assertIsNone(source['format'])
                self.assertIsNone(source['account'])
                self.assertEqual(source['error'], expected_error)

        self.assertEqual(self.db.execute('SELECT count(*) FROM bookings').fetchone()[0], 0)
        self.assertEqual(self.db.execute('SELECT count(*) FROM source_rows').fetchone()[0], 0)
        before_valid = summary(self.db)
        self.assertEqual(before_valid['sources'], len(cases))
        self.assertEqual(before_valid['source_warnings'], len(cases))
        self.assertEqual(before_valid['accounts'], 0)
        self.assertEqual(before_valid['rows']['booking'], 0)
        self.assertTrue(import_source(self.db, 'valid.csv', modern(A, booking('-10,00', memo='Gültig'))))
        valid_source = self.db.execute(
            'SELECT format, error FROM sources WHERE name=?',
            ('valid.csv',),
        ).fetchone()
        self.assertEqual(valid_source['format'], 'modern')
        self.assertIsNone(valid_source['error'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM bookings').fetchone()[0], 1)
        after_valid = summary(self.db)
        self.assertEqual(after_valid['sources'], len(cases) + 1)
        self.assertEqual(after_valid['source_warnings'], len(cases))
        self.assertEqual(after_valid['accounts'], 1)
        self.assertEqual(after_valid['rows']['booking'], 1)


class DuplicateDecisionPersistenceTests(unittest.TestCase):
    def test_overlapping_imports_preserve_keep_and_discard_after_reopen(self):
        original = booking('-10', memo='Original')
        ambiguous = booking('-10', memo='Other reference')
        overlap = booking('-20', memo='Unique overlap')
        batch = modern(A, original, ambiguous, overlap)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'review.sqlite3'
            (root / 'first.csv').write_bytes(modern(A, original, overlap))
            bootstrap(path, root)

            with closing(existing_ledger(path)) as db:
                initial = {r['memo']: r['id'] for r in dashboard(db)['tx']}
                self.assertTrue(import_source(db, 'second.csv', batch))
                scan(db)
                pending = {r['memo']: r['id'] for r in dashboard(db)['tx']
                           if r['status'] == 'pending'}
                self.assertEqual(set(pending), {'Original', 'Other reference'})
                kept, discarded = pending['Original'], pending['Other reference']
                self.assertEqual([tuple(r) for r in db.execute(
                    'SELECT booking_id, candidate_id, exact_fingerprint '
                    'FROM duplicate_candidates ORDER BY booking_id'
                )], [(kept, initial['Original'], 1), (discarded, initial['Original'], 0)])
                apply(db, dict(op='duplicate', ids=[kept], keep=True))
                apply(db, dict(op='duplicate', ids=[discarded], keep=False))

            with closing(existing_ledger(path)) as db:
                statuses = {**dict.fromkeys(initial.values(), 'active'),
                            kept: 'active', discarded: 'excluded'}
                for source, blob, imported in (
                    ('renamed-copy.csv', batch, False),
                    ('third.csv', modern(A, overlap, start='02.01.2025'), True),
                ):
                    with self.subTest(source=source):
                        self.assertEqual(import_source(db, source, blob), imported)
                        scan(db)
                        view = dashboard(db)
                        by_id = {r['id']: r for r in view['tx']}
                        self.assertEqual({i: r['status'] for i, r in by_id.items()}, statuses)
                        self.assertEqual(view['expenses'], 4000)
                        for booking_id, keep in ((kept, True), (discarded, False)):
                            decision = by_id[booking_id]['decision']
                            self.assertEqual((decision['op'], decision['keep']), ('duplicate', keep))
                self.assertEqual(summary(db)['sources'], 3)
                self.assertEqual([tuple(r) for r in db.execute(
                    "SELECT outcome, booking_id FROM source_rows AS r "
                    "JOIN sources AS s ON s.id = r.source_id WHERE s.name = 'third.csv'"
                )], [('overlap', initial['Unique overlap'])])


if __name__ == '__main__':
    unittest.main()
