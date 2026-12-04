"""Project the authoritative review ledger into the established dashboard views."""
import hashlib
import json

from finance import norm
from ledger_transaction import ledger_transaction
from booking_trash import account_labels, coverage_rows
from monthly_average import monthly_windows
from analytics import change_analysis, enrich, is_savings_expense
from review_engine import apply, category_fits, dataset, state


def dashboard(db, include_monthly=True):
    view=dataset(db)
    tax_edits={}
    for row in db.execute('SELECT data FROM review_actions WHERE undone=0 ORDER BY id'):
        event=json.loads(row[0]); op=event['op']
        if op=='tax-edit': tax_edits[event['ids'][0]]=event
        elif op=='batch-tax':
            for i in event['ids']: tax_edits[i]=dict(event,tax_cents=event['amounts'][str(i)])
        elif op in ('classify','learn-classify'):
            for i in event['ids']: tax_edits.pop(i,None)
    accounts=account_labels(db)
    periods=[dict(account=accounts[a],start=s,end=e) for a,s,e in coverage_rows(db) if a in accounts]
    links=view['links']; no_category={i for p in links if p['kind'] in ('transfer','reversal') for i in (p['a'],p['b'])}
    no_category.update(r['id'] for r in view['rows'] if (r['decision'] or {}).get('op')=='external-transfer')
    refund={p['b']:p['a'] for p in links if p['kind']=='refund'}
    by_id={r['id']:r for r in view['rows']}
    out=[]
    for r in view['rows']:
        i=r['id']; d=r['decision'] or {}; proposal=r['proposal'] or {}
        excluded=d.get('op')=='duplicate' and not d['keep']
        pending=r['import_status']=='pending_duplicate' and not d
        checked=bool(excluded or d and d.get('op')!='duplicate')
        origin=(by_id[refund[i]]['decision'] or {}) if i in refund else d
        category=origin.get('category') if i not in no_category else None
        tax=tax_edits.get(i,d)
        tax_name=tax.get('tax') or (proposal.get('tax') if not checked and i not in tax_edits else None)
        t=dict(r,category=category,proposal_category=proposal.get('category'),manual=checked,reviewed=checked,
               no_category=i in no_category, external_transfer=d.get('op')=='external-transfer',status='excluded' if excluded else 'pending' if pending else 'active',refs='',
               tax_group=tax_name,tax_status=('confirmed' if tax.get('tax') else 'suggested') if tax_name else None,
               tax_cents=tax.get('tax_cents',abs(r['cents'])) if tax_name else None,tax_note=tax.get('tax_note',''))
        if i in no_category: t.update(tax_group=None,tax_status=None,tax_cents=None)
        out.append(t)
    view=enrich(db,dict(tx=out,links=links,accounts=list(accounts.values()),periods=periods,categories=view['categories'],tax=view['taxes'],
                rules=[dict(r) for r in db.execute('SELECT id,query,category FROM user_category_rules ORDER BY id DESC')],
                income=view['income'],expenses=view['expenses'],done=view['done'],total=view['total'],canUndo=view['canUndo']))
    related={}
    for p in links:
        for i in (p['a'],p['b']): related.setdefault(i,[]).append((p['a'],p['b'],p['kind']))
    fields=('id','day','account','party','memo','kind','refs','cents','status','reviewed','deferred','category','cost','merchant',
            'external_transfer','no_category','analysis_amounts','flow_kind','tax_group','tax_status','tax_cents','tax_note')
    for r in out:
        key=[r.get(k) for k in fields]
        r['batch_version']=hashlib.sha256(json.dumps([key,sorted(related.get(r['id'],[]))]).encode()).hexdigest()
    if include_monthly:view['monthly']=monthly_windows(view)
    return view


def batch_preview(view,d):
    ids=sorted(set(map(int,d['ids']))); field=d['field']; value=d.get('value','')
    choices={'category':view['categories'],'tax':view['tax'],'type':['external-transfer','normal'],'cost':view['costs']}
    own=str(d.get('own_account','')).strip() if field=='type' and value=='external-transfer' else ''
    if not ids or field not in choices or (value and value not in choices[field]) or field=='type' and (not value or value=='external-transfer' and not 0<len(own)<=160):
        raise ValueError('Auswahl oder Ziel ungültig.')
    by_id={r['id']:r for r in view['tx']}
    versions=d.get('versions')
    if versions is not None and (not isinstance(versions,dict) or any(i not in by_id or versions.get(str(i))!=by_id[i]['batch_version'] for i in ids)):
        raise ValueError('Auswahl hat sich geändert. Bitte erneut auswählen.')
    related={i for p in view['links'] for i in (p['a'],p['b'])}
    eligible=[]; skipped=[]; before={}; amounts={}; opened=0; evidence=[]; delta=[0,0]
    for i in ids:
        r=by_id.get(i)
        invalid_type = r and field=='type' and (not r['cents'] or r['external_transfer']!=(value=='normal'))
        if not r or r['status']!='active' or (r['no_category'] and field!='type') or i in related or field=='tax' and r['cents']>=0 or invalid_type or field=='cost' and not r['cost_editable']:
            skipped.append(i); continue
        if field=='category' and not category_fits(value,r['cents']):
            raise ValueError('Die Kategorie passt nicht zu allen bearbeitbaren Buchungen. Bitte Einnahmen und Ausgaben getrennt auswählen.')
        eligible.append(i); opened+=not r['reviewed']
        label=r['category'] or ('Geprüft – ohne Kategorie' if r['reviewed'] else 'Ungeprüft')
        if field=='type':
            label=('Umbuchung · eigenes externes Konto' if r['external_transfer'] else 'Einnahme' if r['cents']>0 else 'Ausgabe')
            if value=='normal':
                prior=(r['decision'] or {}).get('previous') or {}
                if not is_savings_expense(r,prior.get('category')): delta[0 if r['cents']>0 else 1]+=abs(r['cents'])
            else:
                for j in (0,1): delta[j]-=r['analysis_amounts'][j]
        if field=='category' and r['cents']<0:
            delta[1]+=(0 if is_savings_expense(r,value) else -r['cents'])-r['analysis_amounts'][1]
        if field=='cost': label=r['cost']
        if field=='tax':
            label=(f"{r['tax_group']} ({'bestätigt' if r['tax_status']=='confirmed' else 'Vorschlag'}, {r['tax_cents']/100:.2f} €)" if r['tax_group'] else 'Ohne Steuerkennzeichen')
            amounts[i]=abs(r['cents']) if value else None
        before[label]=before.get(label,0)+1
        evidence.append((i,label,r['reviewed'],r['deferred'],r['tax_note'] if field=='tax' else '',r['cents'],r['category'],(r['decision'] or {}).get('own_account')))
    if field=='cost':
        event=dict(op='batch-cost',ids=eligible,value=value)
    elif field=='type':
        event=dict(op='batch-external-transfer' if value=='external-transfer' else 'batch-normal-type',ids=eligible,**({'own_account':own} if own else {'clear_category':[i for i in eligible if not category_fits(((by_id[i]['decision'] or {}).get('previous') or {}).get('category'),by_id[i]['cents'])]}))
    else:
        event=dict(op='batch-category' if field=='category' else 'batch-tax',ids=eligible,**({'category':value} if field=='category' else {'tax':value,'amounts':amounts}))
    token=hashlib.sha256(json.dumps([ids,field,value,eligible,skipped,evidence,event,delta,[by_id[i]['batch_version'] if i in by_id else None for i in ids]],sort_keys=True).encode()).hexdigest()
    return dict(eligible=eligible,skipped=skipped,before=before,open=opened,event=event,token=token,delta=delta)


def change(db,d,locked_view=None):
    op=d['op']
    if op in ('analysis-cost','analysis-contract','analysis-series-kind','manual-series'): return change_analysis(db,d,dashboard(db))
    if op in ('category-add','undo','external-transfer','manual-transfer','release-transfer'): return apply(db,d)
    if op=='batch-preview': return batch_preview(dashboard(db),d)
    if op=='batch-apply':
        with ledger_transaction(db,immediate=True):
            preview=batch_preview(locked_view if locked_view is not None else dashboard(db),d)
            if d.get('token')!=preview['token']: raise ValueError('Vorschau hat sich geändert. Bitte erneut prüfen.')
            if not preview['eligible'] or preview['open'] and d['field']=='category' and d.get('confirm_open') is not True:
                raise ValueError('Bitte offene Buchungen ausdrücklich als geprüft bestätigen.')
            if d['field']=='type' and (d.get('confirm_type') is not True or d['value']=='external-transfer' and d.get('confirmed_own') is not True):
                raise ValueError('Bitte die Änderung der Transaktionsart und gegebenenfalls das eigene Konto ausdrücklich bestätigen.')
            if ('versions' in d or 'confirmed_ids' in d) and sorted(set(map(int,d.get('confirmed_ids',[]))))!=preview['eligible']:
                raise ValueError('Bestätigte Buchungen stimmen nicht mit der Auswahl überein.')
            event=preview['event']
            db.execute('INSERT INTO review_actions(data) VALUES (?)',(json.dumps(event,ensure_ascii=False),))
        return
    if op in ('rule','rule-delete'):
        with db:
            if op=='rule-delete':
                db.execute('DELETE FROM user_category_rules WHERE id=?',(int(d['id']),)); return
            query,cat=norm(d['query']),d['category']
            if len(query)<3 or cat not in dataset(db)['categories']: raise ValueError('Regel oder Kategorie ungültig.')
            first=0 if d.get('retro') else db.execute('SELECT coalesce(max(id),0)+1 FROM bookings').fetchone()[0]
            db.execute('INSERT INTO user_category_rules(query,category,first_booking) VALUES (?,?,?)',(query,cat,first))
        return
    if op not in ('categorize','tax'): raise ValueError('Beziehungen und Importfälle bitte im Finanzassistenten bearbeiten.')
    i=int(d['id'])
    with ledger_transaction(db,immediate=True):
        r=next((r for r in dashboard(db)['tx'] if r['id']==i),None)
        if not r or r['status']!='active' or r['no_category']: raise ValueError('Diese Buchung kann hier nicht kategorisiert werden.')
        if op=='categorize':
            if any(p['kind']=='refund' and p['b']==i for p in state(db)[1].values()):
                raise ValueError('Bitte die Kategorie der ursprünglichen Ausgabe ändern.')
            cat=d.get('category','')
            if cat and cat not in dataset(db)['categories']: raise ValueError('Kategorie ungültig.')
            if not category_fits(cat,r['cents']): raise ValueError('Die Kategorie passt nicht zur Transaktionsart.')
            if r['reviewed']:
                event=dict(op='amend-category',ids=[i],category=cat)
            else:
                event=dict(op='classify',ids=[i],category=cat,tax='',corrected=cat!=r['proposal_category'])
        else:
            group='' if d.get('status')=='none' else d['group']
            cents=int(d['cents']) if group else None
            if group and (group not in dataset(db)['taxes'] or not 0<cents<=abs(r['cents'])): raise ValueError('Steuerkennzeichen ungültig.')
            event=dict(op='tax-edit',ids=[i],tax=group,tax_cents=cents,tax_note=d.get('note','')[:1000] if group else '')
        db.execute('INSERT INTO review_actions(data) VALUES (?)',(json.dumps(event,ensure_ascii=False),))
