"""Read-only reconciliation of source exports, effective decisions and dashboard values."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from calendar import monthrange
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from fresh_import import FRESH_DB, ROOT, inspect_csv
from review_dashboard import dashboard

AUDIT_VERSION='1.3.0'
FIELDS=('day','value_day','cents','party','memo','kind','peer','refs')


def replay(events, ids, report):
    decisions={}; links={}; deferred=set()
    plain={'quality-note','classify','learn-classify','duplicate','safe-classify','amend-category','batch-category','external-transfer','batch-external-transfer','batch-normal-type','relationship-review','release-transfer','link','link-many','reject','defer','resume','reject-category','tax-edit','batch-tax','batch-cost'}
    for row in events:
        try:
            e=json.loads(row['data']); op=e['op']; selected=e.get('ids',[])
            if 'quality' in e:
                q=e['quality']; cases=q['cases']; reviewed={int(k) for k in cases}
                if not reviewed or len(reviewed)!=len(cases) or not reviewed<=ids or not isinstance(q['run'],str) or not q['run'] or q.get('mode','second') not in ('manual','pre','second') or q['decision'] not in ('open','keep','later','adopt','edit','decline'):
                    raise ValueError()
                if any(not all(isinstance(c[k],str) and re.fullmatch(r'[a-f0-9]{64}',c[k]) for k in ('before','after','prediction')) for c in cases.values()):
                    raise ValueError()
                datetime.fromisoformat(q['at'])
            if op=='quality-note' and ('quality' not in e or selected or 'pairs' in e or 'pair' in e):raise ValueError()
            pairs=e.get('pairs',[])+([e['pair']] if 'pair' in e else [])
            if (op not in plain or len(set(selected))!=len(selected) or not set(selected)<=ids or
                any(p['a']==p['b'] or not {p['a'],p['b']}<=ids or p['kind'] not in ('transfer','refund','reversal','none') for p in pairs)):
                raise ValueError()
        except (ValueError,KeyError,TypeError):
            report('FEHLER','Ungültiges Prüfergebnis',event=row['id']);continue
        if row['undone']:continue
        if op=='defer':deferred.update(selected);continue
        if op=='resume':deferred.difference_update(selected);continue
        if op in ('quality-note','reject-category','tax-edit','batch-tax','batch-cost','reject'):continue
        if op=='release-transfer':
            links.pop((*selected,'transfer'),None)
        elif op in ('relationship-review','link','link-many'):
            for p in pairs:
                if p['kind']!='none': links[p['a'],p['b'],p['kind']]=p
        for i in selected:
            prior=decisions.get(i,{})
            if op in ('amend-category','batch-category'):
                decisions[i]=dict(prior if prior.get('op') not in (None,'duplicate') else {'op':'classify'},category=e['category']);continue
            if op in ('release-transfer','batch-normal-type'):
                old=prior.get('previous') or {}; decisions[i]=dict(old if old.get('op') not in (None,'duplicate') else {'op':'classify'});
                if i in e.get('clear_category',[]): decisions[i]['category']=''
            elif op in ('external-transfer','batch-external-transfer','relationship-review'):
                decisions[i]=dict(e,op='external-transfer' if op!='relationship-review' else op,previous=prior)
            elif op=='safe-classify': decisions[i]=dict(e,category=e['categories'][str(i)])
            else: decisions[i]=e
            deferred.discard(i)
    return decisions,links,deferred


def audit_monthly(projected, reference, coverage, active, note):
    """Independent day-by-day coverage, then reconcile exact (cents, month count) pairs."""
    actual=projected['monthly']; today=date.fromisoformat(actual['as_of']); accounts=projected['accounts']
    days=defaultdict(set)
    for account,start,end in coverage:
        if not start or not end:continue
        day=date.fromisoformat(start); stop=min(today,date.fromisoformat(end))
        while day<=stop:
            days[account].add(day);day+=timedelta(days=1)
    accounts_seen={r['account'] for r in reference}
    labels=dict(zip(sorted(accounts_seen),accounts))
    results=[]
    def shift_ref(day,n):
        for _ in range(n): day=(day.replace(day=1)-timedelta(days=1)).replace(day=1)
        return day
    for scope in ['',*accounts]:
        selected=[a for a in labels if not scope or labels[a]==scope]
        jointly=set.intersection(*(days[a] for a in selected)) if selected else set()
        counts=Counter((d.year,d.month) for d in jointly)
        full={date(y,m,1) for (y,m),count in counts.items() if count==monthrange(y,m)[1]}
        actual_scope=actual['scopes'][scope]
        if set(actual_scope['covered'])!={m.isoformat()[:7] for m in full}:note('FEHLER','Vollständige Kalendermonate weichen ab',account=scope)
        latest=shift_ref(today,1); anchor=max((m for m in full if m<=latest),default=latest)
        end=date(anchor.year,anchor.month,monthrange(anchor.year,anchor.month)[1]).isoformat()
        for n in (3,6,12,24):
            begin=shift_ref(anchor,n-1).isoformat()
            rows=[r for r in reference if r['account'] in selected and begin<=r['day']<=end]
            covered={m.isoformat()[:7] for m in full if begin<=m.isoformat()<=end}
            observed={r['day'][:7] for r in rows if r['id'] in active}
            numerators=[sum(r['values'][i] for r in rows) for i in (0,1)]
            unreviewed=sum(r['unreviewed'] for r in rows)
            cost={k:sum(r['values'][1] for r in rows if r['cost']==k) for k in projected['costs']}
            expected=dict(start=begin,end=end,months=len(covered|observed),complete=len(covered),requested=n,unreviewed=unreviewed,
                          provisional=len(covered)!=n or bool(unreviewed),income=numerators[0],expense=numerators[1],surplus=numerators[0]-numerators[1],costs=cost)
            # A common denominator lets subgroup numerators reconcile before display rounding.
            categories=defaultdict(lambda:[0,0,0]); projected_categories=defaultdict(lambda:[0,0,0]); effective={t['id']:t for t in projected['tx']}
            for r in rows:
                t=effective[r['id']]
                for j in range(3):
                    categories[r['category'] or ''][j]+=r['values'][j]
                    projected_categories[t['category'] or ''][j]+=t['analysis_amounts'][j]
            if categories!=projected_categories or sum(cost.values())!=expected['expense']:
                note('FEHLER','Monatsdurchschnitt nach Kategorie oder Kostenart nicht abstimmbar',account=scope,window=n,ids=[r['id'] for r in rows])
            got=actual_scope['windows'][n]
            if expected!=got:
                note('FEHLER','Monatsdurchschnitt weicht von Referenz ab',account=scope,window=n,expected=expected,actual=got,ids=[r['id'] for r in rows])
            results.append(dict(account=scope,**expected))
    return results


def audit_trash(db,ids,source_rows,note):
    hidden={};imports={}
    if db.execute('PRAGMA user_version').fetchone()[0]<6:return hidden,imports
    for a in db.execute('SELECT * FROM trash_actions ORDER BY id'):
        eid,action,source,created=a
        members={r[0] for r in db.execute('SELECT booking_id FROM trash_members WHERE action_id=?',(eid,))}
        try:datetime.fromisoformat(created)
        except (ValueError,TypeError):note('FEHLER','Ungültiger Papierkorbzeitpunkt',event=eid)
        if source is not None:
            own={r['booking_id'] for r in source_rows[source].values() if r['outcome'] in ('booking','suspect')}
            expected=own-hidden.keys() if action=='trash' else {i for i,origin in hidden.items() if origin==imports.get(source)}
            if (source in imports)!=(action=='restore') or members!=expected:note('FEHLER','Importaktion enthält fremde oder fehlende Buchungen',event=eid)
            if action=='trash':imports[source]=eid
            else:imports.pop(source,None)
        if not members<=ids or not members and source is None or any((i in hidden)!=(action=='restore') for i in members):
            note('FEHLER','Widersprüchliche Papierkorbhistorie',event=eid)
        for i in members:
            if action=='trash':hidden[i]=eid
            else:hidden.pop(i,None)
    if hidden!=dict(db.execute('SELECT booking_id,action_id FROM trashed_bookings')) or imports!=dict(db.execute('SELECT source_id,action_id FROM trashed_imports')):
        note('FEHLER','Papierkorbprojektion weicht von Historie ab')
    if ids-hidden.keys()!={r[0] for r in db.execute('SELECT id FROM active_bookings')}:
        note('FEHLER','Aktiver Bestand weicht von Papierkorbhistorie ab')
    return hidden,imports


def run_audit(path=FRESH_DB, source_dir=ROOT):
    findings=[]
    def note(level,message,**context):findings.append(dict(level=level,message=message,**context))
    result={'audit_version':AUDIT_VERSION,'started_at_utc':datetime.now(timezone.utc).isoformat(),
            'audit_code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            'scope':['SQLite integrity and foreign keys','CSV provenance and duplicate handling','decision replay and effective review state',
                     'per-booking cent reconciliation and grouped totals','monthly averages: 3/6/12/24 calendar windows, each account and combined, exact cents and denominator','tax projection and effective tax-view eligibility','series membership and conflict diagnostics','trash and import rollback replay'],
            'findings':findings}
    try:
        with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row;db.execute('BEGIN')
            schema_version=db.execute('PRAGMA user_version').fetchone()[0]
            if hasattr(db,'serialize'):
                snapshot_hash=hashlib.sha256(db.serialize()).hexdigest(); basis='SQLite-serialisierte Datenbank im selben Lesetransaktions-Snapshot'
            else:
                digest=hashlib.sha256()
                for line in db.iterdump():digest.update((line+'\n').encode())
                snapshot_hash=digest.hexdigest();basis='SQL-Dump derselben SQLite-Lesetransaktion'
            result['database']={'file':Path(path).name,'schema_version':schema_version,
                                'snapshot_sha256':snapshot_hash,'hash_basis':basis}
            integrity=[r[0] for r in db.execute('PRAGMA integrity_check')]
            if integrity!=['ok']:note('FEHLER','SQLite-Integrität',details=integrity)
            fk=[tuple(r) for r in db.execute('PRAGMA foreign_key_check')]
            if fk:note('FEHLER','Fremdschlüssel',rows=fk)
            sources={r['sha256']:r for r in db.execute('SELECT * FROM sources')}
            bookings={r['id']:dict(r) for r in db.execute('SELECT * FROM bookings')}; ids=set(bookings)
            source_rows=defaultdict(dict)
            for r in db.execute('SELECT * FROM source_rows'): source_rows[r['source_id']][r['line']]=r
            hidden,hidden_sources=audit_trash(db,ids,source_rows,note)
            found=set(); origins=Counter(); overlaps=0
            archived=[]
            if schema_version>=6:
                for expected,blob in db.execute('SELECT s.sha256,d.csv FROM source_details d JOIN sources s ON s.id=d.source_id'):
                    if hashlib.sha256(blob).hexdigest()!=expected:note('FEHLER','Archivierte Importdatei stimmt nicht mit Prüfsumme überein',sha256=expected)
                    else:archived.append(blob)
            for blob in (archived+[file.read_bytes() for file in sorted(Path(source_dir).glob('*.csv'))]):
                sha=hashlib.sha256(blob).hexdigest(); source=sources.get(sha)
                if not source:note('FEHLER','Originaldatei nicht importiert',sha256=sha);continue
                if sha in found:continue
                found.add(sha)
                _,headers,desc,rows,error=inspect_csv(blob)
                stored=source_rows[source['id']]
                if not desc or error:note('WARNUNG','Quelle hat Importfehler',source=source['id'])
                if desc and (tuple(desc)!=tuple(source[k] for k in ('format','account','period_start','period_end')) or json.loads(source['metadata_json'])!=json.loads(json.dumps(headers))):
                    note('FEHLER','Metadaten weichen ab',source=source['id'])
                if set(stored)!={line for line,*_ in rows}:note('FEHLER','Quellzeilen fehlen oder sind zusätzlich',source=source['id'])
                for line,raw,item,err in rows:
                    match=stored.get(line)
                    if not match:continue
                    i=match['booking_id']; b=bookings.get(i)
                    if json.loads(match['raw_json'])!=raw:note('FEHLER','Rohtext abweichend',source=source['id'],line=line,id=i)
                    if item is None:
                        if i is not None:note('FEHLER','Nichtbuchungszeile verknüpft',source=source['id'],line=line,id=i)
                        continue
                    if match['outcome']!='overlap':origins[i]+=1
                    else:overlaps+=1
                    fp=hashlib.sha256(json.dumps([' '.join(str(v).casefold().split()) for v in item]).encode()).hexdigest()
                    if not b or b['account']!=source['account'] or tuple(b[k] for k in FIELDS)!=item or b['fingerprint']!=fp:
                        note('FEHLER','Importwert oder Fingerabdruck weicht ab',source=source['id'],line=line,id=i)
                    expected='pending_duplicate' if match['outcome']=='suspect' else 'active'
                    if not b or match['outcome'] not in ('booking','overlap','suspect') or match['outcome']!='overlap' and b['import_status']!=expected:
                        note('FEHLER','Importstatus unstimmig',source=source['id'],line=line,id=i)
            for sha in sources.keys()-found:note('FEHLER','Importquelle im Prüfverzeichnis fehlt',source=sources[sha]['id'])
            for i in ids:
                if origins[i]!=1:note('FEHLER','Buchung ohne genau eine Ursprungszeile',id=i,count=origins[i])
            duplicate_ids={i for i,r in bookings.items() if r['import_status']=='pending_duplicate'}
            candidate_ids=set()
            for i,j,exact in db.execute('SELECT booking_id,candidate_id,exact_fingerprint FROM duplicate_candidates'):
                x,y=bookings.get(i),bookings.get(j);candidate_ids.add(i)
                if i not in duplicate_ids or not y or i==j or any(x[k]!=y[k] for k in ('account','day','cents')) or bool(exact)!=(x['fingerprint']==y['fingerprint']):note('FEHLER','Ungültiger Dublettenkandidat',ids=[i,j])
            for i in duplicate_ids-candidate_ids:note('FEHLER','Dublettenkandidat fehlt',id=i)
            events=list(db.execute('SELECT * FROM review_actions ORDER BY id'))
            decisions,links,deferred=replay(events,ids,note)
            projected=dashboard(db); by_id={t['id']:t for t in projected['tx']}
            normal={}; refunds={}; refund_total=Counter(); used=Counter()
            for a,b,k in links:
                if a in hidden or b in hidden:note('FEHLER','Finanzbeziehung verweist in den Papierkorb',ids=[a,b],kind=k)
                x,y=bookings[a],bookings[b]; used[b]+=1
                if k in ('transfer','reversal'):used[a]+=1;normal[a]=normal[b]=k
                else:refunds[b]=a;refund_total[a]+=y['cents']
                if x['cents']>=0 or y['cents']<=0 or k!='refund' and (x['cents']+y['cents'] or (x['account']==y['account'])!=(k=='reversal')):
                    note('FEHLER','Verknüpfung rechnerisch unzulässig',ids=[a,b],kind=k)
            for i in set(used)|set(refund_total):
                if used[i]>1 or refund_total[i] and (i in normal or refund_total[i]>-bookings[i]['cents']): note('FEHLER','Mehrfachbelegung oder überhöhte Erstattung',id=i)
            matrix=defaultdict(lambda:[0,0,0,0]); cats=defaultdict(lambda:[0,0,0,0]); costs=Counter(); exclusions=defaultdict(list); mismatches=[]; per_row={}; invalid=[]
            reviewed=0; gross=0; refund_sum=0; legacy_income=legacy_expense=0
            tax_counts=Counter(); tax_empty=[]; monthly_reference=[]; active_ids=set()
            manual_cost=dict(db.execute('SELECT booking_id,value FROM analysis_cost')); tax_overrides={}
            proposals={i:json.loads(payload) for i,payload in db.execute('SELECT booking_id,payload FROM proposals')}
            for row in events:
                e=json.loads(row['data'])
                if row['undone']:continue
                op=e['op']
                if op in ('tax-edit','batch-tax'):
                    for i in e['ids']:
                        cents=e['amounts'][str(i)] if op=='batch-tax' else e.get('tax_cents')
                        tax_overrides[i]=(e.get('tax'),cents,e.get('tax_note',''))
                elif op in ('classify','learn-classify'):
                    for i in e['ids']:tax_overrides.pop(i,None)
                if op=='batch-cost':
                    for i in e['ids']:
                        if e['value']:manual_cost[i]=e['value']
                        else:manual_cost.pop(i,None)
            for i,b in bookings.items():
                if i in hidden:
                    if decisions.get(i,{}).get('op')=='external-transfer':note('FEHLER','Bestätigtes Eigenkonto im Papierkorb',id=i)
                    continue
                d=decisions.get(i,{}); op=d.get('op'); n=b['cents']; active=b['import_status']=='active' or d.get('keep') is True
                discarded=op=='duplicate' and not d.get('keep'); active=active and not discarded
                checked=bool(d and (op!='duplicate' or discarded)); reviewed+=checked
                parent=refunds.get(i,i); root=bookings[parent]; root_decision=decisions.get(parent,{})
                cat=None if i in normal or op=='external-transfer' else root_decision.get('category') or None
                if cat and (cat not in projected['categories'] or cat.startswith('Einnahmen / ')!=(root['cents']>0)):invalid.append(i)
                saving=(root['cents']<0 and root_decision.get('category')=='Finanzen / Sparen & Anlage' and root_decision.get('op')!='external-transfer' and not re.search('geb.hr|entgelt|provision|kostenabrechnung',(root['memo']+' '+root['kind']).casefold()))
                if op=='external-transfer':
                    text=(b['memo']+' '+b['party']+' '+d.get('own_account','')).casefold()
                    saving=bool(re.search(r'sparplan|tagesgeld|festgeld|depotzuf.hrung|\betf\b|wertpapierkauf|\bdepot\b',text)) and not re.search('geb.hr|entgelt|provision|kostenabrechnung',(b['memo']+' '+b['kind']).casefold())
                vals=[0,0,0,n if active else 0]
                if active and i not in normal and op!='external-transfer':
                    if i in refunds or n<0:legacy_expense-=n
                    else:legacy_income+=n
                if active:
                    if saving and i not in normal:vals[2]=-n
                    elif i not in normal and op!='external-transfer':
                        if n<0 or i in refunds: vals[1]=-n; gross+=max(0,-n);refund_sum+=n if i in refunds else 0
                        else: vals[0]=n
                if not vals[0] and not vals[1]:exclusions['Anlage' if vals[2] else 'Umbuchung/Storno' if i in normal or op=='external-transfer' else 'Import/Nullbetrag'].append(i)
                t=by_id.get(i,{})
                if (t.get('analysis_amounts')!=vals or (t.get('category') or None)!=cat or t.get('reviewed')!=checked or t.get('deferred')!=(i in deferred) or t.get('status')!=('excluded' if discarded else 'active' if active else 'pending')):
                    mismatches.append(dict(id=i,expected=vals,actual=t.get('analysis_amounts'),category=cat))
                tax,amount,text=tax_overrides.get(i,(d.get('tax'),abs(n),''))
                if i in normal or op=='external-transfer':tax,amount=None,None
                expected_status='confirmed' if tax else None
                if not tax and not checked and i not in tax_overrides and i not in normal and op!='external-transfer' and proposals.get(i,{}).get('tax'):
                    tax,amount,expected_status=proposals[i]['tax'],abs(n),'suggested'
                expected=(tax or None,amount if tax else None,expected_status,text if tax else '')
                actual=(t.get('tax_group') or None,t.get('tax_cents'),t.get('tax_status'),t.get('tax_note','') if t.get('tax_group') else '')
                tax_counts['checked_rows']+=1
                tax_counts['projected_'+(expected_status or 'none')]+=1
                tax_effective=active and expected_status is not None
                if tax_effective:tax_counts['visible_'+expected_status]+=1
                if not active and expected_status:tax_counts['hidden_inactive']+=1
                if i in normal or op=='external-transfer':tax_counts['suppressed_by_type']+=1
                if t.get('tax_group')=='' and expected==actual:tax_empty.append(i)
                expected_visible=expected if tax_effective else None
                actual_visible=actual if t.get('status')=='active' and t.get('tax_status') in ('confirmed','suggested') else None
                if expected!=actual or expected_visible!=actual_visible:
                    note('FEHLER','Steuerkennzeichen weicht vom Entscheidungsprotokoll ab',id=i,
                         expected=list(expected[:3]),actual=list(actual[:3]),note_matches=expected[3]==actual[3],
                         expected_visible=tax_effective,actual_visible=actual_visible is not None)
                if tax and (tax not in projected['tax'] or type(amount) is not int or not 0<amount<=abs(n)):
                    note('FEHLER','Steuergruppe oder Teilbetrag ungültig',id=i)
                per_row[i]=vals
                if active:active_ids.add(i)
                monthly_reference.append(dict(id=i,account=b['account'],day=b['day'],category=cat,values=vals,cost=t.get('cost'),unreviewed=not checked and not discarded))
                for key in ('gesamt',b['account'],b['day'][:4],b['day'][:7],b['day'][:4]+f'-Q{(int(b["day"][5:7])-1)//3+1}',f'{b["account"]}/{b["day"][:7]}',f'Prüfstatus/{"geprüft" if checked else "übersprungen" if i in deferred else "offen"}'):
                    matrix[key]=[a+b for a,b in zip(matrix[key],vals)]
                key=cat or '(ohne wirksame Kategorie)'; cats[key]=[a+b for a,b in zip(cats[key],vals)]
                if vals[1]:
                    cost=t.get('cost');costs[cost]+=vals[1]
                    expected_cost=manual_cost.get(parent)
                    if expected_cost is not None and cost!=expected_cost:note('FEHLER','Manuell festgelegte Kostenart weicht ab',id=i,expected=expected_cost,actual=cost)
                    if cost not in projected['costs']:note('FEHLER','Haushaltsausgabe ohne Kostenart',id=i,cents=vals[1])
            for entry in mismatches:note('FEHLER','Dashboard-Projektion weicht ab',**entry)
            if (legacy_income,legacy_expense)!=(projected['income'],projected['expenses']):note('FEHLER','Bisherige Finanzsummen weichen vom Ereignisprotokoll ab',expected=[legacy_income,legacy_expense],actual=[projected['income'],projected['expenses']])
            if sum(costs.values())!=matrix['gesamt'][1]:note('FEHLER','Kostenarten summieren sich nicht auf Haushaltsausgaben')
            if set(by_id)!=ids-hidden.keys() or reviewed!=projected['done']:note('FEHLER','Datensatzmenge oder Prüfstand weicht ab')
            if invalid:note('WARNUNG','Historische Kategorie passt nicht zur Zahlungsrichtung',ids=sorted(set(invalid)))
            note('INFORMATION','Spar-/Anlagebeträge sind nicht in der Haushalts-Kategorienansicht enthalten',ids=sorted(exclusions['Anlage']))
            declared={r[0] for r in db.execute('SELECT booking_id FROM proposals')}
            if ids-declared:note('FEHLER','Analyse fehlt',ids=sorted(ids-declared))
            memberships=Counter(i for s in projected['series'] for i in s['ids'])
            for i,n in memberships.items():
                if n>1:note('FEHLER','Buchung mehrfach in Zahlungsserien',id=i)
            groups=defaultdict(list)
            from analytics import provider_family
            for s in projected['series']:
                if s['status'] not in ('Abgelehnt','Beendet'):groups[provider_family(s['merchant'])].append(s)
                if s.get('conflict'):note('WARNUNG','Konflikt bei Serienfestlegung',series=s['id'],aliases=s.get('aliases',[]))
            for family,ss in sorted(groups.items()):
                if len(ss)<2:continue
                note('WARNUNG','Mehrere Serien desselben Anbieters; mögliche Aufspaltung oder getrennte Verträge',provider=family,reason='Konten, Rhythmen, überlappende Zahlungen und Referenzen getrennt prüfen; keine Zusammenführung ohne eindeutige Fortsetzung.',
                     series=[dict(id=s['id'],count=len(s['ids']),start=bookings[s['ids'][0]]['day'],end=s['date'],cadence=s['cadence'],ids=s['ids']) for s in ss])
            if schema_version>=6:
                bad={r[0] for r in db.execute('SELECT booking_id FROM manual_series_booking')} & hidden.keys()
                if bad:note('FEHLER','Manuelle Zahlungsserie verweist in den Papierkorb',ids=sorted(bad))
            coverage=[(s['account'],s['period_start'],s['period_end']) for s in sources.values() if s['error'] is None and s['id'] not in hidden_sources
                      and not any(r['outcome']=='error' or r['booking_id'] in hidden for r in source_rows[s['id']].values())]
            result['monthly_audit']=audit_monthly(projected,monthly_reference,coverage,active_ids,note)
            result['tax_audit']={**tax_counts,'equivalent_empty_group_ids':sorted(tax_empty),
                                 'rule':'Leere Gruppe und NULL bedeuten kein Kennzeichen; aktive Einzel-/Sammelsteuerkorrekturen werden in Ereignisreihenfolge wiedergegeben. Spätere vollständige Klassifikation ersetzt frühere Korrekturen; Undo-Ereignisse werden ignoriert. Umbuchung/Storno unterdrücken Kennzeichen; inaktive Datensätze fehlen in der Steuerliste.'}
            result.update(bookings=len(ids),active_bookings=len(ids)-len(hidden),trashed_bookings=len(hidden),financially_active_bookings=len(active_ids),
                          reverted_imports=len(hidden_sources),reviewed=reviewed,events=len(events),sources=len(found),overlaps=overlaps,duplicate_candidates=len(duplicate_ids),
                          open_duplicates=sum(i not in decisions for i in duplicate_ids),
                          categories={k:cats[k] for k in sorted(set(projected['categories'])|cats.keys())},costs=dict(costs), totals=dict(matrix),
                          reference_fields=['Einnahmen','Haushaltsausgaben netto','Sparen netto','Kontogeldfluss'],
                          household_gross=gross,refunds=refund_sum,surplus=matrix['gesamt'][0]-matrix['gesamt'][1],
                          transfers=sum(k=='transfer' for _,_,k in links),transfer_cents=sum(bookings[a]['cents']*-1 for a,_,k in links if k=='transfer'),
                          reversals=sum(k=='reversal' for _,_,k in links),external=sum(d.get('op')=='external-transfer' for d in decisions.values()),
                          excluded_duplicates=sum(d.get('op')=='duplicate' and not d.get('keep') for d in decisions.values()),
                          spot_checks={i:per_row[i] for i in (4818,4782) if i in per_row})
    except (sqlite3.Error,OSError,ValueError,KeyError,TypeError,IndexError) as exc:
        note('FEHLER','Audit nicht vollständig ausführbar',detail=str(exc))
    result['finished_at_utc']=datetime.now(timezone.utc).isoformat()
    result['counts']={k:sum(x['level']==k for x in findings) for k in ('FEHLER','WARNUNG','INFORMATION')}
    return result


def compare_archived_tax(r,path):
    legacy=json.loads(Path(path).read_text(encoding='utf-8'))
    old={f['id'] for f in legacy['findings'] if f['level']=='FEHLER' and f['message']=='Steuerkennzeichen weicht vom Entscheidungsprotokoll ab'}
    equivalent=set(r.get('tax_audit',{}).get('equivalent_empty_group_ids',[]))
    current={f['id'] for f in r['findings'] if f['message']=='Steuerkennzeichen weicht vom Entscheidungsprotokoll ab'}
    return dict(file=Path(path).name, archived_count=len(old), empty_group_count=len(equivalent),
                reproduced_false_positives=len(old&equivalent), archived_ids_not_explained=sorted(old-equivalent),
                additional_empty_group_ids=sorted(equivalent-old), current_tax_mismatch_ids=sorted(current))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--db',type=Path,default=FRESH_DB);p.add_argument('--sources',type=Path,default=ROOT);p.add_argument('--json',type=Path);p.add_argument('--markdown',type=Path);p.add_argument('--compare-tax-report',type=Path);a=p.parse_args()
    for dest in (a.json,a.markdown):
        if dest and ((dest.suffix.lower() not in ('.json','.md')) or dest.exists()):p.error('Berichtsdatei muss neu sein und auf .json oder .md enden.')
    r=run_audit(a.db,a.sources)
    if a.compare_tax_report:r['archived_tax_comparison']=compare_archived_tax(r,a.compare_tax_report)
    data=json.dumps(r,ensure_ascii=False,indent=2)
    text=f"# SaldoLens-Audit {r['audit_version']}\n\n{r.get('bookings',0)} importierte Buchungen · {r.get('active_bookings',0)} außerhalb des Papierkorbs · {r.get('trashed_bookings',0)} im Papierkorb · {r['counts']['FEHLER']} Fehler · {r['counts']['WARNUNG']} Warnungen.\n\nZeit (UTC): {r['started_at_utc']}\n\nSnapshot SHA-256: `{r.get('database',{}).get('snapshot_sha256','nicht verfügbar')}`\n\nPrüfumfang: {', '.join(r['scope'])}.\n\n"+'\n'.join(f"- **{x['level']}**: {x['message']} — {json.dumps({k:v for k,v in x.items() if k not in ('level','message')},ensure_ascii=False)}" for x in r['findings'])
    if a.compare_tax_report:
        c=r['archived_tax_comparison']; text+=f"\n\nSteuerabgleich mit `{c['file']}`: {c['reproduced_false_positives']} von {c['archived_count']} Treffern als leere Steuergruppe ohne wirksames Kennzeichen reproduziert. Nicht erklärt: {len(c['archived_ids_not_explained'])}. Aktuelle Abweichungen: {len(c['current_tax_mismatch_ids'])}."
    if a.json:
        with a.json.open('x',encoding='utf8') as out:out.write(data+'\n')
    if a.markdown:
        with a.markdown.open('x',encoding='utf8') as out:out.write(text+'\n')
    print(text.split('\n\n')[1] if a.json or a.markdown else data)
    return int(bool(r['counts']['FEHLER']))


if __name__=='__main__': raise SystemExit(main())
