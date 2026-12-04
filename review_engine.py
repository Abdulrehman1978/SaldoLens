"""Fresh-ledger scan and atomic, reversible review decisions."""
import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

from finance import norm
from ledger_transaction import ledger_transaction
from booking_trash import active_table, account_labels

TAXONOMY = {
    'Einnahmen': ['Gehalt','Leistungen','Kapital','Verkauf & Geschenke','Steuererstattung','Sonstige'],
    'Wohnen': ['Miete','Nebenkosten','Energie & Wasser','Instandhaltung'],
    'Alltag': ['Lebensmittel','Drogerie','Haushalt','Kleidung','Shopping'],
    'Mobilität': ['Verkehr','Tanken','Fahrzeug & Parken'],
    'Gesundheit': ['Apotheke & Behandlung'], 'Familie & Bildung': ['Kinderbetreuung','Bildung'],
    'Versicherungen': ['Beiträge'], 'Kommunikation': ['Internet & Mobilfunk'],
    'Freizeit': ['Gastronomie','Abos','Reisen','Sport & Kultur'],
    'Finanzen': ['Sparen & Anlage','Gebühren','Bargeld','Kredit & Kreditkarte','Abgaben'],
    'Sonstiges': ['Spenden','Geschenke','Übrige'],
}
def category_fits(category, cents):
    return not category or bool(cents) and category.startswith('Einnahmen / ') == (cents > 0)


CATS = [f'{a} / {b}' for a, subs in TAXONOMY.items() for b in subs]
RULES = [(c,re.compile(p)) for c,p in [
    ('Einnahmen / Gehalt',r'gehalt|lohnabrechnung|\bsalary\b'),('Einnahmen / Leistungen',r'familienkasse|kindergeld|rentenzahlung'),
    ('Wohnen / Miete',r'\bmiete\b|kaltmiete|warmmiete'),('Wohnen / Energie & Wasser',r'stadtwerke|stromabschlag|wasserverband'),
    ('Alltag / Lebensmittel',r'\b(aldi|lidl|rewe|edeka|netto marken|kaufland|penny|tegut|denn.s)\b'),
    ('Alltag / Drogerie',r'rossmann|dm-drogerie|mueller drogerie'),('Alltag / Shopping',r'\b(zalando|ikea|mediamarkt)\b'),
    ('Freizeit / Gastronomie',r'restaurant|lieferando|burger king|mcdonald'),('Freizeit / Abos',r'netflix|spotify|disney.plus'),
    ('Freizeit / Reisen',r'booking\.com|\bairbnb\b|\blufthansa\b'),('Mobilität / Verkehr',r'deutsche bahn|\bdb vertrieb\b|deutschlandticket|bahncard'),
    ('Mobilität / Tanken',r'\b(aral|shell|jet tankstelle|totalenergies|tankstelle)\b'),
    ('Familie & Bildung / Kinderbetreuung',r'kindergarten|kita.beitrag|kinderbetreuung'),
    ('Gesundheit / Apotheke & Behandlung',r'apotheke|zahnarzt|physiotherapie'),('Versicherungen / Beiträge',r'versicherungsbeitrag|versicherung|\ballianz\b|\bhuk\b'),
    ('Kommunikation / Internet & Mobilfunk',r'telekom|vodafone|telefonica|\b1&1\b'),
    ('Finanzen / Gebühren',r'kontof.hrungs|entgeltabrechnung'),('Finanzen / Bargeld',r'geldauszahlung|bargeldauszahlung|geldautomat'),
    ('Finanzen / Kredit & Kreditkarte',r'kreditkartenabrechnung|kartenabrechnung'),('Finanzen / Abgaben',r'kfz.steuer|grundsteuer|rundfunkbeitrag'),
    ('Sonstiges / Spenden',r'\bspende\b|spendenbeitrag'),
    ('Einnahmen / Kapital',r'zinsgutschrift|dividende'),('Einnahmen / Steuererstattung',r'finanzamt.*erstattung|steuererstattung'),
    ('Alltag / Lebensmittel',r'\b(biomarkt|bäckerei|backhaus)\b'),('Alltag / Kleidung',r'\b(zara|h&m|peek & cloppenburg)\b'),
    ('Mobilität / Fahrzeug & Parken',r'parkhaus|parkticket|tüv'),('Wohnen / Nebenkosten',r'nebenkostenabrechnung'),
    ('Freizeit / Gastronomie',r'café|pizzeria|\bbistro\b'),('Freizeit / Sport & Kultur',r'fitnessstudio|kinoticket'),
    ('Finanzen / Sparen & Anlage',r'\bsparplan\b|\btagesgeld\b|\bdepot\b')]]
TAX_RULES = [('Spenden',r'\bspende\b|spendenbeitrag'),('Gesundheit',r'apotheke|zahnarzt|physiotherapie'),
             ('Vorsorge',r'versicherungsbeitrag|krankenversicherung'),('Kinderbetreuung',r'kita.beitrag|kindergarten'),
             ('Handwerkerleistungen',r'schornsteinfeger'),('Haushaltsnahe Dienstleistungen',r'haushaltshilfe')]
TAXES = [g for g,_ in TAX_RULES]+['Werbungskosten','Sonstiges']
VERSION = 'local-ngrams-8'
INTERMEDIARY = re.compile(r'\b(paypal|amazon\w*|amzn\w*|klarna|stripe|sumup|adyen|mollie|apple pay|google pay)\b')
GENERIC = re.compile(r'\b(überweisung|lastschrift|kartenzahlung|sepa|zahlung|abbuchung|gutschrift|mandatsreferenz|kundenreferenz|end to end|notprovided|europe|payments|marketplace|amazon\w*|amzn\w*|paypal|klarna|stripe|sumup|adyen|mollie|gmbh|sarl|ltd|purchase|invoice|order|bestellung|erstattung|rückzahlung|retoure|refund|rückbuchung|rechnung|beleg|nr|danke|für|ihr|vom)\b')
DOMAIN_TERMS = {
    'Einnahmen / Gehalt':'entgeltbescheinigung lohn gehaltszahlung vergütung',
    'Einnahmen / Leistungen':'elterngeld wohngeld familienleistung',
    'Wohnen / Energie & Wasser':'strom gas energieabschlag fernwärme wassergebühr',
    'Wohnen / Instandhaltung':'heizungswartung sanitär klempner elektroinstallation',
    'Alltag / Lebensmittel':'supermarkt lebensmittel obst gemüse bäckerei metzgerei',
    'Alltag / Haushalt':'haushaltswaren möbel baumarkt einrichtung',
    'Alltag / Kleidung':'bekleidung schuhe mode textilien',
    'Mobilität / Verkehr':'fahrkarte bahnticket nahverkehr verkehrsbetriebe',
    'Mobilität / Fahrzeug & Parken':'parkgebühr werkstatt kfz reparatur',
    'Gesundheit / Apotheke & Behandlung':'arztpraxis rezept arznei krankenhaus medizinische behandlung',
    'Freizeit / Gastronomie':'imbiss café pizza sushi restaurant gaststätte',
    'Freizeit / Sport & Kultur':'sportverein schwimmbad museum theater kino',
    'Freizeit / Reisen':'hotel ferienwohnung flug übernachtung',
    'Familie & Bildung / Bildung':'schulgeld kursgebühr schulverein studiengebühr',
    'Finanzen / Gebühren':'kontogebühr depotgebühr preisabrechnung',
    'Finanzen / Abgaben':'steuerbescheid finanzamt kommunalabgabe',
}


def semantic(s):
    return ' '.join(re.findall(r'[^\W\d_]{3,}', GENERIC.sub(' ',purpose(s))))


def semantic_fields(r):
    proxy = bool(INTERMEDIARY.search(norm(r['party'])))
    party = semantic(r['party']) if not proxy else ''
    return party, semantic(r['memo']), proxy


def prepare(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS analysis_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS proposals(booking_id INTEGER PRIMARY KEY REFERENCES bookings(id),payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS relationships(a INTEGER REFERENCES bookings(id),b INTEGER REFERENCES bookings(id),kind TEXT,payload TEXT NOT NULL,PRIMARY KEY(a,b,kind));
    CREATE TABLE IF NOT EXISTS review_actions(id INTEGER PRIMARY KEY, data TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS extra_categories(name TEXT PRIMARY KEY);
    ''')


def purpose(s):
    return re.sub(r'\s+', ' ', re.sub(r'\b\d[\d./:-]*\b|\b[a-z0-9]*\d[a-z0-9]{7,}\b', ' ', norm(s))).strip()


PAYMENT_PURPOSES = {
    'leistung': r'\b(kindergeld|elterngeld|wohngeld|bürgergeld|familienkasse|sozialleistung\w*)\b',
    'lohn': r'\b(gehalt\w*|lohnauszahlung|lohnabrechnung|salary)\b',
    'miete': r'\b(miete\w*|warmmiete|kaltmiete|kaution\w*|nebenkosten\w*)\b',
    'anlage': r'\b(sparplan\w*|depot\w*|tagesgeld\w*)\b',
}
REFUND_HINT = re.compile(r'\b(erstattung\w*|r.ckzahlung\w*|retoure\w*|refund\w*|r.ckbuchung\w*)\b')


def payment_purpose(row):
    text=norm(row['memo']+' '+row['kind'])
    return next((k for k,rx in PAYMENT_PURPOSES.items() if re.search(rx,text)), '')


def refund_family(a,b):
    return (a['account'],norm(a['party']),payment_purpose(a) or semantic(a['memo']),
            b['account'],norm(b['party']),payment_purpose(b) or semantic(b['memo']))


def candidates(rows, duplicate_ignored=()):
    rows = [r for r in rows if r['import_status']=='active' and r['id'] not in duplicate_ignored]
    plus, refund_index, patterns = defaultdict(list), defaultdict(list), defaultdict(set)
    days = {r['id']:date.fromisoformat(r['day']).toordinal() for r in rows}
    for r in rows:
        if r['cents']>0: plus[r['cents']].append(r)
        if r['cents']<0 and r['party']: refund_index[r['account'],norm(r['party'])].append(r)
    for a in rows:
        if a['cents']>=0 or not purpose(a['memo']): continue
        for b in plus[-a['cents']]:
            if a['account']!=b['account'] and abs(days[a['id']]-days[b['id']])<=7:
                patterns[a['account'],b['account'],a['cents'],norm(a['party']),purpose(a['memo'])].add(a['day'])
    result = []
    for a in rows:
        if a['cents']>=0: continue
        for b in plus[-a['cents']]:
            gap = abs(days[a['id']]-days[b['id']]); known = int(a['peer']==b['account'])+int(b['peer']==a['account'])
            series = len(patterns[a['account'],b['account'],a['cents'],norm(a['party']),purpose(a['memo'])])
            if a['account']==b['account'] or gap>7 or (gap>3 and not known and series<2): continue
            same_ref = bool(a['refs'] and a['refs']==b['refs'])
            incoming_type=payment_purpose(b)
            if incoming_type in ('leistung','lohn') and payment_purpose(a)!=incoming_type and not known and not same_ref:
                continue
            score = 20+known*22+min(series,4)*4+int(same_ref)*10-gap*2
            why = ['identischer Gegenbetrag auf dem anderen Konto',f'{gap} Tage Abstand']
            if known: why.append(f'{known} passende Gegenkonto-Kennungen')
            if series>=2: why.append(f'{series} wiederkehrende Buchungstage')
            if same_ref: why.append('identische Referenz')
            result.append(dict(a=a['id'],b=b['id'],kind='transfer',score=score,why=why,series=series))
    refs=Counter((r['account'],r['refs'],r['cents']>0) for r in rows if r['refs'])
    for b in rows:
        if b['cents']<=0 or not b['party']: continue
        hint = bool(REFUND_HINT.search(norm(b['memo']+' '+b['kind'])))
        incoming_type=payment_purpose(b)
        per_credit=[]
        for a in refund_index[b['account'],norm(b['party'])]:
            gap = days[b['id']]-days[a['id']]
            # Export references may include a recurring mandate, not an individual payment.
            same_ref = bool(a['refs'] and a['refs']==b['refs'] and refs[a['account'],a['refs'],False]==1
                            and norm(a['refs']) not in {'notprovided','n/a','keine','nonref'} and len(a['refs'])>=6)
            exact = a['cents']==-b['cents']
            original, credit = semantic(a['memo']), semantic(b['memo'])
            out_type=payment_purpose(a)
            same_purpose=bool(original and original==credit)
            strong=hint and same_ref
            if incoming_type and incoming_type!=out_type and not strong: continue
            if INTERMEDIARY.search(norm(b['party'])) and not same_ref and not same_purpose: continue
            if not 0<=gap<=120 or b['cents']>-a['cents'] or not (hint or same_ref or exact and same_purpose and gap<=21): continue
            if not hint and not same_ref and out_type in ('miete','lohn','leistung','anlage'): continue
            score = 11+int(hint)*21+int(same_ref)*24+int(same_purpose)*12+int(exact)*10-min(gap,60)//5
            why = ['gleiche Gegenpartei',f'{gap} Tage nach der Ausgabe','exakter Betrag' if exact else 'mögliche Teilerstattung']
            if hint: why.append('Erstattungshinweis im Text')
            if same_ref: why.append('identische Referenz')
            if same_purpose: why.append('übereinstimmender Buchungszweck')
            per_credit.append((a,dict(a=a['id'],b=b['id'],kind='refund',score=score,why=why,reference=same_ref)))
        for a,p in per_credit:
            peers=[q for x,q in per_credit if (x['cents'],semantic(x['memo']))==(a['cents'],semantic(a['memo']))]
            # A recurring series is not evidence for which installment was refunded.
            if len(peers)>1 and not p['reference']: continue
            if not p['reference'] and any(q['reference'] for _,q in per_credit): continue
            result.append(p)
    ranked = defaultdict(list)
    for p in result:
        ranked[p['b']].append(p)
        if p['kind']=='transfer': ranked[p['a']].append(p)
    for p in result:
        other = [q['score'] for i in (p['a'],p['b']) for q in ranked[i] if q is not p]
        close = bool(other and max(other)>=p['score']-9)
        p['confidence'] = 'niedrig' if close or p['score']<30 else 'hoch' if p['score']>=65 else 'mittel'
        if close: p['why'].append('konkurrierender Kandidat – manuell vergleichen')
    return sorted(result,key=lambda p:(-p['score'],p['a'],p['b'],p['kind']))


def feature_text(r):
    party, memo, _ = semantic_fields(r)
    return ' '.join(x for x in (party,memo) if x)


def grams(text):
    return set(re.findall(r'\w+',text)) | {text[i:i+3] for i in range(len(text)-2) if ' ' not in text[i:i+3]}


class NgramModel:
    """Local TF-IDF nearest centroids with weak rule labels and weighted human feedback."""
    def __init__(self, examples):
        unique = {(sign,text,cat):max(weight,1) for sign,text,cat,weight in sorted(examples,key=lambda x:x[3]) if text}
        self.df = Counter(g for _,text,_ in unique for g in grams(text)); self.n = len(unique)
        self.centroids = defaultdict(Counter)
        for (sign,text,cat), weight in unique.items():
            v = self.vector(text)
            self.centroids[sign,cat].update({g:w*weight for g,w in v.items()})
        self.length = {k:math.sqrt(sum(w*w for w in vec.values())) for k,vec in self.centroids.items()}

    def vector(self,text):
        v = {g:1+math.log((1+self.n)/(1+self.df[g])) for g in grams(text)}
        length = math.sqrt(sum(w*w for w in v.values())) or 1
        return {g:w/length for g,w in v.items()}

    def predict(self,sign,text):
        vec = self.vector(text)
        return sorted(((sum(w*c.get(g,0) for g,w in vec.items())/(self.length[sign,cat] or 1),cat)
                       for (s,cat),c in self.centroids.items() if s==sign),reverse=True)[:3]


def state(db):
    decisions, links, rejected, deferred = {}, {}, set(), set()
    for row in db.execute('SELECT data FROM review_actions WHERE undone=0 ORDER BY id'):
        action = json.loads(row[0]); action.pop('quality',None); op = action['op']; ids = action.get('ids',[])
        if op=='relationship-review':
            for p in action['pairs']:
                a,b,k=p['a'],p['b'],p['kind']
                if k=='none':
                    rejected.update((a,b,t) for t in ('transfer','refund','reversal'))
                else:
                    links[a,b,k]=p
            for i in ids: decisions[i]=dict(action,previous=decisions.get(i)); deferred.discard(i)
        elif op=='release-transfer':
            a,b=ids; links.pop((a,b,'transfer'),None); rejected.add((a,b,'transfer'))
            for i in ids:
                prior=decisions[i].get('previous')
                decisions[i]=prior if prior and prior['op']!='duplicate' else dict(op='classify',ids=[i],category='',tax='')
                if i in action.get('clear_category',[]): decisions[i]=dict(decisions[i],category='')
                deferred.discard(i)
        elif op in ('reject','link'):
            p = action['pair']; key = (p['a'],p['b'],p['kind'])
            if op=='reject': rejected.add(key)
            else:
                links[key] = p
                for i in ids: decisions[i]=action; deferred.discard(i)
        elif op=='link-many':
            for p in action['pairs']:
                links[p['a'],p['b'],p['kind']]=p
            for i in ids: decisions[i]=action; deferred.discard(i)
        elif op=='safe-classify':
            for i in ids:
                decisions[i]=dict(action,category=action['categories'][str(i)]); deferred.discard(i)
        elif op in ('amend-category','batch-category'):
            for i in ids:
                prior=decisions.get(i,{})
                if not prior or prior['op']=='duplicate':
                    prior=dict(op='classify',ids=[i],tax='',corrected=True)
                decisions[i]=dict(prior,category=action['category'],amended=True)
        elif op in ('external-transfer','batch-external-transfer'):
            for i in ids:
                decisions[i]=dict(action,op='external-transfer',previous=decisions.get(i)); deferred.discard(i)
        elif op=='batch-normal-type':
            for i in ids:
                prior=decisions[i].get('previous')
                decisions[i]=prior if prior and prior['op']!='duplicate' else dict(op='classify',ids=[i],category='',tax='')
                if i in action.get('clear_category',[]): decisions[i]=dict(decisions[i],category='')
                deferred.discard(i)
        elif op=='defer': deferred.update(ids)
        elif op=='resume': deferred.difference_update(ids)
        elif op not in ('reject-category','tax-edit','batch-tax','batch-cost'):
            for i in ids: decisions[i]=action; deferred.discard(i)
    return decisions,links,rejected,deferred


def scan(db, model_factory=NgramModel):
    rows = [dict(r) for r in db.execute(f'SELECT * FROM {active_table(db)} ORDER BY id')]
    decisions,links,rejections,_ = state(db)
    duplicates = {i for i,d in decisions.items() if d['op']=='duplicate' and not d['keep']}
    # Resolved-as-distinct rows rejoin the pool for later scans.
    scan_rows = [dict(r,import_status='active') if decisions.get(r['id'],{}).get('keep') and r['import_status']=='pending_duplicate' else r for r in rows]
    relations = candidates(scan_rows,duplicates)
    lookup={r['id']:r for r in rows}
    learned=defaultdict(set); declined_patterns=set(); declined_families=defaultdict(set)
    for a,b,k in links:
        if key:=relationship_key(lookup,a,b): learned[key].add(k)
    for a,b,k in rejections:
        if key:=relationship_key(lookup,a,b): declined_patterns.add((key,k))
        if k=='refund': declined_families[refund_family(lookup[a],lookup[b])].add(b)
    relations=[p for p in relations if p['kind']!='refund' or p.get('reference') or
               len(declined_families[refund_family(lookup[p['a']],lookup[p['b']])])<2]
    for p in relations:
        key=relationship_key(lookup,p['a'],p['b'])
        hints=learned.get(key,set())
        if key and ((key,p['kind']) in declined_patterns or hints and hints!={p['kind']}):
            p['score']-=12; p['confidence']='niedrig'
            p['why'].append('Frühere Entscheidung bei vergleichbarem Paar weicht ab; Zuordnung überprüfen')
        elif key and hints=={p['kind']}:
            p['score']+=6; p['why'].append('Gleichartige Beziehung wurde bereits bestätigt')
    relations.sort(key=lambda p:(-p['score'],p['a'],p['b'],p['kind']))
    rec = Counter((r['account'], r['cents'], norm(r['party']),purpose(r['memo'])) for r in rows if r['party'] or r['memo'])
    features, feedback = {}, defaultdict(set)
    examples = [(1 if cat.startswith('Einnahmen /') else -1,term,cat,1)
                for cat, terms in DOMAIN_TERMS.items() for term in terms.split()]
    anchored = defaultdict(set)
    rules = list(db.execute('SELECT query,category,first_booking FROM user_category_rules ORDER BY id DESC')) if db.execute("SELECT 1 FROM sqlite_master WHERE name='user_category_rules'").fetchone() else []
    for r in rows:
        i = r['id']; sign = 1 if r['cents']>0 else -1
        party, memo, proxy = semantic_fields(r)
        rule_text = norm((memo if proxy else r['party']+' '+r['memo']+' '+r['kind']))
        matches = sorted({cat for cat,rx in RULES if category_fits(cat,r['cents']) and rx.search(rule_text)})
        text = feature_text(r); features[i]=(sign,text,matches,rule_text)
        confirmed = decisions.get(i,{})
        if r['import_status']=='active' or confirmed.get('keep'):
            if confirmed.get('category') and category_fits(confirmed['category'],r['cents']) and (confirmed['op'] in ('classify','learn-classify') or confirmed.get('amended')):
                examples.append((sign,text,confirmed['category'],5))
                if (party or memo) and (not proxy or memo):
                    feedback[sign,norm(r['party']),purpose(r['memo'])].add(confirmed['category'])
            elif not confirmed and len(matches)==1:
                examples.append((sign,text,matches[0],1))
                if party and not memo:
                    anchored[sign,party].add(matches[0])
    model = model_factory(examples)
    by_booking = defaultdict(list)
    for p in relations:
        by_booking[p['a']].append(p); by_booking[p['b']].append(p)
    preserved={i:payload for i,payload in db.execute('SELECT booking_id,payload FROM proposals')
               if i in decisions and not (decisions[i]['op']=='duplicate' and decisions[i]['keep'])}
    output = []
    for r in rows:
        i=r['id']
        if i in preserved: continue
        sign,text,matches,rule_text=features[i]; predictions=[(score,c) for score,c in model.predict(sign,text) if category_fits(c,r['cents'])]
        eligible = bool(predictions and predictions[0][0]>=.28 and (len(predictions)<2 or predictions[0][0]-predictions[1][0]>=.045))
        category = matches[0] if len(matches)==1 else predictions[0][1] if not matches and eligible else ''
        confidence = 'hoch' if len(matches)==1 else 'niedrig' if category else 'unklar'
        why = ['passendes Händler- oder Textmuster'] if len(matches)==1 else ['lokales N-Gramm-Modell: ähnlicher Text; schwache Trainingslabels möglich'] if category else ['widersprüchliche Regeln' if matches else 'keine ausreichend belastbare Zuordnung']
        party, memo, proxy = semantic_fields(r)
        anchors = anchored[sign,party] if party and not memo else set()
        if not category and not matches and len(anchors)==1:
            category=next(iter(anchors)); confidence='mittel'; why=['gleiche normalisierte Gegenpartei ohne abweichenden Zweck']
        if proxy and not memo:
            category=''; confidence='unklar'; why=['Zahlungsplattform; kein aussagekräftiger Händler oder Kaufzweck erkennbar']
        elif proxy and category:
            confidence='niedrig'; why.append('Kaufzweck aus Buchungstext; Zahlungsplattform selbst nicht als Kategorie genutzt')
        if r['cents']==0:
            category=''; confidence='unklar'; why=['Nullbetrag; keine Einnahmen- oder Ausgabenkategorie']
        prior = feedback[sign,norm(r['party']),purpose(r['memo'])]
        if len(prior)==1 and r['cents']!=0:
            category=next(iter(prior)); confidence='mittel'; why=['passende bestätigte Zuordnung für Gegenpartei, Zweck und Richtung']
        elif len(prior)>1:
            category=''; confidence='unklar'; why=['bestätigte Zuordnungen für vergleichbare Buchungen widersprechen sich']
        explicit=next((c for query,c,minimum in rules if i>=minimum and category_fits(c,r['cents']) and query in norm(r['party']+' '+r['memo']+' '+r['kind'])),None)
        if explicit and r['cents'] and not by_booking[i]:
            category=explicit; confidence='hoch'; why=['Ausdrücklich gespeicherte Nutzerregel; noch nicht bestätigt']
        recurring = rec[r['account'],r['cents'],norm(r['party']),purpose(r['memo'])]
        if recurring>=3: why.append(f'{recurring} ähnlich wiederkehrende Buchungen')
        tax = next((g for g,rx in TAX_RULES if r['cents']<0 and re.search(rx,rule_text)), '')
        art = 'Einnahme' if r['cents']>0 else 'Ausgabe' if r['cents']<0 else 'Neutral'
        p=dict(category=category,confidence=confidence,why=why,score=round(predictions[0][0],3) if predictions else None,alternatives=[c for c in dict.fromkeys(matches+[c for score,c in predictions if score>=.12]) if c!=category][:4],
               art=art,art_confidence='hoch',tax=tax,tax_confidence='mittel' if tax else 'kein Hinweis', recurring=recurring)
        if r['import_status']=='pending_duplicate' and not decisions.get(i,{}).get('keep'):
            p.update(art='Dublettenverdacht',art_confidence='mittel')
        elif by_booking[i]:
            lead=by_booking[i][0]
            p.update(art='Umbuchung?' if lead['kind']=='transfer' else 'Erstattung?',art_confidence=lead['confidence'])
        output.append((i,json.dumps(p,ensure_ascii=False)))
    with ledger_transaction(db):
        db.execute('DELETE FROM relationships')
        db.executemany('INSERT INTO proposals VALUES (?,?) ON CONFLICT(booking_id) DO UPDATE SET payload=excluded.payload',output)
        db.executemany('INSERT INTO relationships VALUES (?,?,?,?)',[(p['a'],p['b'],p['kind'],json.dumps(p,ensure_ascii=False)) for p in relations])
        db.execute("INSERT OR REPLACE INTO analysis_meta VALUES ('version',?)",(VERSION,))
    return len(output)+len(preserved),len(relations)


def dataset(db):
    decisions,links,rejected,deferred = state(db)
    pairs=[]; locked={i:'external-transfer' for i,d in decisions.items() if d['op']=='external-transfer'}
    refund_origins = {p['a'] for p in links.values() if p['kind']=='refund'}
    for p in links.values():
        locked[p['b']]=p['kind']
        if p['kind'] in ('transfer','reversal'): locked[p['a']]=p['kind']
    declined = defaultdict(set)
    for row in db.execute('SELECT data FROM review_actions WHERE undone=0 ORDER BY id'):
        d=json.loads(row[0])
        if d['op']=='reject-category':
            for i in d['ids']: declined[i].add(d['category'])
    rows = [dict(r) for r in db.execute(f'SELECT * FROM {active_table(db)} ORDER BY day DESC,id DESC')]; lookup={r['id']:r for r in rows}
    accounts=account_labels(db)
    links={k:p for k,p in links.items() if {p['a'],p['b']}<=lookup.keys()}
    proposals = {r[0]:json.loads(r[1]) for r in db.execute('SELECT booking_id,payload FROM proposals')}
    dup = defaultdict(list)
    for a,b in db.execute('SELECT booking_id,candidate_id FROM duplicate_candidates'):
        if a in lookup and b in lookup:dup[a].append(b)
    risk_ids={i for a,b,_ in (*links,*rejected) for i in (a,b)}
    for row in db.execute('SELECT payload FROM relationships'):
        p=json.loads(row[0]); a,b,k=p['a'],p['b'],p['kind']
        if a not in lookup or b not in lookup:continue
        risk_ids.update((a,b))
        if any(lookup[i]['import_status']=='pending_duplicate' and not decisions.get(i,{}).get('keep') for i in (a,b)): continue
        if (a,b,k) in rejected or (a,b,k) in links or b in locked or a in locked or (k=='transfer' and (a in decisions or b in decisions or a in refund_origins)): continue
        if b in decisions and decisions[b]['op']!='duplicate': continue
        if decisions.get(a,{}).get('op')=='duplicate' and not decisions[a]['keep'] or decisions.get(b,{}).get('op')=='duplicate' and not decisions[b]['keep']: continue
        pairs.append(p)
    pairs.sort(key=lambda p:(-p['score'],p['a'],p['b'],p['kind']))
    pair_ids={i for p in pairs for i in ((p['a'],p['b']) if p['kind']=='transfer' else (p['b'],))}
    merchant_evidence=defaultdict(lambda: defaultdict(set))
    for r in rows:
        d=decisions.get(r['id'],{}); party,memo,proxy=semantic_fields(r)
        if party and not proxy and d.get('category') and d.get('op') in ('classify','learn-classify'):
            merchant_evidence[(r['cents']>0,party)][d['category']].add(memo)
    groups=defaultdict(list); positive=negative=0; done=0; excluded=0
    for r in rows:
        i=r['id']; d=decisions.get(i); p=proposals.get(i); r['account']=accounts[r['account']]
        if p and p['category'] in declined[i]:
            p.update(category='', confidence='unklar', why=['Vorschlag abgelehnt; Alternativen prüfen oder offenlassen'])
        if p:
            p['alternatives']=[c for c in p['alternatives'] if c not in declined[i]]
        for private in ('peer','refs','fingerprint'): r.pop(private)
        r.update(proposal=p,decision=d,deferred=i in deferred,duplicates=dup[i])
        if d and ((d['op']=='duplicate' and not d['keep']) or d['op'] in ('classify','link','link-many','relationship-review','safe-classify','learn-classify','external-transfer')): done+=1
        if d and d['op']=='duplicate' and not d['keep']: excluded+=1; continue
        if r['import_status']=='pending_duplicate' and not d: continue
        if locked.get(i) not in ('transfer','reversal','external-transfer'):
            if locked.get(i)=='refund': negative-=r['cents']
            elif r['cents']>0: positive+=r['cents']
            else: negative-=r['cents']
        if not p or i in pair_ids or d and d['op']!='duplicate': continue
        if p['art'] in ('Umbuchung?','Erstattung?','Dublettenverdacht'):
            p.update(art='Einnahme' if r['cents']>0 else 'Ausgabe' if r['cents']<0 else 'Neutral',art_confidence='hoch')
        party,memo,proxy = semantic_fields(r)
        # Exact semantic text is the default; only reviewed purposes may bridge distinct descriptions.
        confirmed=merchant_evidence[(r['cents']>0,party)] if party and not proxy else {}
        known=confirmed.get(p['category'],set())
        verified=bool(p['category'] and len(confirmed)==1 and len(known)>=2 and memo in known)
        key=((r['cents']>0)-(r['cents']<0),party,('reviewed',) if verified else memo,p['category'],p['tax'],tuple(sorted(declined[i])),
             norm(r['party']) if proxy else '',r['deferred'])
        if not (party or memo) or proxy and not memo: key=(*key,i)
        groups[key].append(r)
    cards=[]
    for group in groups.values():
        amounts=sorted(abs(r['cents']) for r in group); mid=amounts[len(amounts)//2]
        exceptions=[r['id'] for r in group if len(group)>1 and (abs(r['cents'])>max(mid*2,mid+5000) or abs(r['cents'])*2<mid)]
        if len(group)>1:
            best=next((r for r in group if r['proposal']['confidence'] in ('hoch','mittel')),None)
            if best and group[0]['proposal']['category']:
                exceptions=list(dict.fromkeys([*exceptions,*(r['id'] for r in group if r['proposal']['confidence']=='niedrig')]))
        cards.append(dict(ids=[r['id'] for r in group],exceptions=exceptions,
                          uses_proxy=any(semantic_fields(r)[2] for r in group)))
    cards.sort(key=lambda c:(all(i in deferred for i in c['ids']),-len(c['ids']),c['ids'][0]))
    series = defaultdict(list)
    degree = Counter(i for p in pairs for i in (p['a'],p['b']))
    for p in pairs:
        a,b = lookup[p['a']],lookup[p['b']]
        if p['kind']=='transfer' and p['series']>=2 and degree[p['a']]==degree[p['b']]==1:
            series[a['account'],b['account'],a['cents'],norm(a['party']),purpose(a['memo']),bool({p['a'],p['b']} & deferred)].append(p)
    decision_count=db.execute('SELECT count(*) FROM review_actions WHERE undone=0').fetchone()[0]
    view=dict(rows=rows,pairs=pairs,links=list(links.values()),risk_ids=sorted(risk_ids),series=[g for g in series.values() if len(g)>=2],groups=cards,done=done,decision_count=decision_count,excluded=excluded,total=len(rows),income=positive,expenses=negative,
                categories=CATS+[r[0] for r in db.execute('SELECT name FROM extra_categories ORDER BY name')],taxes=TAXES,complete=lookup.keys()<=proposals.keys(),
                canUndo=bool(db.execute('SELECT 1 FROM review_actions WHERE undone=0 LIMIT 1').fetchone()))
    return view


def apply(db,d):
    op=d['op']; ids=sorted(set(map(int,d.get('ids',[]))))
    with ledger_transaction(db,immediate=True):
        if op=='undo':
            latest=db.execute('SELECT id,data FROM review_actions WHERE undone=0 ORDER BY id DESC LIMIT 1').fetchone()
            if latest:
                event=json.loads(latest[1])
                if active_table(db)!='bookings' and (event['op'] in ('release-transfer','batch-normal-type') or 'quality_series' in event):
                    affected=event.get('ids',[]) or event.get('quality',{}).get('affected',[])
                    if set(affected) & {r[0] for r in db.execute('SELECT booking_id FROM trashed_bookings')}:
                        raise ValueError('Bitte betroffene Buchungen vor dem Wiederherstellen der Finanzbeziehung aus dem Papierkorb holen.')
                if 'quality_series' in event:
                    from quality_assistant import restore_series
                    restore_series(db,event['quality_series'])
                if 'quality' in event:
                    event['quality']['undone_at']=datetime.now(timezone.utc).isoformat()
                    db.executemany('UPDATE review_actions SET undone=1 WHERE id=?',[(j,) for j in event['quality'].get('bundle',[]) if j!=latest[0]])
                    db.execute('UPDATE review_actions SET undone=1,data=? WHERE id=?',(json.dumps(event,ensure_ascii=False),latest[0]))
                else:db.execute('UPDATE review_actions SET undone=1 WHERE id=?',(latest[0],))
            return
        decisions,links,_,deferred=state(db)
        if op=='category-add':
            name=d['name'].strip()
            if not name or len(name)>100 or name in CATS: raise ValueError('Ungültige Kategorie.')
            db.execute('INSERT OR IGNORE INTO extra_categories VALUES (?)',(name,)); return
        if op=='release-transfer':
            i=int(d['id']); pair=next(((a,b) for a,b,k in links if k=='transfer' and i in (a,b)),None)
            if not pair or d.get('confirmed') is not True: raise ValueError('Bitte die Auflösung des Umbuchungspaars bestätigen.')
            clear=[j for j in pair if not category_fits((decisions[j].get('previous') or {}).get('category'),db.execute('SELECT cents FROM bookings WHERE id=?',(j,)).fetchone()[0])]
            event=dict(op=op,ids=list(pair),clear_category=clear)
        elif op in ('relationship-review','learn-relationship','safe-classify','learn-classify','learn-reject-category','reject-credit','manual-transfer','external-transfer'):
            event = enhanced_event(db,d)
        elif op=='link-many':
            requested = {tuple(map(int,p)) for p in d['pairs']}
            view = dataset(db)
            group = next((g for g in view['series'] if requested and requested <= {(p['a'],p['b']) for p in g}),None)
            if not group: raise ValueError('Die Serie ist nicht mehr offen.')
            pairs = [p for p in group if (p['a'],p['b']) in requested]
            event = dict(op=op,pairs=pairs,ids=[i for p in pairs for i in (p['a'],p['b'])])
        elif op in ('link','reject'):
            a,b,kind=int(d['a']),int(d['b']),d['kind']; key=(a,b,kind)
            view=dataset(db)
            p=next((p for p in view['pairs'] if (p['a'],p['b'],p['kind'])==key),None)
            if p is None: raise ValueError('Dieser Vorschlag ist nicht mehr offen.')
            ids=[a,b] if kind=='transfer' else [b]
            if op=='link' and kind=='refund':
                amounts={r['id']:r['cents'] for r in view['rows']}
                if amounts[b]+sum(amounts[y] for x,y,k in links if x==a and k=='refund')>-amounts[a]: raise ValueError('Erstattungen übersteigen die Originalausgabe.')
            event=dict(op=op,pair=p,ids=ids)
        else:
            rows={r['id']:r for r in db.execute(f'SELECT * FROM {active_table(db)}')}
            if not ids or not set(ids)<=rows.keys(): raise ValueError('Buchungen fehlen.')
            if op=='resume' and not set(ids)<=deferred:
                raise ValueError('Nicht alle Buchungen sind übersprungen.')
            for i in ids:
                existing=decisions.get(i,{})
                if existing and not (existing['op']=='duplicate' and existing['keep']): raise ValueError('Buchung bereits entschieden.')
                pending=rows[i]['import_status']=='pending_duplicate' and not existing
                if pending!=(op=='duplicate') and op not in ('defer','resume'): raise ValueError('Bitte zuerst den Importfall klären.')
            event=dict(op=op,ids=ids)
            if op=='duplicate': event['keep']=bool(d['keep'])
            elif op=='classify':
                cat=d.get('category',''); tax=d.get('tax',''); valid=CATS+[r[0] for r in db.execute('SELECT name FROM extra_categories')]
                if cat and cat not in valid or tax and tax not in TAXES: raise ValueError('Kategorie oder Steuerhinweis ungültig.')
                proposals={r['id']:r['proposal'] for r in dataset(db)['rows'] if r['id'] in ids}
                changed=any(cat!=(proposals[i] or {}).get('category') for i in ids)
                if any(not category_fits(cat,rows[i]['cents']) for i in ids):
                    raise ValueError('Die Kategorie passt nicht zur Transaktionsart.')
                event.update(category=cat,tax=tax,corrected=changed)
            elif op=='reject-category':
                proposed=next((g for g in dataset(db)['groups'] if set(ids)<=set(g['ids'])),None)
                if not proposed or not d.get('category'):
                    raise ValueError('Kein offener Kategorievorschlag ausgewählt.')
                event['category']=d['category']
            elif op not in ('defer','resume'): raise ValueError('Aktion unbekannt.')
        db.execute('INSERT INTO review_actions(data) VALUES (?)',(json.dumps(event,ensure_ascii=False),))


SAFE_POLICY = 'single-rule/merchant-holdout-v1'


def safe_preview(view):
    """Fixed rule, assessed only on independent, individually reviewed merchants."""
    blocked = set(view['risk_ids'])
    blocked.update(i for g in view['groups'] for i in g['exceptions'])
    blocked.update(i for r in view['rows'] for i in r['duplicates'])
    samples, eligible, excluded = defaultdict(list), {}, defaultdict(list)
    for r in view['rows']:
        i,d,p=r['id'],r['decision'],r['proposal']
        reviewed = d and not (d['op']=='duplicate' and d['keep'])
        if reviewed and (d['op']!='classify' or len(d['ids'])!=1): continue
        if r['import_status']!='active' or i in blocked or r['deferred']:
            if not reviewed: excluded['Import-, Gegenbuchungs- oder Ausnahmefall'].append(i)
            continue
        party,memo,proxy=semantic_fields(r)
        text=norm(r['party']+' '+r['memo']+' '+r['kind'])
        matches={cat for cat,rx in RULES if (r['cents']>0)==cat.startswith('Einnahmen /') and rx.search(text)}
        # The assessment and application use the same frozen rule, never feedback confidence.
        if not r['cents'] or proxy or not party or len(matches)!=1 or any(re.search(rx,text) for _,rx in TAX_RULES):
            if not d or d['op']=='duplicate': excluded['Keine eindeutige Regel, Plattform oder Steuerhinweis'].append(i)
            continue
        cat=next(iter(matches))
        if d and d['op']=='classify':
            samples[party].append((cat,d['category']==cat and not d.get('tax')))
        elif p and p['category']==cat and not p['tax']:
            eligible[i]=cat
        else: excluded['Vorschlag fehlt, wurde abgelehnt oder weicht von der Regel ab'].append(i)
    development, holdout, category_support = [], [], Counter()
    for party, outcomes in samples.items():
        split = hashlib.sha256(party.encode()).digest()[0]%3
        correct=all(ok for _,ok in outcomes)
        (holdout if split==0 else development).append(correct)
        if split==0 and correct:
            category_support.update({cat for cat,_ in outcomes})
    dev_errors=development.count(False); holdout_errors=holdout.count(False)
    enabled=len(development)>=20 and not dev_errors and len(holdout)>=60 and not holdout_errors
    if not enabled and eligible: excluded['Qualitätsprüfung noch nicht bestanden'].extend(eligible)
    stats=dict(development=len(development),dev_errors=dev_errors,holdout=len(holdout),holdout_errors=holdout_errors)
    approved={i:cat for i,cat in eligible.items() if enabled and category_support[cat]>=5}
    if enabled:
        unsupported=sorted(eligible.keys()-approved.keys())
        if unsupported: excluded['Zu wenig unabhängige Prüfbeispiele für diese Kategorie'].extend(unsupported)
    token=hashlib.sha256(json.dumps([SAFE_POLICY,stats,sorted(approved.items())]).encode()).hexdigest()
    return dict(policy=SAFE_POLICY,stats=stats,enabled=enabled,eligible=len(eligible),approved=approved,
                types=dict(Counter(approved.values())),excluded=dict(excluded),token=token)


def relationship_key(rows,a,b):
    x,y=rows[a],rows[b]
    fields=tuple((r['account'],norm(r['party']),purpose(r['memo']),r['cents']) for r in (x,y))
    return fields if all(party or memo for _,party,memo,_ in fields) and not any(semantic_fields(r)[2] for r in (x,y)) else None


def learning_preview(db,view):
    row=db.execute('SELECT data FROM review_actions WHERE undone=0 ORDER BY id DESC LIMIT 1').fetchone()
    if not row: return None
    event=json.loads(row[0]); op=event['op']; rows={r['id']:r for r in view['rows']}
    if (op=='classify' and event.get('corrected') or op=='reject-category') and event['category']:
        keys={(rows[i]['cents']>0,*semantic_fields(rows[i])[:2]) for i in event['ids'] if not semantic_fields(rows[i])[2]}
        if len(keys)!=1 or not any(next(iter(keys))[1:]): return None
        allowed={i for g in view['groups'] for i in g['ids'] if i not in g['exceptions']}
        examples=[abs(rows[i]['cents']) for i in event['ids']]
        def comparable(r):
            return any(abs(r['cents'])*2>=n and abs(r['cents'])<=max(n*2,n+5000) for n in examples)
        ids=[r['id'] for r in view['rows'] if r['id'] in allowed and not r['deferred'] and not semantic_fields(r)[2] and comparable(r)
             and (r['cents']>0,*semantic_fields(r)[:2]) in keys and (r['proposal'] or {}).get('tax','')==event.get('tax','')
             and (op!='reject-category' or (r['proposal'] or {}).get('category')==event['category'])
             and (op=='reject-category' or category_fits(event['category'],r['cents']))]
        if ids: return dict(op='learn-reject-category' if op=='reject-category' else 'learn-classify',ids=ids,category=event['category'],tax=event.get('tax',''))
    if op=='relationship-review' and event.get('seed'):
        seed=event['seed']; key=relationship_key(rows,seed['a'],seed['b'])
        if not key: return None
        degree=Counter(i for p in view['pairs'] for i in (p['a'],p['b']))
        def comparable_pair(p):
            if relationship_key(rows,p['a'],p['b'])==key: return True
            return (event['kind']=='none' and seed['kind']=='refund' and not p.get('reference') and
                    refund_family(rows[p['a']],rows[p['b']])==refund_family(rows[seed['a']],rows[seed['b']]))
        matches=[p for p in view['pairs'] if p['kind']==seed['kind'] and comparable_pair(p)
                 and not any(rows[i]['deferred'] for i in (p['a'],p['b']))
                 and (event['kind']=='none' or all(degree[i]==1 for i in (p['a'],p['b'])))]
        if matches: return dict(op='learn-relationship',pairs=matches,kind=event['kind'])
    return None


def enhanced_event(db,d):
    view=dataset(db); op=d['op']; rows={r['id']:r for r in view['rows']}
    if op=='safe-classify':
        preview=safe_preview(view)
        if d.get('token')!=preview['token'] or not preview['approved']:
            raise ValueError('Die Sammelfreigabe ist nicht verfügbar oder die Vorschau wurde geändert.')
        return dict(op=op,ids=sorted(preview['approved']),categories=preview['approved'],tax='',audit=preview['stats'],policy=SAFE_POLICY)
    if op in ('learn-classify','learn-reject-category'):
        preview=learning_preview(db,view); ids=sorted(set(map(int,d['ids'])))
        if not preview or preview['op']!=op or not ids or not set(ids)<=set(preview['ids']):
            raise ValueError('Die vergleichbaren Fälle haben sich geändert.')
        return dict(op='reject-category' if op=='learn-reject-category' else op,ids=ids,category=preview['category'],tax=preview['tax'])
    if op=='reject-credit':
        credit=int(d['credit']); requested={tuple(p) for p in d['pairs']}
        live={(p['a'],p['b'],p['kind']) for p in view['pairs'] if p['b']==credit}
        if not requested or requested!=live: raise ValueError('Die Vorschläge haben sich geändert.')
        return dict(op='relationship-review',ids=[],pairs=[dict(a=a,b=b,kind='none') for a,b in sorted({(a,b) for a,b,_ in live})],kind='none')
    if op=='external-transfer':
        i=int(d['id']); r=rows.get(i); note=str(d.get('own_account','')).strip()
        if not note or len(note)>160 or d.get('confirmed_own') is not True:
            raise ValueError('Bestätige ausdrücklich ein eigenes, nicht importiertes Konto und gib eine Bezeichnung ein.')
        decisions,links,_,_=state(db); prior=decisions.get(i)
        if not r or not r['cents'] or r['import_status']=='pending_duplicate' and not (prior and prior.get('keep')) or prior and prior['op'] not in ('classify','safe-classify','learn-classify','duplicate') or any(i in (a,b) for a,b,_ in links):
            raise ValueError('Diese Buchung kann nicht als externe Umbuchung bestätigt werden.')
        return dict(op=op,ids=[i],own_account=note)
    actual='transfer' if op=='manual-transfer' else d['kind']
    if actual not in ('transfer','refund','reversal','none'): raise ValueError('Ungültige Beziehung.')
    open_pairs={(p['a'],p['b'],p['kind']):p for p in view['pairs']}
    seed=None
    if op=='learn-relationship':
        preview=learning_preview(db,view)
        if not preview or preview['op']!=op or preview['kind']!=actual: raise ValueError('Vorschau hat sich geändert.')
        requested={tuple(p) for p in d['pairs']}
        allowed={(p['a'],p['b'],p['kind']) for p in preview['pairs']}
        if not requested or not requested<=allowed: raise ValueError('Auswahl hat sich geändert.')
        chosen=[(a,b) for a,b,_ in sorted(requested)]
    elif op=='manual-transfer':
        a,b=int(d['id']),int(d['other'])
        if a==b or a not in rows or b not in rows: raise ValueError('Gegenbuchung ungültig.')
        chosen=[(a,b) if rows[a]['cents']<0 else (b,a)]
    else:
        key=(int(d['a']),int(d['b']),d['proposed'])
        seed=open_pairs.get(key)
        if not seed: raise ValueError('Dieser Vorschlag ist nicht mehr offen.')
        a,b=key[:2]; other=int(d.get('other') or b)
        if other!=b:
            if actual=='none' or other not in rows or rows[other]['cents']<=0: raise ValueError('Andere Gutschrift ungültig.')
            b=other
        chosen=[(a,b)]
    decisions,links,_,_=state(db); ids=set(); events=[]
    occupied={i for a,b,k in links for i in ((b,) if k=='refund' else (a,b))}
    occupied.update(i for i,d in decisions.items() if d['op']=='external-transfer')
    refunded=Counter()
    for a,b,k in links:
        if k=='refund': refunded[a]+=rows[b]['cents']
    for a,b in chosen:
        x,y=rows[a],rows[b]
        if actual!='none':
            def open_for_link(i):
                dec=decisions.get(i,{})
                return i not in occupied and (not dec or dec['op']=='duplicate' and dec['keep'] or op=='manual-transfer' and dec['op'] in ('classify','safe-classify','learn-classify')) and (rows[i]['import_status']=='active' or dec.get('keep'))
            if decisions.get(a,{}).get('op')=='duplicate' and not decisions[a]['keep']:
                raise ValueError('Die Belastung wurde als Dublette ausgeschlossen.')
            if not open_for_link(b) or (actual!='refund' and (not open_for_link(a) or refunded[a])) or a in occupied:
                raise ValueError('Mindestens eine Buchung ist bereits entschieden oder verknüpft.')
            if x['cents']>=0 or y['cents']<=0: raise ValueError('Belastung und Gutschrift erforderlich.')
            if actual=='transfer' and (x['account']==y['account'] or x['cents']!=-y['cents']):
                raise ValueError('Eine interne Umbuchung braucht zwei verschiedene Konten und exakt passende Beträge.')
            if actual=='reversal' and (x['account']!=y['account'] or x['cents']!=-y['cents']):
                raise ValueError('Ein Storno im Prototyp braucht dasselbe Konto und gleich hohe Gegenbeträge. Teilbeträge als Erstattung prüfen.')
            if actual=='refund' and refunded[a]+y['cents']>-x['cents']:
                raise ValueError('Erstattungen übersteigen die ursprüngliche Belastung.')
            ids.add(b); occupied.add(b)
            if actual=='refund': refunded[a]+=y['cents']
            else: ids.add(a); occupied.add(a)
        events.append(dict(a=a,b=b,kind=actual))
    # When choosing a different counterpart, record rejection of the original edge in the same action.
    if seed and chosen[0]!=(seed['a'],seed['b']):
        events.append(dict(a=seed['a'],b=seed['b'],kind='none'))
        seed=None
    return dict(op='relationship-review',ids=sorted(ids),pairs=events,seed=seed,kind=actual)
