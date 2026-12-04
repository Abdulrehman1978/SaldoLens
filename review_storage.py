"""Integrity, versioning and consistent SQLite snapshots of the existing review store."""
import argparse
import os
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from fresh_import import APPLICATION_ID, FRESH_DB

VERSION = 6
from booking_trash import SCHEMA as TRASH_SCHEMA
DAILY = 86400
KEEP = 14
REQUIRED = {'bookings','sources','source_rows','proposals','relationships','review_actions','analysis_meta','extra_categories','duplicate_candidates','review_decisions'}


def check(path):
    path=Path(path).resolve()
    if not path.is_file():
        raise ValueError(f'Prüfbestand fehlt: {path}. Sicherung wiederherstellen; es wird kein leerer Bestand angelegt.')
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        if db.execute('PRAGMA application_id').fetchone()[0]!=APPLICATION_ID:
            raise ValueError('Datei ist kein gültiger Prüfbestand.')
        if db.execute('PRAGMA integrity_check').fetchall()!=[('ok',)] or db.execute('PRAGMA foreign_key_check').fetchone():
            raise ValueError('Integritätsprüfung des Prüfbestands fehlgeschlagen.')
        if not REQUIRED <= {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}:
            raise ValueError('Prüfbestand ist unvollständig.')
        version=db.execute('PRAGMA user_version').fetchone()[0]
        if version>VERSION: raise ValueError('Prüfbestand stammt aus einer neueren Programmversion.')
        return version


def copy_verified(source,target):
    source,target=Path(source).resolve(),Path(target).resolve()
    check(source)
    target.parent.mkdir(parents=True,exist_ok=True)
    # Exclusive creation prevents overwriting even if another process races us.
    fd=os.open(target,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600); os.close(fd)
    try:
        with closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as src, closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
            dst.execute('PRAGMA journal_mode=DELETE')
        check(target)
        with target.open('rb+') as handle: os.fsync(handle.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return target


def snapshot(path, kind):
    path=Path(path)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S-%f')
    target=path.parent/'backups'/f'review-{kind}-{stamp}.sqlite3'
    temporary=copy_verified(path,target.with_suffix('.partial'))
    temporary.replace(target)
    return target


def migrate(path=FRESH_DB):
    path=Path(path).resolve()
    if check(path)==VERSION: return None
    backup=snapshot(path,'migration')
    # Verify an actual restore, not just the archive, before touching the original.
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        copy_verified(backup,Path(folder)/'restore.sqlite3')
    with closing(sqlite3.connect(path.as_uri()+'?mode=rw',uri=True)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        # Versions 1–2 keep all existing event and booking rows unchanged.
        db.execute('''CREATE TABLE IF NOT EXISTS user_category_rules (
            id INTEGER PRIMARY KEY, query TEXT NOT NULL, category TEXT NOT NULL, first_booking INTEGER NOT NULL)''')
        db.execute('CREATE TABLE IF NOT EXISTS analysis_cost (booking_id INTEGER PRIMARY KEY REFERENCES bookings(id), value TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS analysis_contract (series_id TEXT PRIMARY KEY, status TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS analysis_series_kind (series_id TEXT PRIMARY KEY, kind TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS manual_series (id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, cadence TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS manual_series_booking (booking_id INTEGER PRIMARY KEY REFERENCES bookings(id), series_id TEXT NOT NULL REFERENCES manual_series(id))')
        for statement in TRASH_SCHEMA:db.execute(statement)
        db.execute(f'PRAGMA user_version={VERSION}')
    return backup


def daily_backup(path=FRESH_DB):
    folder=Path(path).parent/'backups'
    files=sorted(folder.glob('review-auto-*.sqlite3'),reverse=True)
    if not files or time.time()-files[0].stat().st_mtime>=DAILY:
        files.insert(0,snapshot(path,'auto'))
    for expired in files[KEEP:]: expired.unlink()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='Review-Sicherung in eine neue Datei wiederherstellen (kein Überschreiben).')
    parser.add_argument('backup',type=Path); parser.add_argument('target',type=Path); args=parser.parse_args()
    print(copy_verified(args.backup,args.target))
