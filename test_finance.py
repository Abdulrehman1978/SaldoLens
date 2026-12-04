import unittest

from finance import action, auto_transfers, connect, import_csv, parse, snapshot

A, B = 'DE00123456780000000001', 'DE00123456780000000002'
HEADER = 'Buchungsdatum;Wertstellung;Status;Zahlungspflichtige*r;Zahlungsempfänger*in;Verwendungszweck;Umsatztyp;IBAN;Betrag (€);Gläubiger-ID;Mandatsreferenz;Kundenreferenz'


def modern(account, *rows, start='01.01.2025'):
    return ('\n'.join([f'Girokonto;{account}', f'Zeitraum:;{start} - 31.01.2025', HEADER, *rows])+'\n').encode('utf-8-sig')


def booking(amount, peer='', memo='', party='Testfirma'):
    return f'02.01.2025;03.01.2025;Gebucht;{party};{party};{memo};Überweisung;{peer};{amount};;;'


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.db = connect(':memory:')
        self.addCleanup(self.db.close)

    def test_legacy_cp1252_and_cents(self):
        blob = f'Kontonummer:;{A} / Girokonto;\nVon:;01.01.2025;\nBis:;31.01.2025;\nBuchungstag;Wertstellung;Buchungstext;Auftraggeber / Begünstigter;Verwendungszweck;Kontonummer;BLZ;Betrag (EUR);Gläubiger-ID;Mandatsreferenz;Kundenreferenz;\n02.01.2025;03.01.2025;Überweisung;Testbüro;;2;12345678;-1.234,56;;;;\n'.encode('cp1252')
        key, start, end, rows = parse(blob)
        self.assertEqual((key,start,end), (A[-18:],'2025-01-01','2025-01-31'))
        self.assertEqual((rows[0][2],rows[0][3],rows[0][6]), (-123456,'Testbüro',B[-18:]))

    def test_import_review_and_idempotence(self):
        first = modern(A,booking('-10,00',memo='A'))
        self.assertEqual(import_csv(self.db,first)['added'],1)
        self.assertTrue(import_csv(self.db,first)['known'])
        self.assertEqual(import_csv(self.db,modern(A,booking('-10,00',memo='A'),start='02.01.2025'))['duplicates'],1)
        self.assertEqual(import_csv(self.db,modern(A,booking('-10,00',memo='B')))['review'],1)
        pending = next(t for t in snapshot(self.db)['tx'] if t['status']=='pending')
        action(self.db,dict(op='duplicate',id=pending['id'],keep=False))
        self.assertEqual(len(snapshot(self.db)['tx']),1)

    def test_repeated_rows_within_single_file_are_not_collapsed(self):
        row = booking('-10,00')
        self.assertEqual(import_csv(self.db,modern(A,row,row))['added'],2)
        self.assertEqual(import_csv(self.db,modern(A,row,row,start='02.01.2025'))['review'],2)

    def test_transfer_requires_unique_bilateral_match(self):
        import_csv(self.db,modern(A,booking('-10,00',B),booking('-20,00')))
        import_csv(self.db,modern(B,booking('10,00',A),booking('20,00',A)))
        auto_transfers(self.db)
        s = snapshot(self.db)
        self.assertEqual(len(s['links']),1)
        self.assertEqual(len(s['transfers']),1)
        l = s['links'][0]
        action(self.db,dict(op='unlink',id=l['a'],other=l['b'],kind='transfer'))
        auto_transfers(self.db)
        self.assertEqual(snapshot(self.db)['links'],[])

    def test_manual_category_overrides_retro_rule_and_tax_is_separate(self):
        import_csv(self.db,modern(A,booking('-100,00',party='Apotheke')))
        t = snapshot(self.db)['tx'][0]
        self.assertEqual(t['tax_status'],'suggested')
        action(self.db,dict(op='categorize',id=t['id'],category='Shopping'))
        action(self.db,dict(op='rule',query='Apotheke',category='Gesundheit',retro=True))
        action(self.db,dict(op='tax',id=t['id'],status='confirmed',group='Gesundheit',cents=3000,note='Teilbetrag'))
        t = snapshot(self.db)['tx'][0]
        self.assertEqual((t['category'],t['tax_cents'],t['cents'],t['tax_status']),('Shopping',3000,-10000,'confirmed'))

    def test_category_group_changes_previous_automatic_labels_but_not_manual(self):
        import_csv(self.db,modern(A,booking('-10',party='Test Apotheke'),booking('-20',party='TEST Apotheke'),booking('-30',party='Test Apotheke'),booking('10',party='Test Apotheke')))
        rows = {t['cents']:t for t in snapshot(self.db)['tx']}
        self.assertEqual(rows[-1000]['category'],'Gesundheit')
        action(self.db,dict(op='categorize',id=rows[-3000]['id'],category='Shopping'))
        group, = snapshot(self.db)['category_groups']
        self.assertEqual(set(group['ids']),{rows[-1000]['id'],rows[-2000]['id']})
        with self.assertRaises(ValueError):
            action(self.db,dict(op='category-group',**{**group,'ids':[rows[-1000]['id']]},category='Spenden'))
        action(self.db,dict(op='category-group',**group,category='Spenden'))
        changed = {t['cents']:(t['category'],t['manual']) for t in snapshot(self.db)['tx']}
        self.assertEqual(changed,{-1000:('Spenden',1),-2000:('Spenden',1),-3000:('Shopping',1),1000:(None,0)})

    def test_category_group_only_updates_checked_rows(self):
        import_csv(self.db,modern(A,booking('-10',party='Test Apotheke'),booking('-20',party='Test Apotheke')))
        group, = snapshot(self.db)['category_groups']
        chosen, skipped = group['ids']
        with self.assertRaises(ValueError):
            action(self.db,dict(op='category-group',**group,category='Shopping',selected=[]))
        action(self.db,dict(op='category-group',**group,category='Shopping',selected=[chosen]))
        rows = {t['id']:t for t in snapshot(self.db)['tx']}
        self.assertEqual((rows[chosen]['category'],rows[chosen]['manual']),('Shopping',1))
        self.assertEqual((rows[skipped]['category'],rows[skipped]['manual']),('Gesundheit',0))

    def test_transfer_series_only_confirms_checked_pairs_and_can_reject_other_pair(self):
        import_csv(self.db,modern(A,booking('-10',memo='Sparplan'),booking('-20',memo='Sparplan')))
        import_csv(self.db,modern(B,booking('10'),booking('20')))
        series, = snapshot(self.db)['transfer_series']
        chosen, skipped = series
        with self.assertRaises(ValueError):
            action(self.db,dict(op='transfer-series',pairs=series,selected=[]))
        action(self.db,dict(op='transfer-series',pairs=series,selected=[chosen]))
        state = snapshot(self.db)
        self.assertEqual(state['links'],[dict(a=chosen['a'],b=chosen['b'],kind='transfer')])
        self.assertEqual(state['transfers'],[skipped])
        action(self.db,dict(op='no-transfer',id=skipped['a'],other=skipped['b']))
        self.assertEqual(snapshot(self.db)['transfers'],[])

    def test_transfer_series_needs_complete_unambiguous_group(self):
        import_csv(self.db,modern(A,*(booking(f'-{n}',memo='Miete etc.') for n in (10,20,30))))
        import_csv(self.db,modern(B,booking('10'),booking('20'),booking('30'),booking('30',memo='Zweiter Kandidat')))
        series, = snapshot(self.db)['transfer_series']
        self.assertEqual(len(series),2)
        with self.assertRaises(ValueError):
            action(self.db,dict(op='transfer-series',pairs=series[:1]))
        action(self.db,dict(op='transfer-series',pairs=series))
        state=snapshot(self.db)
        self.assertEqual(len(state['links']),2)
        self.assertEqual(len(state['transfers']),2)
        self.assertFalse(state['transfer_series'])

    def test_transfer_scan_uses_confirmed_history_for_longer_window(self):
        def dated(amount, booking_day, memo=''):
            return booking(amount,memo=memo).replace('02.01.2025',f'{booking_day:02}.01.2025')
        import_csv(self.db,modern(A,*(dated('-10',d,'Gemeinschaft') for d in (2,12,22)),dated('-40',22,'Anderes')))
        import_csv(self.db,modern(B,*(dated('10',d) for d in (2,12,27)),dated('40',27)))
        state=snapshot(self.db)
        self.assertEqual(len(state['transfers']),2)
        series, = state['transfer_series']
        action(self.db,dict(op='transfer-series',pairs=series))
        state=snapshot(self.db)
        p, = state['transfers']
        self.assertEqual((p['gap'],p['history'],p['strong']), (5,2,False))
        auto_transfers(self.db)
        self.assertEqual(len(snapshot(self.db)['links']),2)

    def test_suggestions_learn_only_from_unanimous_manual_labels(self):
        import_csv(self.db,modern(A,*(booking(f'-{n}',party='Beispiel') for n in (10,20,30,40))))
        state=snapshot(self.db)
        self.assertFalse(state['suggestions'])
        a,b,c,d = [t['id'] for t in state['tx']]
        for i in [a,b]:
            action(self.db,dict(op='categorize',id=i,category='Shopping'))
        suggestion, = snapshot(self.db)['suggestions']
        self.assertEqual(suggestion['ids'],[c,d])
        action(self.db,dict(op='category-suggestion',category='Shopping',selected=[c]))
        action(self.db,dict(op='categorize',id=a,category='Spenden'))
        self.assertFalse(snapshot(self.db)['suggestions'])

    def test_refund_validation(self):
        import_csv(self.db,modern(A,booking('-100,00'),booking('30,00'),booking('120,00')))
        ids = {t['cents']:t['id'] for t in snapshot(self.db)['tx']}
        with self.assertRaises(ValueError):
            action(self.db,dict(op='refund',id=ids[-10000],other=ids[12000]))
        action(self.db,dict(op='refund',id=ids[-10000],other=ids[3000]))
        self.assertEqual(snapshot(self.db)['links'][0]['kind'],'refund')


if __name__ == '__main__':
    unittest.main()
