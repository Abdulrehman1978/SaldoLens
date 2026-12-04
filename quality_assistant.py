"""Local assistant orchestration and review progress; decisions use the ledger commands."""
import atexit
from collections import Counter
from contextlib import closing
import json
import sqlite3
import subprocess
import sys
from threading import RLock, Thread
from uuid import uuid4

from analytics import is_savings_expense
from finance import ROOT, norm
from ledger_transaction import ledger_transaction
from quality_review import compare, connect_read, raw_rows, token, write_json
from quality_v2 import human_refs, utc, validate
from quality_worker import MODEL, failure, read
from ollama_runtime import RuntimeErrorLocal
from review_dashboard import batch_preview, change, dashboard
from review_engine import INTERMEDIARY, category_fits, scan

JOBS={}
PREPARING={}
LOCK=RLock()
SAVING='Finanzen / Sparen & Anlage'
FIELDS=('art','category','cost','tax','saving','recurring')


def worker_active(root):
    lock=root/'worker-lock.sqlite3'
    if not lock.exists():return False
    with closing(sqlite3.connect(lock,timeout=0)) as db:
        try:db.execute('BEGIN EXCLUSIVE');return False
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):return True
            raise


def job_status(path):
    with LOCK:
        root=path.parent/'quality'/'jobs'; key=read(root/'current.json')
        if not key:return dict(status='idle')
        folder=root/key; info=read(folder/'progress.json',{})
        process=JOBS[path][0] if path in JOBS and JOBS[path][1]==folder else None
        running=path in PREPARING or process is not None and process.poll() is None or worker_active(root)
        settings=read(folder/'settings.json',{});info.update(scope=settings.get('scope','second'),model=settings.get('model',MODEL))
        if running:return dict(info,status='pausing' if (folder/'pause').exists() else 'running')
        exitcode=process.returncode if process is not None else read(folder/'exit.json',{}).get('code')
        checkpoint=read(folder/'production.json',{})
        saved_model=read(folder/'model.json',{})
        can_resume=bool(checkpoint.get('signature') and (checkpoint.get('values') or checkpoint.get('errors')) and not saved_model.get('unstable'))
        if info.get('status')=='complete':return info
        if info.get('status') not in ('paused','error'):
            if exitcode not in (0,None):
                kind={3:'storage',4:'database'}.get(exitcode,'worker')
                info.update(status='error',error_kind=kind,error=f'Der Prüfprozess wurde unerwartet beendet (Exit-Code {exitcode}). Siehe worker.log.')
            else:info.update(status='paused',error='Die Prüfung läuft nicht mehr.')
        return dict(info,resumable=can_resume,exit_code=exitcode,model_digest=saved_model.get('digest'))


def log_worker_exit(path,folder,process):
    code=process.wait()
    try:
        with (folder/'worker.log').open('a',encoding='utf-8') as log:
            print(f'[{utc()}] Prüfprozess PID {process.pid}, Exit-Code {code}',file=log)
        with LOCK:
            if JOBS.get(path)==(process,folder):write_json(folder/'exit.json',dict(code=code))
    except OSError:pass


def spawn_worker(path,folder,endpoint=None):
    (folder/'exit.json').unlink(missing_ok=True)
    with (folder/'worker.log').open('ab') as log:
        args=[sys.executable,'-u',str(ROOT/'quality_worker.py'),str(path.resolve()),str(folder.resolve())]
        if endpoint:args.append(endpoint)
        process=subprocess.Popen(args,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        JOBS[path]=(process,folder)
        Thread(target=log_worker_exit,args=(path,folder,process),daemon=True).start()


def prepare_worker(path,folder,control):
    try:
        endpoint=control.ensure(lambda:(folder/'pause').exists(),lambda state:write_json(folder/'progress.json',dict(ollama=state,phase='Ollama wird gestartet',done=0,total=0)))
        with LOCK:
            if control.closed or (folder/'pause').exists():raise InterruptedError
            spawn_worker(path,folder,endpoint)
    except InterruptedError:write_json(folder/'progress.json',dict(status='paused'))
    except (OSError,ValueError,sqlite3.Error) as exc:
        failure(folder,{},exc,exc.kind if isinstance(exc,RuntimeErrorLocal) else 'storage',worker_started=False)
    finally:
        with LOCK:PREPARING.pop(path,None)


def job_command(path, op, model=MODEL, scope='second', control=None):
    with LOCK:
        current=job_status(path);status=current['status'];root=path.parent/'quality'/'jobs'
        if op=='pause':
            if status!='running':raise ValueError('Es läuft gerade keine Prüfung.')
            (root/read(root/'current.json')/'pause').touch();return
        if status in ('running','pausing'):raise ValueError('Eine Prüfung läuft bereits.')
        if op=='resume':
            if not current.get('resumable'):raise ValueError('Kein gespeicherter Fortsetzungsstand vorhanden. Bitte eine neue Prüfung starten.')
            if control:control.require_inference(current['model'],current.get('model_digest'))
            folder=root/read(root/'current.json');(folder/'pause').unlink(missing_ok=True)
        elif op=='start':
            if scope not in ('pre','second') or not isinstance(model,str) or not 0<len(model)<=200:
                raise ValueError('Bitte einen gültigen Arbeitsmodus und ein lokales Modell wählen.')
            if control:control.require_inference(model)
            folder=root/uuid4().hex;folder.mkdir(parents=True);write_json(folder/'settings.json',dict(model=model,scope=scope));write_json(root/'current.json',folder.name)
        else:raise ValueError('Unbekannte Laufaktion.')
        (folder/'exit.json').unlink(missing_ok=True)
        write_json(folder/'progress.json',dict(phase='Prüfung vorbereiten',done=0,total=0,label='Buchungen'))
        if control is None:spawn_worker(path,folder)
        else:
            thread=Thread(target=prepare_worker,args=(path,folder,control),daemon=True);PREPARING[path]=(thread,folder);thread.start()


@atexit.register
def pause_workers():
    with LOCK:
        folders=[folder for process,folder in JOBS.values() if process.poll() is None]
        folders.extend(folder for _,folder in PREPARING.values())
    for folder in folders:
        try:(folder/'pause').touch()
        except OSError:pass


def history(db):
    return [(row[0],json.loads(row[1])) for row in db.execute('SELECT id,data FROM review_actions WHERE undone=0 AND instr(data,\'"quality"\')>0 ORDER BY id DESC')]


def series_index(view):
    return {i:s for s in view['series'] for i in s['ids']}


def versions(view, series):
    return {t['id']:token([t['batch_version'],t['decision'],t['proposal_category'] if not t['reviewed'] else None,series.get(t['id'])]) for t in view['tx']}


def prediction_key(p):
    return token([p.get(k) for k in (*FIELDS,'other')])


def proposal_options(x,t,series):
    p=x['model']; diff=x['diff']; available=[]; editable=[]
    if t['status']=='active' and not x['linked']:
        if not t['no_category'] and t['cents']:
            editable+=['category','tax'] if t['cents']<0 else ['category']
            if 'category' in diff and p['category'] and category_fits(p['category'],t['cents']):available.append('category')
            if 'tax' in diff and p['tax'] and t['cents']<0 and not t['tax_status']:available.append('tax')
            if t['cents']<0:editable.append('saving')
        if t['cost_editable']:
            editable.append('cost')
            if 'cost' in diff and p['cost'] not in ('','Unklar'):available.append('cost')
        if t['cents']:
            editable.append('art')
            if 'art' in diff and p['art']=='Umbuchung' and p.get('other') and p.get('confidence')=='hoch':available.append('art')
    if t['status']=='active' and t['external_transfer'] or x['human']['art']=='Umbuchung' and x['human'].get('other'):
        if 'art' not in editable:editable.append('art')
    if t['status']=='active' and (series or t['cents']<0 and t['analysis_amounts'][1]>0 and t['flow_kind']=='household') and not (series and series['conflict']):editable.append('recurring')
    return available,editable


def group_key(x,t,series,raw):
    if (x['diff']!=['category'] or x['linked'] or x.get('pattern') or t['status']!='active' or series
        or not t['party'] or not t['memo'] or INTERMEDIARY.search(t['party']+' '+t['memo']) or t['duplicates']
        or t['tax_status'] or t.get('cost_source')=='Festgelegt' or t['flow_kind']!='household' or x['model']['category']==SAVING
        or 'category' not in x['adopt']):return None
    return token([t['account'],norm(t['party']),norm(t['memo']),raw['kind'],raw['peer'],t['cents'],t['reviewed'],
                  x['human'],x['model']['art'],x['model']['category'],x['model']['confidence']])


class Projection:
    """Cache only immutable read models, keyed by SQLite's connection-local change counter."""
    stamp=None
    state=None

    def read(self,db):
        before=self.version(db)
        if before==self.stamp:return self.state
        raw=raw_rows(db,include_trash=True);view=dashboard(db,include_monthly=False);series=series_index(view)
        state=(raw,view,series,versions(view,series))
        # Don't cache a read if another connection committed during the snapshot.
        if before==self.version(db):self.stamp,self.state=before,state
        return state

    def replace(self,db,raw,view):
        series=series_index(view);current=versions(view,series)
        self.stamp,self.state=self.version(db),(raw,view,series,current)
        return current

    def invalidate(self):self.stamp,self.state=None,None

    @staticmethod
    def version(db):return db.execute('PRAGMA data_version').fetchone()[0]


class AssistantSession:
    def __init__(self,path,db):self.path,self.db=path,db;self.lock=RLock();self.projection=Projection()

    def state(self,mode):
        with self.lock:
            version=self.projection.version(self.db)
            with ledger_transaction(self.db):
                self.db.execute('BEGIN')
                result,_,_=review_state(self.db,self.path,mode,projection=self.projection)
            if version!=self.projection.version(self.db):self.projection.invalidate()
        return dict(result,job=job_status(self.path))

    def save(self,req):
        with self.lock:
            try:return decide(self.db,self.path,req,projection=self.projection)
            except BaseException:
                self.projection.invalidate()
                raise

    def close(self):
        with self.lock:self.db.close()


def review_state(db,path,mode='second',include_catalog=True,projection=None):
    if mode not in ('second','pre','manual'):raise ValueError('Unbekannter Arbeitsmodus.')
    out=path.parent/'quality'; blind=read(out/('pre-blind.json' if mode=='pre' else 'blind.json')) if mode!='manual' else None; events=history(db)
    latest=db.execute('SELECT id FROM review_actions WHERE undone=0 ORDER BY id DESC LIMIT 1').fetchone()
    raw,view,series,current=(projection or Projection()).read(db); index={t['id']:t for t in view['tx']}
    pending=[t for t in view['tx'] if not t['reviewed'] and t['status']!='excluded']; tasks=len(pending)
    meta=dict(available=len(index),new_bookings=tasks,model=MODEL,mode=mode)
    original_rows={t['id']:t for t in raw}
    stale=False
    if blind:
        archived=blind['predictions']; matched=[r for r in raw if str(r['id']) in archived]
        if token(matched)!=blind['raw_hash']:
            blind=None;stale=True
        else:
            active={k:p for k,p in archived.items() if int(k) in index}
            blind=dict(blind,count=len(active),predictions=active)
            if 'selection' in blind:blind['selection']=[i for i in blind['selection'] if i in index]
    if mode=='second' and not blind:return dict(meta,report=None,stale=stale),view,None
    if mode=='pre' and not blind:return dict(meta,report=None,stale=stale),view,None
    risk=set(view['risk_ids']) if 'risk_ids' in view else {r['a'] for r in view['links']}|{r['b'] for r in view['links']}
    if mode=='second':
        covered=dict(view,tx=[t for t in view['tx'] if str(t['id']) in blind['predictions']])
        report=(validate if blind['version'].startswith('2.') else lambda b,p,view:compare(p,b,view=view))(blind,path,view=covered)
        report['items']=[x for x in report['items'] if x['reviewed']]
    else:
        linked={i for r in view['links'] for i in (r['a'],r['b'])}
        pending=[t for t in pending if not blind or t['id'] in blind.get('selection',[])]
        items=[]
        for t in pending:
            p=blind['predictions'][str(t['id'])] if blind else {**dict.fromkeys(FIELDS,''),'evidence':'','confidence':''}
            fields=[f for f in ('category','art','cost','tax','saving','recurring') if p.get(f) not in ('',None,'unklar','Unklar')]
            items.append(dict(id=t['id'],party=t['party'],memo=t['memo'],day=t['day'],cents=t['cents'],reviewed=False,status=t['status'],
                human=dict.fromkeys(FIELDS,''),model=p,linked=t['id'] in linked,diff=fields,important=False))
        report=dict({k:v for k,v in (blind or {}).items() if k not in ('predictions','selection')},items=items,run=blind['run'] if blind else 'manual',
                    count=len(blind.get('selection',[])) if blind else tasks)
    by_id={x['id']:x for x in report['items']}; dispositions={}; resolved=[]
    for eid,event in events:
        q=event['quality']
        for key,entry in q['cases'].items():
            if q.get('mode','second')!=mode:continue
            i=int(key);x=by_id.get(i);p=blind['predictions'].get(key) if blind else x['model'] if x else dict.fromkeys(FIELDS,'')
            if i in dispositions or not p or current.get(i)!=entry['after'] or prediction_key(p)!=entry['prediction']:continue
            if x and q['decision'] in ('keep','later') and entry['fields']!=x['diff']:continue
            if x and q['decision'] in ('adopt','edit') and (mode!='second' or set(entry['fields'])!=set(x['diff'])):continue
            dispositions[i]=dict(action=q['decision'],at=q['at'],event=eid)
            if not x and q['decision'] in ('keep','adopt','edit'):
                t=index[i]; s=series.get(i)
                effective=dict(category=t['category'],cost=t['cost'] if t.get('cost_source')=='Festgelegt' else '',
                    tax=t['tax_group'] if t['tax_status']=='confirmed' else '',saving='Hinweis' if t['flow_kind']=='saving' else '',
                    recurring=s['status']+' · '+s['kind'] if s else '',art='Umbuchung' if t['external_transfer'] else '')
                resolved.append(dict(id=i,party=t['party'],day=t['day'],cents=t['cents'],memo=t['memo'],
                    diff=entry['fields'],current=effective,model={k:p.get(k) for k in FIELDS},**dispositions[i]))
    archived=read(out/'result.json',{}) if mode=='second' else {}
    for run,kept in (read(out/'kept.json',{}) if mode=='second' else {}).items():
        if not kept:continue
        historical=archived if archived.get('run')==run else read(out/'runs'/(run[:16]+'-result.json'),{})
        original={x['id']:x for x in historical.get('items',[])}
        for i in kept:
            old=original.get(i); new=by_id.get(i)
            if i not in dispositions and old and new and old['diff']==new['diff'] and prediction_key(old['model'])==prediction_key(new['model']) and all(old['human'].get(k)==new['human'].get(k) for k in FIELDS):
                dispositions[i]=dict(action='keep')
    for i,x in by_id.items():
        t=index[i]; s=series.get(i); x['revision']=current[i];x['account']=t['account'];x['disposition']=dispositions.get(i,{}).get('action','open');x['decided_at']=dispositions.get(i,{}).get('at')
        x['adopt'],x['editable']=proposal_options(x,t,s);x['group']=group_key(x,t,s,original_rows[i]) if mode=='second' else None
        if mode=='pre':
            if not x['model'].get('category') or x['model'].get('art') not in ('Ausgabe','Einnahme'):
                x['adopt']=[f for f in x['adopt'] if f=='art']
            else:x['adopt']=[f for f in x['adopt'] if f=='art' or f=='category' and i not in risk and (t.get('proposal') or {}).get('art') not in ('Umbuchung?','Erstattung?','Dublettenverdacht')]
        x['series']=dict(id=s['id'],kind=s['kind'],name=s['product'] or s['merchant'],status=s['status'],count=len(s['ids'])) if s else None
        other=x['model'].get('other')
        if 'art' in x['adopt'] and other in index:
            candidate=index[other]
            x['counterpart']=dict(id=other,day=candidate['day'],party=candidate['party'],account=candidate['account'],cents=candidate['cents'],revision=current[other])
        if 'category' in x['adopt'] and t['cents']<0:
            x['expense_delta']=(0 if is_savings_expense(t,x['model']['category']) else -t['cents'])-t['analysis_amounts'][1]
        x['current']={**x['human'],'cost':t['cost'] if t.get('cost_source')=='Festgelegt' else '', 'tax':t['tax_group'] if t['tax_status']=='confirmed' else ''}
    counters=Counter(x['disposition'] for x in by_id.values()); counters['done']=len(resolved)+sum(counters[a] for a in ('keep','adopt','edit'))
    latest_quality=next((item for item in events if item[1]['quality'].get('mode','second')==mode),None)
    undo=None
    if latest_quality:
        eid,event=latest_quality
        if eid==latest[0] or event['op']=='quality-note' and not event.get('quality_series'):undo=eid
    audit=read(out/'finance-audit-v6-trash.json') or read(out/'finance-audit-v4-final.json') or read(out/'finance-audit-v3.json') or read(out/'v2'/'finance-audit.json',{})
    report.update(counts=dict(counters),resolved=resolved,undo=undo,
                  audit=dict(counts=audit.get('counts'),at=audit.get('finished_at_utc')) if audit.get('counts') else None)
    if mode=='second' and include_catalog:
        limits=report.pop('system_limit_ids',{})
        report['catalog']={k:{**{f:p.get(f) for f in FIELDS},'evidence':p.get('evidence'),'limit':limits.get(int(k))} for k,p in blind['predictions'].items()}
        report['reference']={str(i):h for i,(t,h) in human_refs(path,view).items() if t['reviewed']}
    return dict(meta,report=report),view,blind


SERIES_TABLES=('manual_series','manual_series_booking','analysis_contract','analysis_series_kind')


def series_rows(db):
    return {table:{r[0]:list(r) for r in db.execute(f'SELECT * FROM {table}')} for table in SERIES_TABLES}


def series_changes(before,after):
    return {t:[[k,before[t].get(k),after[t].get(k)] for k in before[t].keys()|after[t].keys() if before[t].get(k)!=after[t].get(k)] for t in SERIES_TABLES}


def restore_series(db, changes):
    current=series_rows(db)
    if any(current[t].get(key)!=after for t in SERIES_TABLES for key,_,after in changes[t]):
        raise ValueError('Diese Zahlungsserie wurde inzwischen geändert und kann nicht automatisch rückgängig gemacht werden.')
    keys=('id','booking_id','series_id','series_id')
    for t,k in reversed(list(zip(SERIES_TABLES,keys))):
        db.executemany(f'DELETE FROM {t} WHERE {k}=?',[(key,) for key,_,_ in changes[t]])
    for t in SERIES_TABLES:
        for _,before,_ in changes[t]:
            if before:db.execute(f'INSERT INTO {t} VALUES ({",".join("?" for _ in before)})',before)


def batch(db,v,ids,field,value,**kwargs):
    d=dict(ids=ids,field=field,value=value,**kwargs)
    p=batch_preview(v,d)
    if p['eligible']!=ids or p['skipped']:raise ValueError('Nicht alle ausgewählten Buchungen sind dafür geeignet.')
    change(db,dict(d,op='batch-apply',token=p['token'],confirmed_ids=ids,confirm_open=True,confirm_type=True),locked_view=v)


def update_ledger(db,v,rows,req):
    x=rows[0];ids=sorted(r['id'] for r in rows);i=x['id']; t=next(t for t in v['tx'] if t['id']==i)
    field=req['field']; supplied=req.get('value',''); adopt=req['decision']=='adopt'
    if any(field not in r['adopt' if adopt else 'editable'] for r in rows):raise ValueError('Dieses Feld kann hier nicht direkt geändert werden.')
    value=x['model'][field] if adopt else supplied
    if field=='category':
        if not adopt and all(r['reviewed'] and (r['human']['category'] or '')==value for r in rows):
            raise ValueError('Die Kategorie ist unverändert. Nutze „Meine Entscheidung behalten“.')
        batch(db,v,ids,'category',value);return True
    if field=='cost':batch(db,v,ids,'cost',value);return False
    if len(ids)!=1:raise ValueError('Dieses Feld darf nur einzeln bearbeitet werden.')
    if field=='tax':
        cents=abs(x['cents']) if adopt else req.get('cents',0)
        change(db,dict(op='tax',id=i,group=value,cents=cents,status='confirmed' if value else 'none',note='' if adopt else req.get('note','')))
    elif field=='saving':
        if value not in ('saving','normal') or value=='normal' and t['category']!=SAVING:raise ValueError('Anlagezuordnung prüfen und gegebenenfalls die passende Haushaltskategorie wählen.')
        replacement=req.get('replacement','')
        if value=='normal' and replacement==SAVING:raise ValueError('Bitte eine andere Kategorie wählen.')
        batch(db,v,ids,'category',SAVING if value=='saving' else replacement);return True
    elif field=='art':
        if adopt or value=='internal':
            j=x['model'].get('other') if adopt else int(req['other'])
            current=versions(v,series_index(v))
            if not j or j==i or current.get(j)!=req.get('other_revision') or j not in current:raise ValueError('Gegenbuchung ist nicht mehr aktuell. Bitte erneut auswählen.')
            change(db,dict(op='manual-transfer',id=i,other=j))
        elif value=='external':change(db,dict(op='external-transfer',id=i,confirmed_own=True,own_account=req['own_account']))
        elif value=='normal' and t['external_transfer']:batch(db,v,ids,'type','normal')
        elif value=='release' and x['human']['art']=='Umbuchung' and x['human'].get('other'):change(db,dict(op='release-transfer',id=i,confirmed=True))
        else:raise ValueError('Beziehung bitte im Finanzassistenten bearbeiten.')
        return True
    elif field=='recurring':
        if x['series']:
            op='analysis-contract' if req.get('series_field')=='status' else 'analysis-series-kind'
            change(db,dict(op=op,series=x['series']['id'],value=value))
        else:change(db,dict(op='manual-series',ids=ids,name=req['name'],kind=value,cadence=req['cadence']))
    else:raise ValueError('Ungültiges Feld.')
    return False


def decide(db,path,req,projection=None):
    with ledger_transaction(db,immediate=True):
        mode=req.get('mode','second')
        payload,v,blind=review_state(db,path,mode,include_catalog=False,projection=projection);r=payload['report']
        if not r or r['run']!=req['run']:raise ValueError('Die Prüfergebnisse haben sich geändert. Bitte neu laden.')
        op=req['decision']; at=utc()
        if op=='undo':
            eid=r['undo']
            if not eid or eid!=req.get('event'):raise ValueError('Diese Entscheidung lässt sich nicht mehr sicher rückgängig machen.')
            event=json.loads(db.execute('SELECT data FROM review_actions WHERE id=?',(eid,)).fetchone()[0])
            if event['op']=='quality-note' and not event.get('quality_series'):
                event['quality']['undone_at']=at
                db.execute('UPDATE review_actions SET undone=1,data=? WHERE id=?',(json.dumps(event,ensure_ascii=False),eid))
            else:
                change(db,dict(op='undo'))
                if event['quality'].get('scan') or payload['new_bookings'] and event['quality'].get('field') in ('category','saving'):scan(db)
                if projection:projection.invalidate()
            return dict(changed=len(event['quality']['cases']))
        if op not in ('keep','later','reopen','adopt','edit','decline','finalize') or op=='keep' and mode!='second' or op=='decline' and mode!='pre':raise ValueError('Unbekannte Prüfentscheidung.')
        selection=req['selection']
        if not isinstance(selection,dict) or not 0<len(selection)<=100:raise ValueError('Bitte 1 bis 100 sichtbare Hinweise auswählen.')
        by_id={str(x['id']):x for x in r['items']};rows=[]
        for key,revision in selection.items():
            x=by_id.get(key)
            if not x or x['revision']!=revision or x['disposition'] not in (('later',) if op=='reopen' else ('open','later')):
                raise ValueError('Ein Hinweis ist nicht mehr aktuell. Bitte neu laden.')
            rows.append(x)
        if mode=='pre' and op in ('adopt','edit') and req.get('field') in ('category','saving'):
            raise ValueError('Kategorie oder Anlagezuordnung über „Prüfung abschließen“ ausdrücklich bestätigen.')
        if op=='finalize' and (mode!='pre' or len(rows)!=1):raise ValueError('Vorprüfungen einzeln ausdrücklich abschließen.')
        if len(rows)>1 and op in ('adopt','edit') and (req['field']!='category' or not rows[0]['group'] or any(x['group']!=rows[0]['group'] or x['disposition']!=rows[0]['disposition'] for x in rows)):
            raise ValueError('Diese Buchungen sind keine sicher gemeinsam bearbeitbare Gruppe.')
        last=db.execute('SELECT coalesce(max(id),0) FROM review_actions').fetchone()[0]; do_scan=False; series_log=None
        affected={x['id'] for x in rows}
        if op=='finalize':
            x=rows[0]; i=x['id']; value=req.get('value')
            normal='Ausgabe' if x['cents']<0 else 'Einnahme' if x['cents'] else ''
            if 'category' not in x['editable'] or not normal or req.get('art')!=normal or not isinstance(value,str):
                raise ValueError('Bitte eine passende Transaktionsart und Kategorie oder „Nicht eindeutig“ wählen.')
            batch(db,v,[i],'category',value)
            if cost:=req.get('cost'):change(db,dict(op='analysis-cost',ids=[i],value=cost))
            if tax:=req.get('tax'):
                if x['cents']>=0:raise ValueError('Steuerhinweis nur bei Ausgaben übernehmen.')
                change(db,dict(op='tax',id=i,status='confirmed',group=tax,cents=abs(x['cents']),note=''))
            if payload['new_bookings']>1:scan(db);do_scan=True
            updated=dashboard(db,include_monthly=False)
            after=projection.replace(db,raw_rows(db,include_trash=True),updated) if projection else versions(updated,series_index(updated))
        elif op in ('adopt','edit'):
            x=rows[0]
            if req['field']=='art':
                j=x['human'].get('other') if req.get('value')=='release' else x['model'].get('other') if op=='adopt' else req.get('other') if req.get('value')=='internal' else None
                if j:affected.add(int(j))
            elif req['field']=='recurring' and x['series']:
                affected.update(next(s for s in v['series'] if s['id']==x['series']['id'])['ids'])
            before=series_rows(db) if req['field']=='recurring' else None
            do_scan=update_ledger(db,v,rows,req)
            # Category feedback only changes suggestions for unreviewed rows. Relationships still rescan for type changes.
            do_scan=do_scan and (req['field']=='art' or payload['new_bookings']>0)
            if do_scan:scan(db)
            if before is not None:series_log=series_changes(before,series_rows(db))
            updated=dashboard(db,include_monthly=False)
            after=projection.replace(db,raw_rows(db,include_trash=True),updated) if projection else versions(updated,series_index(updated))
        else:after={x['id']:x['revision'] for x in rows}
        cases={str(x['id']):dict(before=x['revision'],after=after[x['id']],fields=x['diff'],prediction=prediction_key(x['model'])) for x in rows}
        info=dict(run=r['run'],mode=mode,decision='open' if op=='reopen' else 'edit' if op=='finalize' else op,cases=cases,at=at,scan=do_scan,field=req.get('field'),affected=sorted(affected))
        written=db.execute('SELECT id,data FROM review_actions WHERE id>? ORDER BY id DESC',(last,)).fetchall()
        if len(written)>1:
            if op!='finalize':raise ValueError('Die Änderung ließ sich nicht als eine Entscheidung speichern.')
            info['bundle']=sorted(row[0] for row in written)
        if written:
            eid,data=written[0];event=json.loads(data);event['quality']=info
            db.execute('UPDATE review_actions SET data=? WHERE id=?',(json.dumps(event,ensure_ascii=False),eid))
        else:
            event=dict(op='quality-note',quality=info)
            if series_log:event['quality_series']=series_log
            eid=db.execute('INSERT INTO review_actions(data) VALUES (?)',(json.dumps(event,ensure_ascii=False),)).lastrowid
        return dict(changed=len(affected),reviewed=len(rows),event=eid,at=at,
                    disposition=info['decision'],ids=sorted(cases),resolved=op in ('adopt','edit') and (mode!='second' and req['field'] in ('category','saving','art') or mode=='second' and all(set(x['diff'])=={req['field']} for x in rows) and op=='adopt'))


def get(path, status_only=False, mode='second'):
    job=job_status(path)
    if status_only:return dict(job=job)
    with closing(connect_read(path)) as db:
        db.execute('BEGIN');payload,_,_=review_state(db,path,mode)
    return dict(payload,job=job)