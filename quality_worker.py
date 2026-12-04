"""Run the existing v2 pipeline for the dashboard, with a per-run checkpoint."""
from contextlib import closing
from functools import partial
import json
from pathlib import Path
import sqlite3
import sys
from time import perf_counter, sleep

from ollama_runtime import ENDPOINTS, RuntimeErrorLocal, runtime
from quality_review import connect_read, raw_rows, token, write_json, LINKED, URL
from quality_v2 import VERSION, ModelV2, PreModel, candidate, checkpoint, inputs, load_old, pre_candidate, utc, validate

MODEL='qwen3.5:9b'


def read(path, default=None):
    for attempt in range(5):
        try:return json.loads(path.read_text(encoding='utf8'))
        except FileNotFoundError:return default
        except PermissionError:
            if attempt==4:raise
            sleep(.012*(attempt+1))


def run(path, job, model_factory=ModelV2, *, endpoint=URL, owned=False):
    out=path.parent/'quality'; work=out/'v2'; start=perf_counter()
    info={}; model=None; phase_kind='storage'
    config=read(job/'settings.json',{}); name=config.get('model',MODEL); scope=config.get('scope','second')
    def progress(phase,done,total,label='Buchungen'):
        info.update(phase=phase,done=done,total=total,label=label)
        write_json(job/'progress.json',info)
        if (job/'pause').exists():raise InterruptedError
    try:
        phase_kind='database'
        with closing(connect_read(path)) as db:rows=raw_rows(db)
        phase_kind='storage'
        fingerprint=token(rows); n=len(rows)
        prior=read(job/'input.json')
        if prior and prior['hash']!=fingerprint:raise ValueError('Der Buchungsbestand hat sich geändert. Bitte starte eine neue Prüfung.')
        if prior:selection=prior.get('selection',[])
        else:
            selection=[]
            if scope=='pre':
                # Scope selection is routing only; no human fields enter the inference input.
                from review_engine import dataset
                with closing(connect_read(path)) as db:
                    db.execute('BEGIN')
                    if token(raw_rows(db))!=fingerprint:raise ValueError('Der Buchungsbestand hat sich geändert.')
                    selection=[t['id'] for t in dataset(db)['rows'] if not t['decision'] or t['decision'].get('op')=='duplicate' and t['decision'].get('keep')]
                if not selection:raise ValueError('Es sind keine ungeprüften Buchungen für die Vorprüfung vorhanden.')
            write_json(job/'input.json',dict(hash=fingerprint,selection=selection))
        progress('Buchungen lesen',0,n); facts=inputs(rows);base={}
        for i,r in enumerate(rows,1):
            base[str(r['id'])]=candidate(r,facts[r['id']])
            if i%100==0 or i==n:progress('Buchungen prüfen',i,n)
        info['ollama']='loading'
        progress('Lokales Modell laden',n,n)
        info['bookings']=n
        sample=read(work/'sample.json',{}); cache=read(work/'qwen3.5-9b.json',{})
        values={}; result={}; selected=[]; reused_benchmark=False
        if n:
            pre_categories=None
            if scope=='pre':
                from review_engine import CATS
                with closing(connect_read(path)) as db:
                    pre_categories=CATS+[r[0] for r in db.execute('SELECT name FROM extra_categories ORDER BY name')]
            identity=read(job/'model.json',{})
            if identity.get('unstable'):raise ValueError('Das Modell wurde während der Prüfung geändert. Bitte eine neue Prüfung starten.')
            if model_factory is ModelV2:
                from quality_models import check_model
                phase_kind='model'
                model=check_model(name,partial(PreModel if scope=='pre' else model_factory,endpoint=endpoint),identity.get('digest'),endpoint)
                phase_kind='storage'
            else:model=model_factory(name)
            if pre_categories is not None:model.pre_categories=pre_categories
            info['ollama']='ready'
            write_json(job/'model.json',dict(name=name,digest=model.digest,endpoint=endpoint,options=dict(temperature=0,seed=42,num_ctx=2048,num_predict=240,think=False)))
            if (scope=='second' and name==MODEL and sample.get('raw_hash')==fingerprint and cache.get('metadata',{}).get('digest')==model.digest
                and set(cache.get('values',{}))==set(sample.get('ids',{}))):
                values=cache['values'];reused_benchmark=True
            wanted=set(selection)
            selected=[r for r in rows if r['id'] in wanted] if scope=='pre' else sorted(
                (r for r in rows if str(r['id']) not in values and base[str(r['id'])]['art'] not in LINKED),
                key=lambda r:(bool(base[str(r['id'])]['category']),-abs(r['cents']),r['id']))[:max(0,600-len(values))]
            try:
                result=checkpoint(job/'production.json',selected,facts,model,
                    lambda done,total:progress('Sprachmodell prüft ausgewählte Fälle',done,total,'Zusatzbewertungen'),
                    policy=['pre-fields-v1',pre_categories] if scope=='pre' else None)
            finally:
                if owned:model.unload()
            if scope!='pre' and len(result['values'])!=len(selected):raise RuntimeErrorLocal('model','Einige Modellantworten fehlen oder sind ungültig. Bitte Prüfung fortsetzen.')
            if model_factory is ModelV2 and not any(t['name']==name and t['digest']==model.digest for t in model.request('/api/tags')['models']):
                write_json(job/'model.json',dict(unstable=True))
                raise ValueError('Das Modell wurde während der Prüfung geändert. Bitte eine neue Prüfung starten.')
            values={**values,**result['values']}
        progress('Ergebnisse vergleichen',n,n)
        if scope=='pre':
            predictions={str(r['id']):pre_candidate(r,facts[r['id']],values.get(str(r['id'])),str(r['id']) not in values) if r['id'] in wanted else base[str(r['id'])] for r in rows}
        else:predictions={str(r['id']):candidate(r,facts[r['id']],values.get(str(r['id']))) for r in rows}
        old=load_old(out); evaluation=read(work/'evaluation.json',{}) if reused_benchmark else {}
        manifest=dict(version=VERSION,run=token([VERSION,job.name,fingerprint,scope,name,model.digest if model else None]),raw_hash=fingerprint,count=n,model=name,
            scope=scope,selection=selection,model_config=read(job/'model.json',{}),model_digest=model.digest if model else None,
            patterns=len(selected)+(len(cache.get('values',{})) if reused_benchmark else 0),patterns_completed=len(values),model_failures=len(selected)-len(result.get('values',{})),finished=utc(),
            seconds=round(perf_counter()-start,2),evaluation=evaluation,production=result.get('metadata'),predictions=predictions,
            previous_summary={**{k:old.get(k) for k in ('version','important','uncertain','agreement')},'deviations':len(old.get('items',[]))})
        archive=out/'runs';archive.mkdir(exist_ok=True)
        prefix=manifest['run'][:16];write_json(archive/(prefix+'-blind.json'),manifest)
        comparison=validate(manifest,path) if scope=='second' else None
        progress('Ergebnis speichern',n,n)
        if comparison is not None:
            write_json(archive/(prefix+'-result.json'),comparison);write_json(out/'result.json',comparison)
        write_json(out/('pre-blind.json' if scope=='pre' else 'blind.json'),manifest)
        write_json(job/'progress.json',dict(info,status='complete'))
    except InterruptedError:write_json(job/'progress.json',dict(info,status='paused'))
    except (ValueError,OSError,KeyError,sqlite3.Error) as exc:
        kind=exc.kind if isinstance(exc,RuntimeErrorLocal) else 'database' if isinstance(exc,sqlite3.Error) else phase_kind
        if kind in ('connection','model') and (job/'pause').exists():
            print(f'[{utc()}] Pause nach {kind}: {exc}',file=sys.stderr)
            write_json(job/'progress.json',dict(info,status='paused'));return 0
        return failure(job,info,exc,kind)
    return 0


def failure(job,info,exc,kind,worker_started=True):
    if isinstance(exc,RuntimeErrorLocal) or type(exc) is ValueError:error=str(exc)
    else:error={
        'database':'Der lokale Buchungsbestand konnte nicht gelesen oder verglichen werden. Bitte Datenbank prüfen.',
        'model':'Der lokale Modellaufruf ist fehlgeschlagen.',
        'storage':'Die KI-Ergebnisse konnten nicht gelesen oder gespeichert werden. Bitte Schreibrechte und freien Speicher prüfen.'
    }.get(kind,'Ollama konnte nicht lokal gestartet werden.')
    code={'storage':3,'database':4}.get(kind,1)
    message=f'[{utc()}] {info.get("phase","Vorbereitung")}: {kind} · {type(exc).__name__} {getattr(exc,"errno","")} · {error}'
    if worker_started:print(f'{message} (Exit-Code {code})',file=sys.stderr)
    else:
        try:
            with (job/'worker.log').open('a',encoding='utf-8') as log:print(f'{message} (Prüfprozess nicht gestartet)',file=log)
        except OSError:print(message,file=sys.stderr)
    try:write_json(job/'progress.json',dict(info,status='error',error=error,error_kind=kind))
    except OSError:pass  # The job exit code is a fallback if even progress.json cannot be written.
    return code


def worker(path, job, endpoint=None):
    with closing(sqlite3.connect(job.parent/'worker-lock.sqlite3',timeout=.1)) as lock:
        try:lock.execute('BEGIN EXCLUSIVE')
        except sqlite3.Error:
            write_json(job/'progress.json',dict(status='error',error='Eine andere lokale Prüfung läuft bereits.'));return 1
        def starting(state):write_json(job/'progress.json',dict(ollama=state,phase='Ollama wird gestartet',done=0,total=0))
        try:
            if endpoint:
                if endpoint not in ENDPOINTS:raise RuntimeErrorLocal('connection','Nicht zugelassener Ollama-Endpunkt.')
                return run(path,job,endpoint=endpoint)
            with runtime(job.parent.parent,lambda:(job/'pause').exists(),starting) as (endpoint,owned):
                return run(path,job,endpoint=endpoint,owned=owned)
        except InterruptedError:
            write_json(job/'progress.json',dict(status='paused'));return 0
        except RuntimeErrorLocal as exc:return failure(job,{},exc,exc.kind)
        except (OSError,ValueError,sqlite3.Error) as exc:return failure(job,{},exc,'storage')


if __name__=='__main__':sys.exit(worker(Path(sys.argv[1]),Path(sys.argv[2]),*sys.argv[3:]))
