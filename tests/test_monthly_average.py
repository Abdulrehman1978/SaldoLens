import unittest
from datetime import date
from monthly_average import monthly_basis, monthly_windows
from audit_finances import audit_monthly


class MonthlyAverageTest(unittest.TestCase):
    def test_calendar_windows_with_annual_expense_zero_months_and_accounts(self):
        periods=[dict(account=a,start=s,end=e) for a,s,e in [('A','2023-01-01','2024-06-15'),('A','2024-06-16','2024-12-31'),('B','2024-10-01','2024-12-31')]]
        rows=[dict(id=i,account='A',day=d,analysis_amounts=v,status=status,reviewed=True,cost=k,category=k)
              for i,(d,v,status,k) in enumerate([
                  ('2024-12-30',[120000,0,0,120000],'active',''),('2024-12-04',[0,120000,0,-120000],'active','Fixkosten'),
                  ('2024-11-15',[0,-12000,0,12000],'active','Fixkosten'),('2024-11-15',[0,0,50000,-50000],'active',''),
                  ('2024-10-15',[0,0,0,-90000],'active',''),('2024-12-04',[0,0,0,0],'excluded','')],1)]
        view=dict(accounts=['A','B'],periods=periods,tx=rows,costs=['Fixkosten']);view['monthly']=monthly_windows(view,date(2025,1,20))
        for n,w in view['monthly']['scopes']['A']['windows'].items():
            self.assertEqual((w['requested'],w['months'],w['complete'],w['provisional']),(n,n,n,False))
            self.assertEqual((w['income'],w['expense'],w['surplus']),(120000,108000,12000))
            self.assertEqual(w['expense']/w['months'],108000/n)
        both=view['monthly']['scopes']['']['windows'][12]
        self.assertEqual((both['requested'],both['complete'],both['months'],both['provisional']),(12,3,3,True))
        findings=[]; refs=[dict(r,values=r['analysis_amounts'],unreviewed=False) for r in rows]+[dict(id=7,account='B',day='2022-01-01',values=[0,0,0,0],category='',cost='',unreviewed=False)]
        view['tx'].append(dict(refs[-1],analysis_amounts=[0,0,0,0]))
        args=(view,refs,[(p['account'],p['start'],p['end']) for p in periods],{r['id'] for r in rows if r.get('status')=='active'},lambda *a,**kw:findings.append(a))
        self.assertEqual(len(audit_monthly(*args)),12);self.assertFalse(findings)
        both['expense']+=1;audit_monthly(*args);self.assertTrue(findings)

    def test_partial_observation_and_unknown_empty_month_are_different(self):
        partial=[dict(day='2025-03-02',status='active',reviewed=False)]
        result=monthly_basis(partial,{'2025-01'},'2025-01-01','2025-03-20')
        self.assertEqual(result,dict(requested=3,months=2,complete=1,provisional=True,unreviewed=1))
        self.assertEqual(monthly_basis([],set(),'2025-01-01','2025-01-31')['months'],0)
