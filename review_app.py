"""Finanzassistent routes integrated into the dashboard server."""
import hashlib
import json
import os
import secrets
import sqlite3
import tempfile
from pathlib import Path
from threading import Lock
from weakref import finalize
from urllib.parse import unquote, urlsplit
from contextlib import closing

from app import Handler
from finance import ROOT
from fresh_import import APPLICATION_ID, FRESH_DB, import_source, open_ledger, summary
from review_engine import apply, dataset, learning_preview, prepare, scan
from review_storage import copy_verified, daily_backup, migrate
from review_dashboard import change, dashboard

TOKEN = secrets.token_urlsafe(32)
ASSISTANT_LOCK=Lock()
ASSETS = {'/selection.js':('selection.js','text/javascript'),'/':('review.html','text/html'),'/review.js':('review.js','text/javascript'),'/style.css':('style.css','text/css'),'/review.css':('review.css','text/css')}


def existing_ledger(path,check_same_thread=True):
    db=sqlite3.connect(path.resolve().as_uri()+'?mode=rw',uri=True,check_same_thread=check_same_thread)
    try:
        if db.execute('PRAGMA application_id').fetchone()[0]!=APPLICATION_ID:
            raise sqlite3.DatabaseError('Kein gültiger Prüfbestand')
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return db
    except BaseException:
        db.close()
        raise


class ReviewHandler(Handler):
    def do_GET(self):
        if not self.allowed(): return
        if self.path in ASSETS:
            asset,mime=ASSETS[self.path]; self.send(200,(ROOT/'web'/asset).read_bytes(),mime+'; charset=utf-8')
        elif self.path=='/review/state':
            try:
                with closing(existing_ledger(self.server.db_path)) as db:
                    view=dataset(db)
                    effective={r['id']:r for r in dashboard(db)['tx']}
                    for r in view['rows']:
                        t=effective.get(r['id'])
                        if t: r.update(effective_category=t['category'],effective_tax=t['tax_group'],effective_tax_status=t['tax_status'])
                    self.json(dict(token=TOKEN,**view,imports=summary(db),learning=learning_preview(db,view)))
            except sqlite3.Error:
                self.json({'error':'Prüfbestand fehlt oder ist nicht lesbar. Keine leere Datenbank wurde angelegt.'},503)
        else: self.json({'error':'Nicht gefunden.'},404)

    def do_POST(self):
        if not self.allowed(): return
        if self.headers.get('X-Local-Token')!=TOKEN:
            self.json({'error':'Bitte Seite neu laden.'},403); return
        try:
            raw = self.read_body(25_000_000)
            result={'ok':True}
            with closing(existing_ledger(self.server.db_path)) as db:
                if self.path=='/review/action':
                    payload=json.loads(raw); apply(db,payload)
                    if payload['op'] in ('duplicate','undo','classify','learn-classify','relationship-review','learn-relationship','link-many','reject-credit','external-transfer','manual-transfer'): scan(db)
                elif self.path=='/review/scan': scan(db)
                elif self.path=='/review/import':
                    basename = unquote(self.headers.get('X-Import-Name', '')).replace('\\', '/').rsplit('/', 1)[-1]
                    name = ''.join(c for c in basename if c.isprintable()).strip()[:240] or 'Import.csv'
                    before=summary(db)['rows']
                    imported=import_source(db,name,raw)
                    digest = hashlib.sha256(raw).hexdigest()
                    source = db.execute('SELECT format,error FROM sources WHERE sha256=?', (digest,)).fetchone()
                    if source['format'] is None:
                        raise ValueError(f'{source["error"]} Bitte einen unterstützten DKB-Girokonto-CSV-Export wählen.')
                    if imported: scan(db)
                    counts=summary(db)['rows']
                    hidden=db.execute('''SELECT count(*) FROM source_rows r JOIN sources s ON s.id=r.source_id
                        JOIN trashed_bookings t ON t.booking_id=r.booking_id WHERE s.sha256=?''',(digest,)).fetchone()[0]
                    result=dict(added=counts['booking']-before['booking'],duplicates=counts['overlap']-before['overlap'],review=counts['suspect']-before['suspect'],known=not imported,trashed=hidden)
                elif self.path=='/api/action':
                    payload=json.loads(raw); result=change(db,payload) or result
                    if payload['op'] in ('categorize','rule','rule-delete','undo','external-transfer','manual-transfer','release-transfer') or payload['op']=='batch-apply' and payload['field'] in ('category','type'): scan(db)
                else:
                    self.json({'error':'Nicht gefunden.'},404); return
            self.json(result)
        except sqlite3.Error:
            self.json({'error':'Prüfbestand nicht verfügbar oder Schreibvorgang fehlgeschlagen.'},503)
        except (ValueError,KeyError,TypeError) as e:
            self.json({'error':str(e) if type(e) is ValueError else 'Ungültige Anfrage.'},400)


def bootstrap(path, directory):
    """Explicit fixture setup; never called by the application startup."""
    with closing(open_ledger(path)) as db:
        prepare(db)
        for csv in sorted(directory.glob('*.csv')):
            import_source(db,csv.name,csv.read_bytes())
        result=scan(db)
    migrate(path)
    return result


def create_empty_ledger(path):
    """Publish a complete empty database only if the destination is still free."""
    path = Path(path).absolute()
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        empty = Path(folder)
        staged = empty / path.name
        bootstrap(staged, empty)
        # Windows rename fails if the destination exists, including after a race.
        if os.name == 'nt':
            staged.rename(path)
        else:
            os.link(staged, path)


class IntegratedHandler(ReviewHandler):
    def assistant(self):
        from quality_assistant import AssistantSession
        with ASSISTANT_LOCK:
            if not hasattr(self.server,'assistant_session'):
                session=AssistantSession(self.server.db_path,existing_ledger(self.server.db_path,check_same_thread=False))
                self.server.assistant_session=session
                self.server.close_assistant=finalize(self.server,session.close)
            return self.server.assistant_session

    def runtime(self):
        from ollama_runtime import RuntimeControl
        with ASSISTANT_LOCK:
            if not hasattr(self.server,'ollama_control'):
                control=RuntimeControl(self.server.db_path.parent/'quality')
                self.server.ollama_control=control
                self.server.close_ollama=finalize(self.server,control.close)
            return self.server.ollama_control

    def do_GET(self):
        from urllib.parse import parse_qs
        try:
            url = urlsplit(self.path)
        except ValueError:
            return self.json({'error': 'Ungültiger Anfragepfad.'}, 400)
        self.path = url.path
        if self.path in ('/api/state','/api/backup','/api/trash','/quality/state','/quality/progress','/quality/models','/quality/ollama'):
            if not self.allowed(): return
            try:
                if self.path=='/quality/models':
                    from quality_models import models
                    self.json(models())
                elif self.path in ('/quality/progress','/quality/ollama'):
                    from quality_assistant import job_status
                    job=job_status(self.server.db_path)
                    self.json(dict(token=TOKEN,job=job,ollama=self.runtime().status(job)))
                elif self.path=='/quality/state':
                    self.json(dict(token=TOKEN,**self.assistant().state(parse_qs(url.query).get('mode',['second'])[0])))
                elif self.path=='/api/trash':
                    from booking_trash import state, import_members
                    args=parse_qs(url.query)
                    with closing(existing_ledger(self.server.db_path)) as db:
                        db.execute('BEGIN')
                        if 'source' in args:self.json(dict(rows=import_members(db,int(args['source'][0]),args.get('action',['trash'])[0])))
                        else:self.json(state(db))
                elif self.path=='/api/state':
                    with closing(existing_ledger(self.server.db_path)) as db: self.json(dict(token=TOKEN,**dashboard(db)))
                else:
                    with tempfile.TemporaryDirectory() as directory:
                        path=copy_verified(self.server.db_path,Path(directory)/'download.sqlite3')
                        self.send(200,path.read_bytes(),'application/octet-stream','saldolens-pruefbestand.sqlite3')
            except (sqlite3.Error,OSError,ValueError):
                self.json({'error':'Prüfbestand fehlt oder ist nicht lesbar.'},503)
        elif self.path in ('/assistant','/assistant/'):
            if self.allowed(): self.send(200,(ROOT/'web'/'review.html').read_bytes(),'text/html; charset=utf-8')
        elif self.path.startswith('/review/') or self.path in ('/review.js','/review.css'):
            super().do_GET()
        else: Handler.do_GET(self)

    def do_POST(self):
        if self.path in ('/api/trash','/quality/job','/quality/decision','/quality/ollama/start'):
            if not self.allowed():return
            if self.headers.get('X-Local-Token')!=TOKEN:return self.json({'error':'Bitte Seite neu laden.'},403)
            try:
                from quality_assistant import job_command
                payload = json.loads(self.read_body(2_000_000 if self.path == '/api/trash' else 50_000))
                if self.path=='/api/trash':
                    from booking_trash import move
                    with closing(existing_ledger(self.server.db_path)) as db:result=move(db,payload)
                elif self.path=='/quality/ollama/start':
                    if payload!={}:raise ValueError('Der lokale Start nimmt keine Parameter an.')
                    self.runtime().start();result={'ok':True}
                elif self.path=='/quality/job':
                    from quality_worker import MODEL
                    job_command(self.server.db_path,payload['op'],payload.get('model',MODEL),payload.get('scope','second'),control=self.runtime());result={'ok':True}
                else:
                    result=self.assistant().save(payload)
                self.json(result)
            except (OSError,sqlite3.Error,ValueError,KeyError,TypeError) as exc:
                from ollama_runtime import RuntimeErrorLocal
                error=str(exc) if type(exc) is ValueError or isinstance(exc,RuntimeErrorLocal) else 'Aktion konnte nicht gespeichert oder gestartet werden.'
                self.json({'error':error},400)
            return
        if self.path=='/quality/keep':
            if not self.allowed():return
            if self.headers.get('X-Local-Token')!=TOKEN:return self.json({'error':'Bitte Seite neu laden.'},403)
            try:
                from quality_review import record_keep
                record_keep(self.server.db_path, json.loads(self.read_body(100_000)))
                self.json({'ok':True})
            except (OSError,sqlite3.Error,ValueError,KeyError,TypeError) as exc:self.json({'error':str(exc) if type(exc) is ValueError else 'Aktion nicht verfügbar.'},400)
            return
        if self.path=='/api/import': self.path='/review/import'
        super().do_POST()


def initialize(path=FRESH_DB):
    archived=migrate(path)
    daily_backup(path)
    return archived


if __name__=='__main__':
    raise SystemExit('Bitte das gemeinsame Dashboard mit python app.py starten.')
