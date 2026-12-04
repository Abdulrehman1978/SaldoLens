from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from review_app import bootstrap, existing_ledger
from review_dashboard import dashboard, change
from review_engine import apply
from .test_finance import A, B, modern
from .test_review import dated


class AnalyticsTest(unittest.TestCase):
    def test_series_tolerates_missing_month_price_change_and_quarterly_variation(self):
        from analytics import series_for, merchant
        data=[]
        for provider, days in [('Netflix',[('2025-01-02',1000),('2025-02-04',1000),('2025-04-03',1600),('2025-05-02',1600)]),
                               ('Stadtwerke',[('2025-01-04',5000),('2025-04-04',10000),('2025-07-05',6000)])]:
            for day,cents in days:
                data.append(dict(id=len(data)+1,day=day,cents=-cents,account='Girokonto 1',merchant=provider,party=provider,
                                 memo='Strom' if provider=='Stadtwerke' else 'Abo',category='',merchant_source='Normalisierte Gegenpartei',status='active',flow_kind='household'))
        series={s['merchant']:s for s in series_for(data)}
        self.assertEqual((series['Netflix']['cadence'],series['Netflix']['kind']),('Monatlich','Abo'))
        self.assertEqual(series['Stadtwerke']['cadence'],'Quartalsweise')
        self.assertEqual(merchant(dict(party='Amazon Payments Europe',memo='Bestellung'))[0],'Amazon / Amazon Payments')
        self.assertEqual(merchant(dict(party='PayPal',memo='Netflix'))[0],'Netflix')
    def test_energy_split_mandates_not_yearly_installments(self):
        from analytics import series_for
        rows=[]; refs={}
        for product,day in [('Gas',2),('Strom',12)]:
            for year in (2024,2025):
                for month in range(1,7):
                    i=len(rows)+1; refs[i]=f'Creditor / {product}Mandat / Zeitpunkt{i}'
                    rows.append(dict(id=i,day=f'{year}-{month:02}-{day:02}',cents=-(8800 if year==2024 else 9600),account='A',merchant='E.ON',party='E.ON',memo=f'Abschlag ({product}) {month}',category='Wohnen / Energie & Wasser',merchant_source='Normalisiert',status='active',flow_kind='household'))
        result=list(series_for(rows,refs))
        self.assertEqual({(s['product'].lower(),s['cadence'],len(s['ids'])) for s in result},{('gas','Monatlich',12),('strom','Monatlich',12)})
        self.assertEqual(len({i for s in result for i in s['ids']}),24)
        parking=[dict(t,merchant='Parkhaus',party='Parkhaus',memo='Parken',category='Mobilität / Fahrzeug') for t in rows[:3]]
        self.assertTrue(all(s['kind']!='Vertrag' for s in series_for(parking)))

    def test_cost_and_contract_annotations_survive_reopen_and_preserve_decisions(self):
        with TemporaryDirectory() as temp:
            root=Path(temp); path=root/'review.sqlite3'
            def monthly(month, amount, party='Anbieter', memo='Internet'):
                return dated(amount,3,party=party,memo=memo).replace('03.01.2025',f'03.{month:02}.2025')
            rent=[monthly(m,'-50' if m<4 else '-55') for m in range(1,5)]
            annual=[dated('-120',5,party='Versicherung',memo='Police').replace('2025',str(y)) for y in (2024,2025)]
            (root/'a.csv').write_bytes(modern(A,*rent,*annual,dated('-100',10,memo='ETF Sparplan'),dated('-10',11,memo='Depotgebühr'),dated('-15',12,party='PayPal',memo='Lidl Online'),dated('-25',13,party='PayPal',memo='Online Zahlung'),dated('-500',20,memo='Tagesgeld'),dated('-70',26,memo='Intern')))
            (root/'b.csv').write_bytes(modern(B,dated('70',26)))
            bootstrap(path,root)
            with closing(existing_ledger(path)) as db:
                rows=dashboard(db)['tx']; ids=lambda text:[r['id'] for r in rows if r['memo']==text]
                apply(db,dict(op='classify',ids=ids('Internet'),category='Kommunikation / Internet & Mobilfunk'))
                apply(db,dict(op='classify',ids=ids('Police'),category='Versicherungen / Beiträge'))
                apply(db,dict(op='classify',ids=ids('ETF Sparplan')+ids('Depotgebühr'),category='Finanzen / Sparen & Anlage'))
                apply(db,dict(op='external-transfer',id=ids('Tagesgeld')[0],own_account='Eigenes Tagesgeld',confirmed_own=True))
                apply(db,dict(op='manual-transfer',id=ids('Intern')[0],other=next(r['id'] for r in rows if r['cents']==7000)))
                before=dashboard(db); by_id={r['id']:r for r in before['tx']}
                self.assertEqual(by_id[ids('ETF Sparplan')[0]]['flow_kind'],'saving')
                self.assertEqual(by_id[ids('Tagesgeld')[0]]['flow_kind'],'saving')
                self.assertEqual(by_id[ids('Depotgebühr')[0]]['flow_kind'],'household')
                self.assertEqual(by_id[ids('Intern')[0]]['flow_kind'],'neutral')
                self.assertEqual(by_id[ids('Lidl Online')[0]]['merchant'],'Lidl')
                self.assertIn('tatsächlicher Händler offen',by_id[ids('Online Zahlung')[0]]['merchant_source'])
                monthly_series=next(s for s in before['series'] if s['cadence']=='Monatlich')
                annual_series=next(s for s in before['series'] if s['cadence']=='Jährlich')
                self.assertEqual((monthly_series['change'],annual_series['monthly']),(500,1000))
                self.assertNotEqual(monthly_series['status'],'Bestätigt')
                raw=db.execute('SELECT * FROM review_actions ORDER BY id').fetchall()
                change(db,dict(op='analysis-cost',ids=ids('Internet'),value='Regelmäßig variabel'))
                change(db,dict(op='analysis-contract',series=monthly_series['id'],value='Bestätigt'))
            with closing(existing_ledger(path)) as db:
                after=dashboard(db)
                self.assertEqual(db.execute('SELECT * FROM review_actions ORDER BY id').fetchall()[:-1],raw)
                self.assertEqual((after['income'],after['expenses'],after['done']),(before['income'],before['expenses'],before['done']))
                self.assertTrue(all(t['cost']=='Regelmäßig variabel' for t in after['tx'] if t['memo']=='Internet'))
                sid=monthly_series['id']
                self.assertEqual(next(s['status'] for s in after['series'] if s['id']==sid),'Bestätigt')
                change(db,dict(op='analysis-series-kind',series=sid,value='Abonnement'))
                change(db,dict(op='analysis-contract',series=sid,value='Abgelehnt'))
                from review_engine import scan
                scan(db)
                s=next(s for s in dashboard(db)['series'] if s['id']==sid)
                self.assertEqual((s['status'],s['kind']),('Abgelehnt','Abonnement'))
                change(db,dict(op='analysis-contract',series=sid,value='Bestätigt'))
                self.assertEqual(next(s['kind'] for s in dashboard(db)['series'] if s['id']==sid),'Abonnement')
