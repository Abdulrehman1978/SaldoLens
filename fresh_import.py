"""Stage 1: independent, auditable CSV import for the fresh review ledger."""
import argparse
import csv
import hashlib
import io
import json
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from finance import DB as LEGACY_DB, ROOT, norm, parse
from booking_trash import supported
from datetime import datetime, timezone

FRESH_DIR = ROOT / '.finance-review'
FRESH_DB = FRESH_DIR / 'review.sqlite3'
APPLICATION_ID = 0x4B425231
SCHEMA = '''
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
    format TEXT, encoding TEXT NOT NULL, account TEXT, period_start TEXT, period_end TEXT,
    metadata_json TEXT NOT NULL, error TEXT
);
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL, value_day TEXT NOT NULL,
    cents INTEGER NOT NULL, party TEXT NOT NULL, memo TEXT NOT NULL, kind TEXT NOT NULL,
    peer TEXT NOT NULL, refs TEXT NOT NULL, fingerprint TEXT NOT NULL,
    import_status TEXT NOT NULL CHECK(import_status IN ('active','pending_duplicate'))
);
CREATE INDEX IF NOT EXISTS match_lookup ON bookings(account, day, cents);
CREATE TABLE IF NOT EXISTS source_rows (
    source_id INTEGER NOT NULL REFERENCES sources(id), line INTEGER NOT NULL,
    raw_json TEXT NOT NULL, outcome TEXT NOT NULL CHECK(outcome IN ('booking','overlap','suspect','error','blank')),
    booking_id INTEGER REFERENCES bookings(id), error TEXT,
    PRIMARY KEY(source_id,line)
);
CREATE TABLE IF NOT EXISTS duplicate_candidates (
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    candidate_id INTEGER NOT NULL REFERENCES bookings(id),
    exact_fingerprint INTEGER NOT NULL CHECK(exact_fingerprint IN (0,1)),
    PRIMARY KEY(booking_id,candidate_id)
);
CREATE TABLE IF NOT EXISTS review_decisions (
    id INTEGER PRIMARY KEY, booking_id INTEGER NOT NULL REFERENCES bookings(id),
    decision_json TEXT NOT NULL
);
'''


def open_ledger(path=FRESH_DB):
    if path != ':memory:':
        path = Path(path).resolve()
        if path == LEGACY_DB.resolve() or (path.exists() and LEGACY_DB.exists() and path.samefile(LEGACY_DB)):
            raise ValueError('Die bisherige Datenbank ist kein zulässiges Importziel.')
        # Never adopt an existing database without this application's identifier.
        if path.exists():
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as probe:
                if probe.execute('PRAGMA application_id').fetchone()[0] != APPLICATION_ID:
                    raise ValueError('Zieldatei ist kein Frischimport-Prüfbestand.')
        path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript(f'PRAGMA foreign_keys=ON; PRAGMA application_id={APPLICATION_ID};' + SCHEMA)
    return db


def encode_records(records):
    buffer = io.StringIO(newline='')
    csv.writer(buffer, delimiter=';').writerows(records)
    return buffer.getvalue().encode('utf-8-sig')


def inspect_csv(blob):
    encoding = 'utf-8-sig'
    try:
        text = blob.decode(encoding)
    except UnicodeDecodeError:
        encoding = 'cp1252'
        try:
            text = blob.decode(encoding)
        except UnicodeDecodeError:
            return encoding, [], None, [], 'Datei kann nicht dekodiert werden.'
    reader = csv.reader(io.StringIO(text, newline=''), delimiter=';', strict=True)
    records = []
    terminal_error = None
    while True:
        line = reader.line_num + 1
        try:
            records.append((line, next(reader)))
        except StopIteration:
            break
        except csv.Error:
            terminal_error = (line, text.splitlines(keepends=True)[line-1:], 'Ungültige CSV-Struktur; Rest nicht als Buchungen interpretierbar.')
            break
    header = next((i for i, (_, cells) in enumerate(records) if cells and cells[0] in ('Buchungsdatum','Buchungstag')), None)
    if header is None:
        return encoding, records, None, [], 'Buchungskopf nicht gefunden; Datei wurde nicht importiert.'
    meta = records[:header+1]
    prefix = [r for _, r in meta]
    try:
        account, start, end, _ = parse(encode_records(prefix))
    except (ValueError, csv.Error):
        return encoding, records, None, [], 'Exportformat, Konto oder Buchungskopf nicht unterstützt.'
    descriptor = ('modern' if prefix[-1][0]=='Buchungsdatum' else 'legacy', account, start, end)
    rows = []
    for line, cells in records[header+1:]:
        if not any(cells):
            rows.append((line,cells,None,None))
            continue
        try:
            _, _, _, [booking] = parse(encode_records([*prefix,cells]))
            rows.append((line,cells,booking,None))
        except (ValueError, csv.Error):
            rows.append((line,cells,None,'Nicht unterstützte Buchungszeile.'))
    if terminal_error:
        line, trailing, error = terminal_error
        rows.extend((line+i, [raw], None, error) for i, raw in enumerate(trailing))
    return encoding, meta, descriptor, rows, terminal_error[2] if terminal_error else None


def import_source(db, name, blob):
    digest = hashlib.sha256(blob).hexdigest()
    if db.execute('SELECT 1 FROM sources WHERE sha256=?', (digest,)).fetchone():
        return False
    encoding, metadata, descriptor, rows, error = inspect_csv(blob)
    format_name, account, start, end = descriptor or (None,None,None,None)
    with db:
        source = db.execute('INSERT INTO sources(sha256,name,format,encoding,account,period_start,period_end,metadata_json,error) VALUES (?,?,?,?,?,?,?,?,?)',
            (digest,name,format_name,encoding,account,start,end,json.dumps(metadata,ensure_ascii=False),error)).lastrowid
        trash=set()
        if supported(db):
            db.execute('INSERT INTO source_details VALUES (?,?,?)',(source,datetime.now(timezone.utc).isoformat(),blob))
            trash={r[0] for r in db.execute('SELECT booking_id FROM trashed_bookings')}
        previous = {}
        for r in db.execute('SELECT id,day,cents,fingerprint,import_status FROM bookings WHERE account=? ORDER BY id', (account,)):
            previous.setdefault((r['day'],r['cents']),[]).append(r)
        counts = Counter((b[0],b[2]) for _,_,b,_ in rows if b is not None)
        for line, cells, booking, issue in rows:
            booking_id = None
            if booking is None:
                outcome = 'error' if issue else 'blank'
            else:
                key = booking[0],booking[2]
                fingerprint = hashlib.sha256(json.dumps([norm(str(v)) for v in booking]).encode()).hexdigest()
                matches = previous.get(key,[])
                hidden=next((r for r in matches if r['id'] in trash and r['fingerprint']==fingerprint),None)
                if hidden:
                    outcome,booking_id='overlap',hidden['id']
                elif counts[key] == len(matches) == 1 and matches[0]['fingerprint'] == fingerprint and matches[0]['import_status']=='active':
                    outcome, booking_id = 'overlap', matches[0]['id']
                else:
                    outcome = 'suspect' if matches else 'booking'
                    status = 'pending_duplicate' if matches else 'active'
                    booking_id = db.execute('''INSERT INTO bookings(account,day,value_day,cents,party,memo,kind,peer,refs,fingerprint,import_status)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?)''', (account,*booking,fingerprint,status)).lastrowid
                    db.executemany('INSERT INTO duplicate_candidates VALUES (?,?,?)',
                        [(booking_id,r['id'],r['fingerprint']==fingerprint) for r in matches])
            db.execute('INSERT INTO source_rows VALUES (?,?,?,?,?,?)',
                (source,line,json.dumps(cells,ensure_ascii=False),outcome,booking_id,issue))
    return True


def summary(db):
    totals = {key:0 for key in ('booking','overlap','suspect','error','blank')}
    totals.update(dict(db.execute('SELECT outcome,COUNT(*) FROM source_rows GROUP BY outcome')))
    return dict(sources=db.execute('SELECT COUNT(*) FROM sources').fetchone()[0],
                source_warnings=db.execute('SELECT COUNT(*) FROM sources WHERE error IS NOT NULL').fetchone()[0],
                accounts=db.execute('SELECT COUNT(DISTINCT account) FROM bookings').fetchone()[0],
                rows=totals, reviewed=db.execute('SELECT COUNT(DISTINCT booking_id) FROM review_decisions').fetchone()[0])


def main():
    parser = argparse.ArgumentParser(description='Original-CSV in den unabhängigen Prüfbestand importieren.')
    parser.add_argument('directory', nargs='?', type=Path, default=ROOT)
    args = parser.parse_args()
    paths = sorted(args.directory.glob('*.csv'))
    if not paths:
        parser.error('Keine CSV-Dateien gefunden.')
    with closing(open_ledger()) as db:
        for path in paths:
            import_source(db,path.name,path.read_bytes())
        print(json.dumps(summary(db),ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
