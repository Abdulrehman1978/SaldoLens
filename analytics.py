"""Read-model enrichment and separately stored human analysis annotations."""
from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
import hashlib
import json
import re
import uuid
from statistics import median

from finance import norm
from ledger_transaction import ledger_transaction
from review_engine import INTERMEDIARY, purpose

COSTS = ['Fixkosten','Regelmäßig variabel','Unregelmäßig','Unklar']
BRANDS = {'Aldi':r'aldi(?: nord| süd| sued)?','Lidl':r'lidl','REWE':r'rewe','Edeka':r'edeka','Rossmann':r'rossmann',
          'dm':r'dm drogerie|dm-drogerie|dm markt','Kaufland':r'kaufland','Deutsche Bahn':r'deutsche bahn|db vertrieb',
          'OpenAI':r'openai|chatgpt','RTL+':r'rtl\+|rtlplus|rtl plus|tvnow|rtl interactive','Vodafone':r'vodafone',
          'Netflix':r'netflix','Spotify':r'spotify','IKEA':r'ikea','Zalando':r'zalando'}
FEE = re.compile(r'geb.hr|entgelt|provision|kostenabrechnung')
SAVE = re.compile(r'sparplan|tagesgeld|festgeld|depotzuf.hrung|\betf\b|wertpapierkauf|\bdepot\b')
CADENCE = [(7,'Wöchentlich',52,2,4),(30.44,'Monatlich',12,6,3),(91.31,'Quartalsweise',4,13,3),
           (182.63,'Halbjährlich',2,24,3),(365.25,'Jährlich',1,36,2)]


def merchant(t):
    return _merchant(t['party'],t['memo'])


@lru_cache(maxsize=16384)
def _merchant(raw_party,memo):
    party=norm(raw_party); proxy=INTERMEDIARY.search(party)
    text=norm(memo) if proxy else party
    hits=[name for name,p in BRANDS.items() if re.search(r'\b(?:'+p+r')\b',text)]
    if len(hits)==1: return hits[0], 'Händlervorschlag aus Buchungstext' if proxy else 'Normalisierte Gegenpartei'
    if proxy:
        if re.search(r'\b(?:amazon\w*|amzn\w*)\b',party): return 'Amazon / Amazon Payments','Zahlungsplattform · tatsächlicher Händler offen'
        return raw_party.strip(),'Zahlungsplattform · tatsächlicher Händler offen'
    return (raw_party.strip() if party else 'Gegenpartei nicht angegeben'), ('Gegenpartei (nicht verifiziert)' if party else 'Offen')


def service(t, modern=False):
    return _service(t['merchant'],t['party'],t['memo'],t['category'],modern)


@lru_cache(maxsize=16384)
def _service(name,party,memo,category,modern):
    text=norm(party+' '+memo);cat=category or ''
    if modern and re.search(r'\bgas\b',text): return 'Vertrag','Gas'
    if name in ('Netflix','OpenAI','RTL+','Spotify'): return 'Abo',name
    if re.search(r'\b(strom|wasser|abwasser|gasabschlag|fernwärme)\b',text):
        return 'Vertrag',next(m.group() for m in re.finditer(r'\b(strom|wasser|abwasser|gasabschlag|fernwärme)\b',text))
    if 'musikschule' in text: return 'Vertrag','Musikschule'
    if name=='Vodafone':
        if re.search(r'prepaid|call.?ya|auflad',text): return 'Wiederkehrende Zahlung','Prepaid'
        if re.search(r'internet|kabel|dsl|festnetz',text): return 'Vertrag','Internet / Festnetz'
    if re.search(r'\binternetvertrag\b|\binternet\b',text): return 'Vertrag','Internet / Festnetz'
    if cat.startswith(('Wohnen / Miete','Versicherungen','Kommunikation')): return 'Vertrag',''
    if cat=='Freizeit / Abos': return 'Abo',''
    return 'Wiederkehrende Zahlung',''


SERIES_KINDS=['Vertrag','Abonnement','Sonstige wiederkehrende Zahlung','Gelegentliche Zahlung']


def series_for(rows, references=None, legacy=False, prior=False):
    references=references or {}
    modern=not (legacy or prior)
    if modern:
        # Keep the mandate separate from the per-payment reference.
        references={i:r.split(' / ')[1] if len(r.split(' / '))>=3 else r for i,r in references.items()}
    ref_counts=Counter((t['account'],t['merchant'],references.get(t['id'])) for t in rows if references.get(t['id']))
    groups=defaultdict(list)
    slots=defaultdict(lambda:defaultdict(set))
    for t in rows:
        ref=references.get(t['id']); kind,product=service(t,modern)
        if ref and product and t['cents']<0 and t['status']=='active' and t['flow_kind']=='household':
            slots[t['account'],norm(t['merchant']),product,kind][ref].add(t['day'][:7])
    parallel=set()
    for key,refs in slots.items():
        for a,x in refs.items():
            for b,y in refs.items():
                if a!=b and len(x&y)>=2: parallel.add((*key,a))
    for t in rows:
        if t['status']=='active' and t['cents']<0 and t['flow_kind']=='household' and t['merchant_source']!='Offen' and not t['merchant_source'].startswith('Zahlungsplattform'):
            ref=references.get(t['id'])
            fingerprint=purpose(t['memo']) or (ref if ref and ref_counts[t['account'],t['merchant'],ref]>1 else '')
            kind,product=service(t,modern)
            distinct_ref=ref if ref and ref_counts[t['account'],t['merchant'],ref]>=3 and product not in ('Netflix','OpenAI','RTL+','Spotify') else ''
            identity=(t['account'],norm(t['merchant']),product,kind)
            if not prior and not legacy:
                distinct_ref=ref if product and (*identity,ref) in parallel else ''
            k=(t['account'],norm(t['merchant']),fingerprint,t['category'] or '') if legacy else (t['account'],norm(t['merchant']),product or fingerprint,kind,distinct_ref)
            groups[k].append(t)
    for key, members in groups.items():
        members.sort(key=lambda t:(t['day'],t['id']))
        days=[date.fromisoformat(t['day']) for t in members]
        gaps=[(b-a).days for a,b in zip(days,days[1:])]
        if not gaps or not min(gaps): continue
        kind=service(members[-1])[0] if legacy else key[3]
        n=len(members); values=[-t['cents'] for t in members]; typical=median(values)
        for gap,label,annual,tolerance,minimum in CADENCE:
            def fits(g):
                multiple=round(g/gap)
                return 1<=multiple<=4 and abs(g-multiple*gap)<=tolerance+max(0,multiple-1)*2
            direct=sum(abs(g-gap)<=tolerance for g in gaps)
            if legacy:
                if n<minimum or direct/len(gaps)<.75 or sum(abs(v-typical)<=max(200,typical*.2) for v in values)/n<.75: continue
            elif n<minimum or not direct or sum(fits(g) for g in gaps)/len(gaps)<.66 or direct/len(gaps)<.25: continue
            if not legacy and kind=='Wiederkehrende Zahlung' and sum(abs(v-typical)<=max(200,typical*.3) for v in values)/n<.66: continue
            sid=hashlib.sha256(json.dumps(key,ensure_ascii=False).encode()).hexdigest()[:24]
            last,prev=values[-1],values[-2]
            yield dict(id=sid,ids=[t['id'] for t in members],merchant=members[-1]['merchant'],category=members[-1]['category'] or '',kind=kind,product=key[2] if service(members[-1],modern)[1] else '',
                       cadence=label,annual=annual,last=last,monthly=round(last*annual/12),yearly=last*annual,
                       date=members[-1]['day'],change=last-prev if abs(last-prev)>=max(100,prev*.05) else 0,
                       suggested_contract=kind=='Vertrag')
            break


def is_savings_expense(t, category):
    return t['cents']<0 and category=='Finanzen / Sparen & Anlage' and not FEE.search(norm(t['memo']+' '+t['kind']))


def provider_family(text):
    name=norm(text)
    if re.search(r'\b(baloise|basler)\b',name): return 'Baloise (früher Basler)'
    if 'helvetia' in name: return 'Helvetia'
    if 'vodafone' in name: return 'Vodafone'
    return name


def reprice(s, members):
    members=sorted(members,key=lambda r:(r['day'],r['id'])); last=members[-1]; amount=-last['cents']; annual=s['annual']
    change=members[-2]['cents']-last['cents'] if len(members)>1 else 0
    return dict(s,ids=[r['id'] for r in members],date=last['day'],last=amount,yearly=annual*amount,monthly=round(annual*amount/12),change=change)


def stitch(series, by_id, refs, saved, kinds):
    """Join consecutive monthly insurance fragments only with corroborating evidence."""
    result=list(series)
    def members(s):return [by_id[i] for i in s['ids']]
    def mandate(s):
        return {tuple(refs[i].split(' / ')[:2]) for i in s['ids'] if i in refs and len(refs[i].split(' / '))>=2}
    def compatible(a,b):
        x,y=members(a),members(b); family=provider_family(a['merchant'])
        if family not in ('Helvetia','Baloise (früher Basler)') or family!=provider_family(b['merchant']) or a['cadence']!='Monatlich' or b['cadence']!='Monatlich' or x[0]['account']!=y[0]['account']: return False
        gap=(date.fromisoformat(y[0]['day'])-date.fromisoformat(x[-1]['day'])).days
        if not 24<=gap<=38: return False
        p,q=mandate(a),mandate(b)
        if p and q:return bool(p&q)
        # Older exports sometimes omit the mandate. Require the same nonempty purpose and amount.
        memo=purpose(x[-1]['memo'])
        return bool(memo and memo==purpose(y[0]['memo']) and x[-1]['cents']==y[0]['cents'])
    while True:
        edges=[(a,b) for a in result for b in result if a is not b and compatible(a,b)]
        matches=next(((a,b) for a,b in edges if sum(x is a for x,y in edges)==1 and sum(y is b for x,y in edges)==1 and
          len({saved[i] for p in (a,b) for i in p.get('aliases',[p['id']]) if i in saved})<2 and
          len({kinds[i] for p in (a,b) for i in p.get('aliases',[p['id']]) if i in kinds})<2),None)
        if not matches:return result
        a,b=matches; aliases=sorted(set(a.get('aliases',[a['id']])+b.get('aliases',[b['id']]))); primary=next((i for i in aliases if i in saved or i in kinds),b['id'])
        result=[s for s in result if s is not a and s is not b]+[reprice(dict(b,id=primary,aliases=aliases,merchant=provider_family(b['merchant'])),members(a)+members(b))]


def enrich(db, view):
    rows=view['tx']; by_id={t['id']:t for t in rows}; refunds={p['b']:p['a'] for p in view['links'] if p['kind']=='refund'}
    overrides={r[0]:r[1] for r in db.execute('SELECT booking_id,value FROM analysis_cost')}
    for row in db.execute('SELECT data FROM review_actions WHERE undone=0 ORDER BY id'):
        event=json.loads(row[0]);
        if event['op']=='batch-cost':
            for i in event['ids']:
                if event['value']: overrides[i]=event['value']
                else: overrides.pop(i,None)
    contracts=dict(db.execute('SELECT series_id,status FROM analysis_contract'))
    kinds=dict(db.execute('SELECT series_id,kind FROM analysis_series_kind'))
    for t in rows:
        t['merchant'],t['merchant_source']=merchant(t)
        t['flow_kind']='neutral' if t['no_category'] else 'household'
        t['saving_hint']=bool(SAVE.search(norm(t['memo']+' '+t['party']+' '+(t['decision'] or {}).get('own_account',''))) and not FEE.search(norm(t['memo']+' '+t['kind'])))
        if t['external_transfer']: t['flow_kind']='saving' if t['saving_hint'] else 'own'
        elif not t['no_category'] and t['reviewed'] and is_savings_expense(t,t['category']):
            t['flow_kind']='saving'
    spellings=defaultdict(Counter)
    for t in rows:
        if t['merchant_source']=='Gegenpartei (nicht verifiziert)': spellings[norm(t['merchant'])][t['merchant']]+=1
    for t in rows:
        if t['merchant_source']=='Gegenpartei (nicht verifiziert)':
            t['merchant']=min(spellings[norm(t['merchant'])],key=lambda n:(-spellings[norm(n)][n],n))
    for child, parent in refunds.items(): by_id[child]['flow_kind']=by_id[parent]['flow_kind']
    for t in rows:
        cents=t['cents']; kind=t['flow_kind']; refund=t['id'] in refunds
        t['analysis_amounts']=([0,0,0,0] if t['status']!='active' else
            [0,0,-cents,cents] if kind=='saving' else [0,0,0,cents] if kind in ('neutral','own') else
            [cents if cents>0 and not refund else 0,-cents if cents<0 or refund else 0,0,cents])
    references={i:r for i,r in db.execute("SELECT id, refs FROM bookings WHERE length(refs)>=6 AND lower(refs)!='notprovided'")}
    series=list(series_for(rows,references))
    if contracts or kinds:
        saved=contracts.keys()|kinds.keys()
        legacy_rows=[]
        for t in rows:
            party=norm(t['party']); proxy=INTERMEDIARY.search(party)
            text=norm(t['memo']) if proxy else party
            hits=[n for n,rx in BRANDS.items() if n not in ('OpenAI','RTL+','Vodafone') and re.search(r'\b(?:'+rx+r')\b',text)]
            if len(hits)==1: name=hits[0]
            elif proxy or not party: continue
            else: name=min(spellings[party],key=lambda n:(-spellings[party][n],n)) if spellings[party] else t['party'].strip()
            legacy_rows.append(dict(t,merchant=name,merchant_source='Historische Gegenpartei'))
        historical={s['id']:s for s in [*series_for(legacy_rows,references,legacy=True),*series_for(rows,references,prior=True)] if s['id'] in saved}
        assigned=set(); active_ids={i for s in series for i in s['ids']}
        for s in series:
            ids=set(s['ids']); aliases={s['id']}
            for sid,old in historical.items():
                old_ids=set(old['ids']); shared=len(old_ids&ids)
                if shared/len(old_ids)>=.7 and sum(bool(old_ids&set(other['ids'])) for other in series)==1:
                    aliases.add(sid)
                elif shared:
                    s['conflict']=True
            s['aliases']=sorted(aliases); assigned.update(aliases)
        for sid,old in historical.items():
            if sid not in assigned and not active_ids.intersection(old['ids']):
                series.append(old);active_ids.update(old['ids'])
        view['unmatched_series_settings']=len(saved-{sid for s in series for sid in s.get('aliases',[s['id']])})
    manual=list(db.execute('SELECT id,name,kind,cadence FROM manual_series')) if db.execute("SELECT 1 FROM sqlite_master WHERE name='manual_series'").fetchone() else []
    manual_ids=defaultdict(list)
    if manual:
        for i,sid in db.execute('SELECT booking_id,series_id FROM manual_series_booking'): manual_ids[sid].append(i)
    occupied={i for ids in manual_ids.values() for i in ids}
    series=stitch(series,by_id,references,contracts,kinds)
    if occupied:
        remaining=[]
        for s in series:
            members=[by_id[i] for i in s['ids'] if i not in occupied]
            if len(members)>=2 or members and any(k in contracts or k in kinds for k in s.get('aliases',[s['id']])):
                remaining.append(s if len(members)==len(s['ids']) else reprice(s,members))
        series=remaining
    for sid,name,kind,cadence in manual:
        annual=next((n for _,label,n,_,_ in CADENCE if label==cadence),0)
        members=[by_id[i] for i in manual_ids[sid] if i in by_id]
        if members:
            series.append(reprice(dict(id=sid,merchant=name,category='',kind=kind,product='',cadence=cadence,annual=annual,manual=True),members))
    series_members={i:s for s in series for i in s['ids']}
    evidence=defaultdict(set)
    def key(t): return norm(t['merchant']), t['category'], purpose(t['memo'])
    for i,c in overrides.items():
        if i in by_id and by_id[i]['merchant_source']!='Offen' and not by_id[i]['merchant_source'].startswith('Zahlungsplattform'): evidence[key(by_id[i])].add(c)
    for t in rows:
        i=t['id']; cat=t['category'] or ''; series_item=series_members.get(i)
        suggestion='Unklar'; reason='Keine eindeutige Zuordnung'
        if t['flow_kind']=='household' and t['status']=='active' and t['cents']<0:
            hints=evidence[key(t)]
            if not t['reviewed']:
                suggestion='Unklar'; reason='Buchung noch nicht geprüft'
            elif not cat: suggestion='Unklar'; reason='Keine bestätigte Kategorie'
            elif len(hints)==1: suggestion=next(iter(hints)); reason='Vergleichbare menschliche Festlegung'
            elif re.search(r'nachzahlung|schlussrechnung|reparatur|sonderumlage',norm(t['memo'])) and cat.startswith(('Wohnen','Versicherungen','Mobilität')):
                suggestion='Unregelmäßig'; reason='Einmaliger Ausgleich oder Reparatur im Buchungstext'
            elif (series_item and series_item['kind'] in ('Vertrag','Abo')) or cat in ('Wohnen / Miete','Freizeit / Abos') or cat.startswith(('Versicherungen /','Familie & Bildung / Kinderbetreuung')):
                suggestion='Fixkosten'; reason='Kategorie oder plausibles Zahlungsintervall'
            elif cat.startswith(('Alltag / Lebensmittel','Alltag / Drogerie','Mobilität / Tanken','Mobilität / Verkehr','Freizeit / Gastronomie','Gesundheit / Apotheke' )):
                suggestion='Regelmäßig variabel'; reason='Typischer laufender Bedarf'
            elif cat.startswith(('Freizeit / Reisen','Wohnen / Instandhaltung','Alltag / Shopping','Alltag / Kleidung','Alltag / Haushalt','Mobilität / Fahrzeug','Finanzen / Abgaben','Sonstiges / Geschenke')):
                suggestion='Unregelmäßig'; reason='Typischer Einzelbedarf'
            t.update(cost=overrides.get(i,suggestion),cost_suggestion=suggestion,cost_source='Festgelegt' if i in overrides else reason,cost_editable=True)
        else: t.update(cost='',cost_editable=False)
    for child,parent in refunds.items():
        by_id[child].update(cost=by_id[parent]['cost'],cost_source='Kostenart der ursprünglichen Ausgabe')
    for s in series:
        aliases=s.get('aliases',[s['id']]); statuses={contracts[i] for i in aliases if i in contracts}; types={kinds[i] for i in aliases if i in kinds}
        s['kind']={'Abo':'Abonnement','Wiederkehrende Zahlung':'Sonstige wiederkehrende Zahlung'}.get(s['kind'],s['kind'])
        s['conflict']=bool(s.get('conflict') or len(statuses)>1 or len(types)>1)
        s['status']=next(iter(statuses)) if len(statuses)==1 else 'Bestätigt' if s.get('manual') else 'Vorschlag'
        if len(types)==1 and not s['conflict']: s['kind']=next(iter(types))
        if s['product'].lower() in ('strom','wasser','abwasser'): s['product']=s['product'].capitalize()
        s['reason']='Manuell verwaltet. ' if s.get('manual') else ''
        s['reason']+=f"{len(s['ids'])} ähnliche Zahlungen · Rhythmus {s['cadence'].lower()}. Beträge können sich ändern."
        if s['conflict']:
            s['reason']+=' Ältere Festlegungen lassen sich nicht eindeutig übertragen.'
            if statuses: s['reason']+=' Gespeicherte Status: '+', '.join(sorted(statuses))+'.'
    view['series_kinds']=SERIES_KINDS
    view.update(series=series,costs=COSTS)
    return view


def change_analysis(db, data, view):
    if data['op']=='manual-series':
        ids=sorted(set(map(int,data['ids']))); name=str(data['name']).strip(); kind=data['kind']; cadence=data['cadence']
        used={i for s in view['series'] for i in s['ids']}; used.update(r[0] for r in db.execute('SELECT booking_id FROM manual_series_booking'))
        eligible={t['id'] for t in view['tx'] if t['status']=='active' and t['cents']<0 and t['flow_kind']=='household' and t['analysis_amounts'][1]>0}
        if not ids or not set(ids)<=eligible-used or not 0<len(name)<=120 or kind not in SERIES_KINDS or cadence not in ['Unbekannt',*(label for _,label,_,_,_ in CADENCE)]:
            raise ValueError('Nur Ausgaben ohne bestehende Serienzuordnung auswählen; Name, Art und Rhythmus prüfen.')
        sid='manual-'+uuid.uuid4().hex
        with ledger_transaction(db):
            db.execute('INSERT INTO manual_series VALUES (?,?,?,?)',(sid,name,kind,cadence))
            db.executemany('INSERT INTO manual_series_booking VALUES (?,?)',[(i,sid) for i in ids])
            db.execute('INSERT INTO analysis_contract VALUES (?,?)',(sid,'Bestätigt'))
    elif data['op']=='analysis-cost':
        ids=set(map(int,data['ids'])); value=data['value']; eligible={r['id'] for r in view['tx'] if r['cost_editable']}
        if not ids or not ids<=eligible or value not in COSTS+['']: raise ValueError('Kostenart nur für geeignete Haushaltsausgaben ändern.')
        with ledger_transaction(db):
            db.execute('INSERT INTO review_actions(data) VALUES (?)',(json.dumps(dict(op='batch-cost',ids=sorted(ids),value=value)),))
    else:
        sid=data['series']; value=data['value']; series=next((s for s in view['series'] if s['id']==sid),None)
        kind=data['op']=='analysis-series-kind'
        if not series or value not in (['',*SERIES_KINDS] if kind else ['','Bestätigt','Beendet','Abgelehnt']): raise ValueError('Zahlungsserie oder Festlegung ungültig.')
        if series['conflict']: raise ValueError('Widersprüchliche ältere Festlegungen bleiben erhalten; bitte nicht pauschal überschreiben.')
        table,column=('analysis_series_kind','kind') if kind else ('analysis_contract','status')
        with ledger_transaction(db):
            keys=series.get('aliases',[sid]); db.executemany(f'DELETE FROM {table} WHERE series_id=?',[(k,) for k in keys])
            if value: db.execute(f'INSERT INTO {table}(series_id,{column}) VALUES (?,?)',(sid,value))
