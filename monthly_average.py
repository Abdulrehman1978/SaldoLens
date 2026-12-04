"""Calendar-month coverage and observed household averages (integer cents)."""
from calendar import monthrange
from datetime import date, timedelta
from collections import defaultdict

WINDOWS = (3, 6, 12, 24)


def shift(month, count):
    y,m=map(int,month.split('-')); y,m=divmod(y*12+m-1+count,12)
    return f'{y:04}-{m+1:02}'


def last_day(month):
    y,m=map(int,month.split('-'))
    return f'{month}-{monthrange(y,m)[1]:02}'


def coverage_months(periods, accounts, today):
    merged=defaultdict(list)
    for p in sorted(periods,key=lambda p:p['start'] or ''):
        if not p['start'] or not p['end']: continue
        start,end=map(date.fromisoformat,(p['start'],p['end']))
        end=min(end,today)
        if start>end: continue
        ranges=merged[p['account']]
        if ranges and start<=ranges[-1][1]+timedelta(days=1): ranges[-1][1]=max(ranges[-1][1],end)
        else: ranges.append([start,end])
    output={}
    for account in accounts:
        out=[]
        for start,end in merged[account]:
            month=start.isoformat()[:7]
            if start.day!=1: month=shift(month,1)
            while last_day(month)<=end.isoformat():
                out.append(month);month=shift(month,1)
        output[account]=out
    return output


def monthly_basis(rows, full, start, end):
    observed={r['day'][:7] for r in rows if r['status']=='active'}
    month=start[:7]; included=[]; complete=0; requested=0
    while month<=end[:7]:
        requested+=1
        covered=month in full and start<=month+'-01' and end>=last_day(month)
        complete+=covered
        if covered or month in observed: included.append(month)
        month=shift(month,1)
    unreviewed=sum(not r['reviewed'] and r['status'] in ('active','pending') for r in rows)
    return dict(months=len(included),complete=complete,requested=requested,provisional=complete!=requested or bool(unreviewed),unreviewed=unreviewed)


def monthly_windows(view, today=None):
    today=today or date.today(); coverage=coverage_months(view['periods'],view['accounts'],today)
    scopes={}
    for account in ['',*view['accounts']]:
        group=[r for r in view['tx'] if not account or r['account']==account]
        selected=[coverage[a] for a in ([account] if account else view['accounts'])]
        full=set.intersection(*(set(v) for v in selected)) if selected else set()
        latest_calendar=shift(today.isoformat()[:7],-1)
        end_month=max((m for m in full if m<=latest_calendar),default=latest_calendar)
        values={}
        for n in WINDOWS:
            start=shift(end_month,1-n)+'-01';end=last_day(end_month)
            rows=[r for r in group if start<=r['day']<=end]
            totals=[sum(r['analysis_amounts'][i] for r in rows) for i in range(2)]
            costs={k:sum(r['analysis_amounts'][1] for r in rows if r['cost']==k) for k in view['costs']}
            values[n]=dict(start=start,end=end,**monthly_basis(rows,full,start,end),income=totals[0],expense=totals[1],
                           surplus=totals[0]-totals[1],costs=costs)
        scopes[account]=dict(covered=sorted(full),windows=values)
    return dict(as_of=today.isoformat(),scopes=scopes)
