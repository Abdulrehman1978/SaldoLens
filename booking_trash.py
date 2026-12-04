"""Reversible removal. Original rows, provenance and human events are never rewritten."""
from collections import defaultdict
from datetime import datetime, timezone

from ledger_transaction import ledger_transaction

SCHEMA=(
 "CREATE TABLE IF NOT EXISTS source_details(source_id INTEGER PRIMARY KEY REFERENCES sources(id), imported_at TEXT NOT NULL, csv BLOB NOT NULL)",
 "CREATE TABLE IF NOT EXISTS trash_actions(id INTEGER PRIMARY KEY, action TEXT NOT NULL CHECK(action IN ('trash','restore')), source_id INTEGER REFERENCES sources(id), created TEXT NOT NULL)",
 "CREATE TABLE IF NOT EXISTS trash_members(action_id INTEGER NOT NULL REFERENCES trash_actions(id), booking_id INTEGER NOT NULL REFERENCES bookings(id), PRIMARY KEY(action_id,booking_id))",
 "CREATE INDEX IF NOT EXISTS trash_member_booking ON trash_members(booking_id,action_id)",
 "CREATE VIEW IF NOT EXISTS trashed_bookings AS SELECT m.booking_id,a.id AS action_id,a.source_id,a.created FROM trash_members m JOIN trash_actions a ON a.id=m.action_id WHERE a.action='trash' AND NOT EXISTS (SELECT 1 FROM trash_members later WHERE later.booking_id=m.booking_id AND later.action_id>m.action_id)",
 "CREATE VIEW IF NOT EXISTS trashed_imports AS SELECT a.source_id,a.id AS action_id FROM trash_actions a WHERE a.source_id IS NOT NULL AND a.action='trash' AND NOT EXISTS (SELECT 1 FROM trash_actions later WHERE later.source_id=a.source_id AND later.id>a.id)",
 "CREATE VIEW IF NOT EXISTS active_bookings AS SELECT b.* FROM bookings b WHERE NOT EXISTS (SELECT 1 FROM trashed_bookings t WHERE t.booking_id=b.id)",
)


def supported(db):return db.execute('PRAGMA user_version').fetchone()[0]>=6

def active_table(db):return 'active_bookings' if supported(db) else 'bookings'

def coverage_rows(db):
    hidden="""AND NOT EXISTS (SELECT 1 FROM trashed_imports ti WHERE ti.source_id=s.id)
       AND NOT EXISTS (SELECT 1 FROM source_rows r JOIN trashed_bookings t ON t.booking_id=r.booking_id WHERE r.source_id=s.id)""" if supported(db) else ''
    return db.execute(f"""SELECT s.account,s.period_start,s.period_end FROM sources s WHERE s.error IS NULL AND NOT EXISTS
        (SELECT 1 FROM source_rows r WHERE r.source_id=s.id AND r.outcome='error') {hidden}""")


def account_labels(db):
    return {a:f'Girokonto {i+1}' for i,(a,) in enumerate(db.execute('SELECT DISTINCT account FROM bookings ORDER BY account'))}


def sources(db):
    labels=account_labels(db)
    sql="""SELECT s.id,s.name,s.account,d.imported_at,s.error,ti.action_id,
          SUM(CASE WHEN r.outcome IN ('booking','suspect') THEN 1 ELSE 0 END) AS added,
          SUM(CASE WHEN r.outcome='booking' THEN 1 ELSE 0 END) AS new,
          SUM(CASE WHEN r.outcome='overlap' THEN 1 ELSE 0 END) AS overlap,
          SUM(CASE WHEN r.outcome IN ('booking','suspect') AND t.booking_id IS NOT NULL THEN 1 ELSE 0 END) AS hidden,
          SUM(CASE WHEN r.outcome IN ('booking','suspect') AND t.action_id=ti.action_id THEN 1 ELSE 0 END) AS restorable,
          SUM(CASE WHEN r.outcome IN ('booking','suspect') AND t.booking_id IS NULL AND EXISTS
              (SELECT 1 FROM source_rows o WHERE o.booking_id=r.booking_id AND o.outcome='overlap') THEN 1 ELSE 0 END) AS shared
          FROM sources s LEFT JOIN source_details d ON d.source_id=s.id LEFT JOIN trashed_imports ti ON ti.source_id=s.id
          LEFT JOIN source_rows r ON r.source_id=s.id LEFT JOIN trashed_bookings t ON t.booking_id=r.booking_id GROUP BY s.id ORDER BY s.id DESC"""
    result=[]
    for r in db.execute(sql):
        x=dict(r);x['account']=labels.get(x['account'],'–'); result.append(x)
    return result


def state(db):
    labels=account_labels(db)
    rows=db.execute("""SELECT b.id,b.party,b.memo,b.day,b.cents,b.account,t.created,t.source_id,s.name AS source,
          (SELECT a.id FROM trash_members m JOIN trash_actions a ON a.id=m.action_id WHERE m.booking_id=b.id ORDER BY a.id DESC LIMIT 1) AS revision
          FROM trashed_bookings t JOIN bookings b ON b.id=t.booking_id
          LEFT JOIN source_rows r ON r.booking_id=b.id AND r.outcome IN ('booking','suspect')
          LEFT JOIN sources s ON s.id=r.source_id ORDER BY t.action_id DESC,b.id""")
    return dict(imports=sources(db),trash=[dict(r,account=labels.get(r['account'],'–')) for r in rows])


def move(db,data):
    from review_dashboard import dashboard
    from review_engine import scan
    action=data['action'];source=data.get('source');provided=data['ids']
    if action not in ('trash','restore') or not isinstance(provided,list) or any(type(i) is not int or i<=0 for i in provided) or len(set(provided))!=len(provided):
        raise ValueError('Ungültige Buchungsauswahl.')
    with ledger_transaction(db,immediate=True):
        if source is not None:
            if type(source) is not int or not db.execute('SELECT 1 FROM sources WHERE id=?',(source,)).fetchone():raise ValueError('Import nicht gefunden.')
            previous=db.execute('SELECT action_id FROM trashed_imports WHERE source_id=?',(source,)).fetchone()
            if action=='trash':
                if previous:raise ValueError('Dieser Import wurde bereits zurückgenommen.')
                actual=[i for (i,) in db.execute("""SELECT r.booking_id FROM source_rows r JOIN active_bookings b ON b.id=r.booking_id
                    WHERE r.source_id=? AND r.outcome IN ('booking','suspect')""",(source,))]
            else:
                if not previous:raise ValueError('Dieser Import liegt nicht im Papierkorb.')
                actual=[i for (i,) in db.execute('SELECT booking_id FROM trashed_bookings WHERE action_id=?',(previous[0],))]
            if sorted(actual)!=sorted(provided):raise ValueError('Die Auswahl des Imports hat sich geändert. Bitte erneut prüfen.')
        elif not provided:raise ValueError('Keine Buchungen ausgewählt.')
        ids=set(provided);versions=data.get('versions',{})
        if action=='restore':
            lookup=dict(db.execute('SELECT booking_id,action_id FROM trashed_bookings'))
            if any(i not in lookup or versions.get(str(i))!=lookup[i] for i in ids):raise ValueError('Papierkorb hat sich geändert. Bitte erneut auswählen.')
        else:
            v=dashboard(db,include_monthly=False);tx={t['id']:t for t in v['tx']}
            if any(i not in tx or versions.get(str(i))!=tx[i]['batch_version'] for i in ids):raise ValueError('Buchungen wurden geändert. Bitte neu auswählen.')
            blocked=defaultdict(set)
            for p in v['links']:
                if ids & {p['a'],p['b']}:
                    blocked[{'transfer':'interne Umbuchung','reversal':'Storno','refund':'Erstattung'}.get(p['kind'],'Verknüpfung')].update((p['a'],p['b']))
            for i in ids:
                if tx[i]['external_transfer']:blocked['bestätigtes externes Eigenkonto'].add(i)
            annotated=set(r[0] for r in db.execute('SELECT series_id FROM analysis_contract UNION SELECT series_id FROM analysis_series_kind'))
            for s in v['series']:
                if ids & set(s['ids']) and (s.get('manual') or annotated.intersection(s.get('aliases',[s['id']]))):blocked['festgelegte Zahlungsserie'].update(ids & set(s['ids']))
            for i, in db.execute('SELECT booking_id FROM manual_series_booking'):
                if i in ids:blocked['manuelle Zahlungsserie'].add(i)
            for a,b in db.execute('SELECT booking_id,candidate_id FROM duplicate_candidates'):
                if b in ids and a not in ids and tx.get(a,{}).get('status')=='pending':blocked['offener Dublettenfall'].update((a,b))
            if blocked:
                details='; '.join(f'{name}: '+', '.join(f'#{i}' for i in sorted(affected)) for name,affected in blocked.items())
                raise ValueError(f'Nicht entfernt – bitte zuerst im Finanzassistenten bzw. unter Zahlungen & Verträge klären: {details}.')
        event=db.execute('INSERT INTO trash_actions(action,source_id,created) VALUES (?,?,?)',(action,source,datetime.now(timezone.utc).isoformat())).lastrowid
        db.executemany('INSERT INTO trash_members VALUES (?,?)',[(event,i) for i in sorted(ids)])
        if ids:scan(db)
    return dict(changed=len(ids))


def import_members(db,source,action):
    if action not in ('trash','restore'):raise ValueError('Unbekannte Papierkorbaktion.')
    if action=='trash':
        ids=[r[0] for r in db.execute("SELECT r.booking_id FROM source_rows r JOIN active_bookings b ON b.id=r.booking_id WHERE r.source_id=? AND r.outcome IN ('booking','suspect')",(source,))]
        from review_dashboard import dashboard
        selected=set(ids); rows=[r for r in dashboard(db,include_monthly=False)['tx'] if r['id'] in selected]
        return [dict(id=r['id'],day=r['day'],party=r['party'],cents=r['cents'],revision=r['batch_version'],tax=r['tax_status']=='confirmed') for r in rows]
    return [r for r in state(db)['trash'] if r['source_id']==source]