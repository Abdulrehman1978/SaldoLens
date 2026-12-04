"""Local ledger and bank CSV import. Amounts are stored as integer cents."""
import csv
import hashlib
import io
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB = ROOT / '.finance' / 'ledger.sqlite3'
CATEGORIES = {
    'Einkommen / Gehalt': r'gehalt|lohnabrechnung|salary',
    'Einkommen / Leistungen': r'familienkasse|kindergeld',
    'Wohnen / Miete': r'\bmiete\b|kaltmiete|warmmiete',
    'Wohnen / Energie & Wasser': r'stadtwerke|stromabschlag|wasserverband',
    'Alltag / Lebensmittel': r'\b(aldi|lidl|rewe|edeka|netto marken|kaufland|penny|tegut|denn.s)\b',
    'Alltag / Drogerie': r'rossmann|dm-drogerie|mueller drogerie',
    'Freizeit / Gastronomie': r'restaurant|lieferando|burger king|mcdonald',
    'Freizeit / Abos': r'netflix|spotify|disney.plus',
    'Freizeit / Reisen': r'booking\.com|\bairbnb\b|\blufthansa\b',
    'Familie / Kinderbetreuung': r'kindergarten|kita.beitrag|kinderbetreuung',
    'Mobilität / Verkehr': r'deutsche bahn|\bdb vertrieb\b|deutschlandticket|bahncard',
    'Mobilität / Tanken': r'\b(aral|shell|jet tankstelle|totalenergies|tankstelle)\b',
    'Gesundheit': r'apotheke|zahnarzt|physiotherapie',
    'Versicherungen': r'versicherungsbeitrag|versicherung|\ballianz\b|\bhuk\b',
    'Kommunikation': r'telekom|vodafone|telefonica|\b1&1\b',
    'Shopping': r'zalando|ikea|mediamarkt',
    'Finanzen / Sparen & Anlage': r'sparplan|\btagesgeld\b|depot',
    'Finanzen / Gebühren': r'kontof.hrungs|entgeltabrechnung',
    'Finanzen / Bargeld': r'geldauszahlung|bargeldauszahlung|geldautomat',
    'Finanzen / Kreditkarte': r'kreditkartenabrechnung|kartenabrechnung',
    'Abgaben & Steuern': r'kfz.steuer|grundsteuer|rundfunkbeitrag',
    'Spenden': r'\bspende\b|spendenbeitrag',
}
TAX = ['Spenden', 'Gesundheit', 'Versicherungen / Vorsorge', 'Haushaltsnahe Dienstleistungen', 'Handwerkerleistungen', 'Werbungskosten', 'Kinderbetreuung', 'Sonstiges']


def connect(path=DB):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript('''
    CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY, label TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS imports(hash TEXT PRIMARY KEY, account TEXT, start TEXT, end TEXT, count INT);
    CREATE TABLE IF NOT EXISTS categories(name TEXT PRIMARY KEY);
    CREATE TABLE IF NOT EXISTS rules(id INTEGER PRIMARY KEY, query TEXT NOT NULL, category TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS tx(id INTEGER PRIMARY KEY, account TEXT NOT NULL, day TEXT NOT NULL,
      value_day TEXT, cents INT NOT NULL, party TEXT, memo TEXT, kind TEXT, peer TEXT, refs TEXT,
      fingerprint TEXT, source TEXT, status TEXT DEFAULT 'active', category TEXT, manual INT DEFAULT 0,
      tax_group TEXT, tax_cents INT, tax_note TEXT, tax_status TEXT);
    CREATE INDEX IF NOT EXISTS tx_match ON tx(account, day, cents);
    CREATE TABLE IF NOT EXISTS links(a INT, b INT, kind TEXT, PRIMARY KEY(a,b,kind));
    ''')
    if not db.execute('SELECT 1 FROM categories LIMIT 1').fetchone():
        db.executemany('INSERT INTO categories VALUES (?)', [(c,) for c in CATEGORIES])
        db.commit()
    return db


def day(text):
    return datetime.strptime(text.strip(), '%d.%m.%Y' if len(text.strip()) == 10 else '%d.%m.%y').date().isoformat()


def norm(text):
    return ' '.join(text.casefold().split())


def parse(blob):
    try:
        text = blob.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = blob.decode('cp1252')
    rows = list(csv.reader(io.StringIO(text), delimiter=';', strict=True))
    if not rows or len(rows[0]) < 2:
        raise ValueError('Kein unterstützter Kontoexport.')
    modern = rows[0][0] == 'Girokonto'
    legacy = rows[0][0] == 'Kontonummer:'
    if not modern and not legacy:
        raise ValueError('Kein unterstützter Kontoexport.')
    account = re.sub(r'\s+', '', rows[0][1].split('/', 1)[0]).upper()
    if not re.fullmatch(r'DE\d{20}|\d{1,10}', account):
        raise ValueError('Kontokennung nicht erkannt.')
    account = account[-18:] if account.startswith('DE') else account.zfill(10)
    header = next((i for i, r in enumerate(rows) if r and r[0] == ('Buchungsdatum' if modern else 'Buchungstag')), None)
    if header is None or len(rows[header]) < 11 or rows[header][8 if modern else 7] != ('Betrag (€)' if modern else 'Betrag (EUR)'):
        raise ValueError('Buchungsspalten oder EUR-Währung nicht erkannt.')
    period = []
    for r in rows[1:header]:
        if len(r) > 1 and r[0].strip() in ('Zeitraum:', 'Von:', 'Bis:'):
            period.extend(day(d) for d in re.findall(r'\b\d{2}\.\d{2}\.\d{4}\b', r[1]))
    start, end = period if len(period) == 2 and period[0] <= period[1] else (None, None)
    result = []
    for index, r in enumerate(rows[header+1:], header+2):
        if not any(r):
            continue
        try:
            if len(r) < (12 if modern else 11) or (modern and r[2] != 'Gebucht'):
                raise ValueError()
            v = r[8 if modern else 7].strip()
            if not re.fullmatch(r'[+-]?(?:\d+|\d{1,3}(?:\.\d{3})+)(?:,\d{1,2})?', v):
                raise ValueError()
            cents = int(Decimal(v.replace('.', '').replace(',', '.')) * 100)
            party = (r[3] if cents > 0 else r[4]) if modern else r[3]
            peer = re.sub(r'\s+', '', r[7 if modern else 5]).upper()
            if re.fullmatch(r'DE\d{20}', peer):
                peer = peer[-18:]
            elif legacy and re.fullmatch(r'\d{1,10}', peer) and re.fullmatch(r'\d{8}', r[6].strip()):
                peer = r[6].strip() + peer.zfill(10)
            else:
                peer = 'other:' + peer if peer else ''
            refs = ' / '.join(x.strip() for x in r[9:12] if x.strip()) if modern else ' / '.join(x.strip() for x in r[8:11] if x.strip())
            result.append((day(r[0]), day(r[1]) if r[1] else '', cents, party.strip(), r[5 if modern else 4].strip(), r[6 if modern else 2].strip(), peer, refs))
        except (ValueError, IndexError):
            raise ValueError(f'Nicht unterstützte Buchungszeile {index}. Datei wurde nicht importiert.') from None
    return account, start, end, result


def classify(db, cents, party, memo, kind):
    text = norm(f'{party} {memo} {kind}')
    category = next((r['category'] for r in db.execute('SELECT * FROM rules ORDER BY id DESC') if r['query'] in text), None)
    available = {r[0] for r in db.execute('SELECT name FROM categories')}
    if not category:
        category = next((c for c, regex in CATEGORIES.items() if c in available and (cents > 0) == c.startswith('Einkommen') and re.search(regex, text)), None)
    tax = None
    if cents < 0:
        for group, regex in [('Spenden', r'\bspende\b|spendenbeitrag'), ('Gesundheit', CATEGORIES['Gesundheit']), ('Versicherungen / Vorsorge', CATEGORIES['Versicherungen']), ('Kinderbetreuung', r'kindergarten|kita.beitrag|kinderbetreuung'), ('Handwerkerleistungen', r'schornsteinfeger|bezirksschornsteinfeger')]:
            if re.search(regex, text):
                tax = group
                break
    return category, tax


def import_csv(db, blob):
    source = hashlib.sha256(blob).hexdigest()
    if db.execute('SELECT 1 FROM imports WHERE hash=?', (source,)).fetchone():
        return dict(added=0, duplicates=0, review=0, known=True)
    account, start, end, rows = parse(blob)
    if not db.execute('SELECT 1 FROM accounts WHERE id=?', (account,)).fetchone():
        count = db.execute('SELECT COUNT(*) FROM accounts').fetchone()[0]
        if count >= 2:
            raise ValueError('Der Export gehört nicht zu einem der beiden Girokonten.')
        db.execute('INSERT INTO accounts VALUES (?,?)', (account, f'Girokonto {count+1}'))
    previous = defaultdict(list)
    for r in db.execute("SELECT * FROM tx WHERE account=? AND status!='discarded'", (account,)):
        previous[r['day'], r['cents']].append(r)
    keys = Counter((r[0], r[2]) for r in rows)
    added = duplicates = review = 0
    for row in rows:
        booking, value, cents, party, memo, kind, peer, refs = row
        fingerprint = hashlib.sha256(json.dumps([norm(str(v)) for v in row]).encode()).hexdigest()
        matches = previous[booking, cents]
        if keys[booking, cents] == 1 and len(matches) == 1 and matches[0]['fingerprint'] == fingerprint and matches[0]['status'] == 'active':
            duplicates += 1
            continue
        status = 'pending' if matches else 'active'
        category, tax = classify(db, cents, party, memo, kind)
        db.execute('''INSERT INTO tx(account,day,value_day,cents,party,memo,kind,peer,refs,fingerprint,source,status,category,tax_group,tax_cents,tax_status)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''', (account, *row, fingerprint, source, status, category, tax, abs(cents) if tax else None, 'suggested' if tax else None))
        added += status == 'active'
        review += status == 'pending'
    db.execute('INSERT INTO imports VALUES (?,?,?,?,?)', (source, account, start, end, len(rows)))
    return dict(added=added, duplicates=duplicates, review=review, known=False)


def link_candidates(db):
    rows = list(db.execute("SELECT * FROM tx WHERE status='active'"))
    links = list(db.execute('SELECT * FROM links'))
    used = {i for r in links if r['kind'] in ('transfer', 'refund') for i in (r['a'], r['b'])}
    blocked = {(r['a'], r['b'], r['kind']) for r in links}
    pos, merchants = defaultdict(list), defaultdict(list)
    for r in rows:
        if r['cents'] > 0 and r['id'] not in used:
            pos[r['cents']].append(r)
        if r['cents'] < 0 and r['party'] and r['id'] not in used:
            merchants[r['account'], norm(r['party'])].append(r)
    transfers, refunds = [], []
    def pair(a, b):
        return tuple(sorted((a['id'], b['id'])))
    by_id = {r['id']: r for r in rows}
    patterns = Counter()
    for link in links:
        if link['kind'] != 'transfer' or link['a'] not in by_id or link['b'] not in by_id:
            continue
        a, b = by_id[link['a']], by_id[link['b']]
        out, incoming = (a,b) if a['cents'] < 0 else (b,a)
        if out['memo']:
            patterns[out['account'], incoming['account'], norm(out['party']), norm(out['memo']), out['cents']] += 1
    for r in rows:
        if r['id'] in used or r['cents'] >= 0:
            continue
        for s in pos[-r['cents']]:
            gap = abs((date.fromisoformat(r['day']) - date.fromisoformat(s['day'])).days)
            history = patterns[r['account'], s['account'], norm(r['party']), norm(r['memo']), r['cents']]
            if r['account'] == s['account'] or gap > (7 if history >= 2 else 3):
                continue
            a, b = pair(r, s)
            if (a,b,'no-transfer') not in blocked:
                transfers.append(dict(a=a,b=b,strong=gap<=3 and r['peer'] == s['account'] and s['peer'] == r['account'],gap=gap,history=history))
    for r in rows:
        if r['id'] in used or r['cents'] <= 0:
            continue
        hint = re.search(r'erstattung|r.ckzahlung|retoure|refund|r.ckbuchung', norm(r['memo']+' '+r['kind']))
        for s in merchants[r['account'], norm(r['party'])]:
            age = (date.fromisoformat(r['day']) - date.fromisoformat(s['day'])).days
            if 0 <= age <= 120 and (r['cents'] == -s['cents'] or (hint and r['cents'] < -s['cents'])):
                a,b = pair(r,s)
                if (a,b,'no-refund') not in blocked:
                    refunds.append(dict(a=a,b=b,strong=False))
    return sorted(transfers, key=lambda p: (-p['history'],p['gap'],p['a'])), refunds


def auto_transfers(db):
    transfers, _ = link_candidates(db)
    strong = Counter(i for r in transfers if r['strong'] for i in (r['a'],r['b']))
    db.executemany("INSERT INTO links VALUES (?,?,'transfer')", [(r['a'],r['b']) for r in transfers if r['strong'] and strong[r['a']] == strong[r['b']] == 1])


def transfer_series(db, transfers):
    rows = {r['id']: r for r in db.execute("SELECT * FROM tx WHERE status='active'")}
    frequency = Counter(i for p in transfers for i in (p['a'], p['b']))
    grouped = defaultdict(list)
    for p in transfers:
        if any(frequency[p[k]] != 1 for k in ('a', 'b')):
            continue
        a, b = rows[p['a']], rows[p['b']]
        out, incoming = (a, b) if a['cents'] < 0 else (b, a)
        memo = norm(out['memo'])
        if memo:
            grouped[out['account'], incoming['account'], norm(out['party']), memo].append(p)
    return sorted((g for g in grouped.values() if len(g) >= 2), key=lambda g: (-len(g),g[0]['a']))


def category_groups(db):
    groups = defaultdict(list)
    for r in db.execute('''SELECT t.id,t.party,t.cents FROM tx t WHERE t.status='active' AND t.manual=0 AND t.cents!=0
        AND NOT EXISTS (SELECT 1 FROM links l WHERE (l.kind='transfer' OR (l.kind='refund' AND t.cents>0)) AND t.id IN (l.a,l.b))
        ORDER BY t.day DESC,t.id DESC'''):
        if r['party']:
            groups[norm(r['party']), 1 if r['cents']>0 else -1].append(r['id'])
    return [dict(party=p,sign=s,ids=ids) for (p,s),ids in sorted(groups.items(), key=lambda item: (-len(item[1]),item[0])) if len(ids)>=2]


def category_suggestions(rows, links):
    ignored = {i for p in links if p['kind'] in ('transfer','refund') for i in (p['a'],p['b'])}
    labels = defaultdict(Counter)
    groups = defaultdict(list)
    for t in rows:
        if t['id'] in ignored or t['status'] != 'active' or not t['party'] or not t['cents']:
            continue
        key = norm(t['party']), 1 if t['cents']>0 else -1
        if t['manual']:
            labels[key][t['category']] += 1
        else:
            groups[key].append(t)
    result = []
    for key, candidates in groups.items():
        counts = labels[key]
        if len(counts) != 1:
            continue
        category, n = next(iter(counts.items()))
        if not category or n < 2:
            continue
        ids = [t['id'] for t in candidates if t['category'] != category]
        if ids:
            result.append(dict(ids=ids, category=category, examples=n, party=candidates[0]['party']))
    return sorted(result,key=lambda g: (-len(g['ids']),-g['examples'],g['ids'][0]))


def snapshot(db):
    transfers, refunds = link_candidates(db)
    accounts = list(db.execute('SELECT * FROM accounts ORDER BY label'))
    ids = {r['id']: r['label'] for r in accounts}
    tx = [dict(r) for r in db.execute('''SELECT id,account,day,value_day,cents,party,memo,kind,refs,status,category,manual,tax_group,tax_cents,tax_note,tax_status
        FROM tx WHERE status!='discarded' ORDER BY day DESC,id DESC''')]
    periods = [dict(r) for r in db.execute('SELECT account,start,end,count FROM imports ORDER BY start')]
    for r in tx + periods:
        r['account'] = ids[r['account']]
    links = [dict(r) for r in db.execute("SELECT * FROM links WHERE kind IN ('transfer','refund')")]
    return dict(accounts=list(ids.values()), tx=tx, periods=periods, links=links, transfers=transfers, refunds=refunds, suggestions=category_suggestions(tx, links),
                transfer_series=transfer_series(db, transfers), category_groups=category_groups(db), categories=[r[0] for r in db.execute('SELECT name FROM categories ORDER BY name')], tax=TAX,
                rules=[dict(r) for r in db.execute('SELECT * FROM rules ORDER BY id DESC')])


def action(db, d):
    op = d['op']
    if op == 'category-add':
        name = d['name'].strip()
        if not name or len(name) > 100:
            raise ValueError('Ungültiger Kategoriename.')
        db.execute('INSERT OR IGNORE INTO categories VALUES (?)', (name,))
        return
    if op == 'rule-delete':
        db.execute('DELETE FROM rules WHERE id=?', (int(d['id']),))
        return
    if op == 'rule':
        query, category = norm(d['query']), d['category']
        if len(query) < 3 or not db.execute('SELECT 1 FROM categories WHERE name=?', (category,)).fetchone():
            raise ValueError('Regel braucht mindestens drei Suchzeichen und eine Kategorie.')
        db.execute('INSERT INTO rules(query,category) VALUES (?,?)', (query,category))
        if d.get('retro'):
            db.executemany('UPDATE tx SET category=? WHERE id=?', [(category,r['id']) for r in db.execute("SELECT * FROM tx WHERE manual=0 AND status='active'") if query in norm(f"{r['party']} {r['memo']} {r['kind']}")])
        return
    if op == 'category-suggestion':
        ids = {int(i) for i in d['selected']}
        group = next((g for g in snapshot(db)['suggestions'] if g['category']==d['category'] and ids and ids <= set(g['ids'])), None)
        if not group:
            raise ValueError('Der Vorschlag hat sich geändert. Bitte neu laden.')
        db.executemany('UPDATE tx SET category=?,manual=1 WHERE id=?', [(group['category'],i) for i in sorted(ids)])
        return
    if op == 'transfer-series':
        transfers, _ = link_candidates(db)
        requested = {tuple(sorted((int(p['a']), int(p['b'])))) for p in d['pairs']}
        group = next((g for g in transfer_series(db, transfers) if {(p['a'],p['b']) for p in g} == requested), None)
        if group is None:
            raise ValueError('Die Umbuchungsserie hat sich geändert. Bitte neu laden.')
        selected = {tuple(sorted((int(p['a']), int(p['b'])))) for p in d.get('selected', d['pairs'])}
        if not selected or not selected <= requested:
            raise ValueError('Bitte mindestens ein Paar aus dieser Serie auswählen.')
        db.executemany("INSERT INTO links VALUES (?,?,'transfer')", sorted(selected))
        return
    if op == 'category-group':
        category = d['category']
        if not db.execute('SELECT 1 FROM categories WHERE name=?', (category,)).fetchone():
            raise ValueError('Kategorie nicht vorhanden.')
        party, sign = norm(d['party']), int(d['sign'])
        if not party or sign not in (-1,1):
            raise ValueError('Ungültige Händlergruppe.')
        rows = next((g['ids'] for g in category_groups(db) if (g['party'],g['sign']) == (party,sign)), [])
        if not rows or set(rows) != {int(i) for i in d['ids']}:
            raise ValueError('Die Gruppe hat sich geändert. Bitte neu laden.')
        selected = {int(i) for i in d.get('selected', d['ids'])}
        if not selected or not selected <= set(rows):
            raise ValueError('Bitte mindestens eine Buchung aus dieser Gruppe auswählen.')
        db.executemany('UPDATE tx SET category=?,manual=1 WHERE id=?', [(category,i) for i in sorted(selected)])
        return
    i = int(d['id'])
    row = db.execute('SELECT * FROM tx WHERE id=?', (i,)).fetchone()
    if not row or row['status'] == 'discarded':
        raise ValueError('Buchung nicht vorhanden.')
    if op == 'duplicate' and row['status'] == 'pending':
        db.execute('UPDATE tx SET status=? WHERE id=?', ('active' if d['keep'] else 'discarded',i))
    elif op == 'categorize':
        c = d.get('category') or None
        if c and not db.execute('SELECT 1 FROM categories WHERE name=?', (c,)).fetchone():
            raise ValueError('Kategorie nicht vorhanden.')
        db.execute('UPDATE tx SET category=?,manual=1 WHERE id=?', (c,i))
    elif op == 'tax':
        status = d['status']
        if status == 'none':
            db.execute('UPDATE tx SET tax_status=NULL,tax_group=NULL,tax_cents=NULL,tax_note=NULL WHERE id=?', (i,))
            return
        amount, group = int(d['cents']), d['group']
        if status not in ('confirmed','suggested') or group not in TAX or not 0 < amount <= abs(row['cents']):
            raise ValueError('Steuerbetrag oder Steuergruppe ungültig.')
        db.execute('UPDATE tx SET tax_status=?,tax_group=?,tax_cents=?,tax_note=? WHERE id=?', (status,group,amount,d['note'][:1000],i))
    elif op in ('transfer','refund','no-transfer','no-refund','unlink'):
        j = int(d['other'])
        a,b = sorted((i,j))
        if op == 'unlink':
            kind = d['kind']
            if kind not in ('transfer','refund'):
                raise ValueError('Ungültige Verknüpfung.')
            db.execute('DELETE FROM links WHERE a=? AND b=? AND kind=?', (a,b,kind))
            db.execute('INSERT OR IGNORE INTO links VALUES (?,?,?)', (a,b,'no-'+kind))
            return
        other = db.execute('SELECT * FROM tx WHERE id=?', (j,)).fetchone()
        if not other or other['status'] != 'active' or row['status'] != 'active' or i == j:
            raise ValueError('Zwei aktive Buchungen erforderlich.')
        if not op.startswith('no-'):
            if db.execute("SELECT 1 FROM links WHERE kind IN ('transfer','refund') AND (a IN (?,?) OR b IN (?,?))", (a,b,a,b)).fetchone():
                raise ValueError('Eine Buchung ist bereits verknüpft.')
            if row['cents'] * other['cents'] >= 0:
                raise ValueError('Beträge müssen entgegengesetzte Vorzeichen haben.')
            if op == 'transfer' and (row['account'] == other['account'] or row['cents'] != -other['cents']):
                raise ValueError('Umbuchungen brauchen zwei Konten und einen identischen Gegenbetrag.')
            if op == 'refund' and row['cents'] + other['cents'] > 0:
                raise ValueError('Erstattung darf die Originalausgabe nicht übersteigen.')
        db.execute('INSERT OR IGNORE INTO links VALUES (?,?,?)', (a,b,op))
    else:
        raise ValueError('Aktion nicht verfügbar.')
