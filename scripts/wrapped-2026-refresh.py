"""Refresh public/UFAwrapped2026/data.json from the UFA Analysis attendance DB.

Usage: python scripts/wrapped-2026-refresh.py <ufa.sqlite> <data.json> <summary.json>
  ufa.sqlite   UFA Analysis/dist/ufa.sqlite (pickup attendance = the payment records)
  data.json    rewritten in place
  summary.json Google Sheets API response for 'Summary Sheet' (for pending balances)

Attendance-derived fields are recomputed; chat-derived fields (persona, msgs, sign-up speed,
same-team mate, chat awards) are kept, because ufa.sqlite's chat stops in June 2026.
"""
import csv, json, re, sqlite3, sys, itertools
from pathlib import Path
from collections import Counter, defaultdict

DB, OUT, SUMMARY = sys.argv[1:4]
END = '2026-12-08'
# Non-pickup frisbee days, for the "days of frisbee" stat only: League Season 1 fixtures
# (data/league-2026.json on the league branch) and Disc Wars 26 (27-28 Nov).
OTHER_DAYS = {'2026-04-03', '2026-04-10', '2026-04-17', '2026-04-24', '2026-05-01', '2026-05-02',
              '2026-05-05', '2026-05-12', '2026-05-22', '2026-05-27', '2026-07-29', '2026-11-27', '2026-11-28'}
MON = 'Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split()

W = json.load(open(OUT, encoding='utf-8'))
G = W['group']
c = sqlite3.connect(f'file:{DB}?mode=ro', uri=True)
alias = {a.strip().lower(): n for a, n in c.execute('select al.alias, p.canonical_name from aliases al join people p using(person_id)')}
# drop sheet notes like "(New)", "(FVM)", "(11 years)" and the 🆕 marker
clean = lambda n: re.sub(r'\s*\(.*?\)|🆕', '', n).strip(' ⁠')
canon = lambda n: (lambda c: clean(alias[c.lower()]) if c.lower() in alias else c[:1].upper() + c[1:])(clean(n))
rows = c.execute("""select coalesce(p.canonical_name, a.name), a.date from attendance a
  left join people p using(person_id) where a.date <= ?""", (END,)).fetchall()
# Non-paying attendees (first-timers, guests, juniors) are named only in Session Input's 'New Person' column.
sheet = csv.DictReader(open(Path(DB).parent / 'raw' / 'Session Input.csv', encoding='utf-8'))
rows += [(n, r['Date'][:10]) for r in sheet if r['Date'] and r['Date'][:10] <= END for n in r['New Person'].split(',') if n.strip()]
# Real Pax = paying + non-paying bodies, including guests nobody wrote a name for.
sess = {d: (w, int(rp)) for d, w, rp in c.execute('select date, weekday, real_pax from sessions where date <= ?', (END,))}

# Distinct person-days: a player paying for guests appears several times on one date.
att, alltime, first = defaultdict(set), defaultdict(set), {}
pres = defaultdict(set)
for n, d in rows:
    n = canon(n)
    if len(n) < 2 or '+' in n: continue  # "Raunaq+1", "E": unnamed guests, still counted in Real Pax
    alltime[n].add(d)
    first[n] = min(first.get(n, d), d)
    if d >= '2026-01-01':
        att[n].add(d); pres[d].add(n)
s25 = {n: sum(1 for d in alltime[n] if d.startswith('2025')) for n in alltime}
D = sorted(pres); N = len(D)
wday = {d: sess[d][0] for d in D}
named = Counter(d for v in alltime.values() for d in v)
pax = lambda d: max(sess.get(d, (None, 0))[1], named[d])  # the sheet's Real Pax is sometimes 1-2 under the names
size = {d: pax(d) for d in D}
s = {n: len(v) for n, v in att.items()}
rank = {n: 1 + sum(m > s[n] for m in s.values()) for n in s}

def streak(n):
    best = cur = 0
    for d in D:
        cur = cur + 1 if d in att[n] else 0
        best = max(best, cur)
    return best

pairs = Counter()
for d in D:
    for a, b in itertools.combinations(sorted(pres[d]), 2): pairs[(a, b)] += 1
pair = lambda a, b: pairs[tuple(sorted((a, b)))]

pending = {r[1]: float(r[2]) for r in json.load(open(SUMMARY, encoding='utf-8'))['values'][1:] if len(r) > 2 and r[1]}

# ---- players -------------------------------------------------------------------------------
old = {p['n']: p for p in W['players']}
WHY = {'Debut': 'Your first year on the turf. Welcome to the family!',
       'Sequel': 'Took 2025 off, came back for the sequel. Missed you.',
       'Consistent': 'Week in, week out. The backbone of the turf.', 'Chill': 'Plays when the vibe is right. Respect.'}
NEW = dict(mate=None, mateN=0, speedLabel=None, delay=None, clock=None, firstN=0, msgs=0,
           persona='The Lurker', personaWhy='Reads everything, says nothing. Mysterious.', emoji=None)
players = []
for n in sorted(att, key=str.lower):
    p = dict(old.get(n) or {'n': n, **NEW})
    twin = max((m for m in att if m != n), key=lambda m: (pair(n, m), s[m]))
    months = Counter(int(d[5:7]) for d in att[n])
    p.update(s=s[n], rank=rank[n], s25=s25.get(n, 0), all=len(alltime[n]), first=first[n],
             rookie=first[n] >= '2026-01-01', streak=streak(n), duo=twin, duoN=pair(n, twin),
             tue=sum(wday[d] == 'Tuesday' for d in att[n]), fri=sum(wday[d] == 'Friday' for d in att[n]),
             month=max(months, key=lambda m: (months[m], -m)), anchor=sum(size[d] <= 15 for d in att[n]),
             pending=round(pending.get(n, 0), 2))
    if p.get('emoji') == '✨': p['emoji'] = None  # ✨ is in every sign-up list template, not anyone's favourite
    w = old[n]['word'] if n in old else None
    # Attendance words must still hold now that non-paying visits count (a free 2025 trial ends a 2026 'Debut').
    holds = {'Debut': p['rookie'], 'Sequel': not p['s25'] and not p['rookie'], 'Level Up': p['s'] > p['s25'] and not p['rookie']}
    if w is None or not holds.get(w, True) or (p['rookie'] and w != 'Debut'):
        w = 'Debut' if p['rookie'] else 'Sequel' if not p['s25'] else 'Level Up' if p['s'] > p['s25'] else 'Consistent' if p['s'] >= 15 else 'Chill'
        p['word'], p['wordWhy'] = w, WHY.get(w, '')
    if w == 'Level Up': p['wordWhy'] = f"{p['s'] - p['s25']} more sessions than 2025."
    if w == 'Unstoppable': p['wordWhy'] = f"{p['streak']} sessions in a row. Rain, ferries, nothing stopped you."
    if w == 'Legendary': p['wordWhy'] = f'Top 5 attendance out of {len(att)} players.'
    players.append(p)

# word rules that attendance can break: report, don't silently rewrite
for p in players:
    bad = (p['word'] == 'Level Up' and p['s'] <= p['s25']) or (p['word'] == 'Legendary' and p['rank'] > 5) or \
          (p['word'] == 'Debut' and not p['rookie']) or (p['word'] == 'Sequel' and (p['s25'] or p['rookie']))
    if bad: print('word check:', p['n'], p['word'], p['s'], p['s25'], p['rank'], file=sys.stderr)

# ---- club numbers --------------------------------------------------------------------------
years = {}
for y in ('2024', '2025', '2026'):
    ds = sorted({d for v in alltime.values() for d in v if d.startswith(y)})
    tot = [pax(d) for d in ds]
    years[y] = {'sessions': len(ds), 'players': sum(any(d.startswith(y) for d in v) for v in alltime.values()),
                'avg': round(sum(tot) / len(ds), 1), 'total': sum(tot)}
heat = []
for m in range(1, 13):
    ds = [d for d in D if int(d[5:7]) == m]
    heat.append({'avg': round(sum(size[d] for d in ds) / len(ds), 1) if ds else 0, 'n': len(ds), 's': [[d, size[d]] for d in ds]})
days = len(set(D) | OTHER_DAYS)
tues = [d for d in D if wday[d] == 'Tuesday']; fris = [d for d in D if wday[d] == 'Friday']
G.update(
    years=years,
    heat=heat, days=days, minutes=days * 180, lastdate=D[-1],
    lowest=min(([d, size[d]] for d in D), key=lambda x: x[1]), biggest=max(([d, size[d]] for d in D), key=lambda x: x[1]),
    tue=[len(tues), round(sum(size[d] for d in tues) / len(tues), 1)], fri=[len(fris), round(sum(size[d] for d in fris) / len(fris), 1)],
    rookies26=sum(p['rookie'] for p in players),
    top=[[n, s[n]] for n in sorted(s, key=lambda n: (-s[n], n))[:10]],
    streaks=[[p['n'], p['streak']] for p in sorted(players, key=lambda p: (-p['streak'], p['n']))[:10]],
    words=[list(x) for x in Counter(p['word'] for p in players).most_common()],
    personas=[list(x) for x in Counter(p['persona'] for p in players).most_common()],
)

# ---- leaderboards --------------------------------------------------------------------------
by = lambda f, k=5, keep=lambda n: True: sorted((n for n in att if keep(n)), key=lambda n: (-f(n), n))[:k]
def once(items, names, k=5):
    """Each player appears at most once, so one regular can't fill a pair board."""
    seen, out = set(), []
    for it in items:
        ns = names(it)
        if seen & set(ns): continue
        seen |= set(ns); out.append(it)
        if len(out) == k: break
    return out

rook = {n for n in att if first[n] >= '2026-01-01'}
welcome = Counter(m for n in rook for m in pres[first[n]] - rook)
twins = once(pairs.most_common(), lambda t: t[0])
chem = once(sorted(((v * N / (s[a] * s[b]), a, b, v) for (a, b), v in pairs.items() if v >= 12), reverse=True), lambda t: t[1:3])
shadow = once(sorted(((pair(a, b) / s[a], a, b) for a in att for b in att if a != b and s[a] >= 15), reverse=True), lambda t: t[1:3])
core = sorted(n for n in att if s[n] >= 25)
trio = Counter(t for d in D for t in itertools.combinations(sorted(pres[d] & set(core)), 3))
trios = once(trio.most_common(), lambda t: t[0], 3)
ships = once(sorted((pair(a, b) * N / (s[a] * s[b]), a, b) for a, b in itertools.combinations(core, 2)), lambda t: t[1:3])
ram = {d for d in D if '2026-02-18' <= d <= '2026-03-19'}
share = lambda day: (lambda n: sum(wday[d] == day for d in att[n]) / s[n])
row = lambda names, val, sep=None: [list(names), val] + ([sep] if sep else [])
ranked = lambda f, fmt=str, **kw: [row([n], fmt(f(n))) for n in by(f, **kw)]
small = lambda n: sum(size[d] <= 15 for d in att[n])
monsoon = lambda n: sum('06' <= d[5:7] <= '10' for d in att[n])
surge = lambda n: sum(d >= '2026-07' for d in att[n]) * 2 - s[n]

boards = [
    {'t': 'The regulars', 'boards': [
        {'t': 'Most sessions', 'd': 'Turned up the most in 2026.', 'rows': [row([n], str(v)) for n, v in G['top']]},
        {'t': 'Longest streaks', 'd': 'Sessions in a row without missing one.', 'rows': [row([n], f'{v} in a row') for n, v in G['streaks']]},
        {'t': 'Three years running', 'd': 'All-time sessions since our records began in 2024.',
         'rows': ranked(lambda n: len(alltime[n]))},
        {'t': 'Small-crowd heroes', 'd': 'Came when 15 or fewer turned up.', 'rows': ranked(small)},
        {'t': 'Monsoon warriors', 'd': 'Sessions in the rainy months, June to October.', 'rows': ranked(monsoon)},
        {'t': 'Ramadan regulars', 'd': f'Kept playing through Ramadan ({len(ram)} sessions).', 'rows': ranked(lambda n: len(att[n] & ram), lambda v: f'{v} of {len(ram)}')},
    ]},
    {'t': 'Better together', 'boards': [
        {'t': 'Frisbee twins', 'd': 'Most sessions on the turf together. Everyone appears once.', 'rows': [row(t[0], f'{t[1]} together') for t in twins]},
        {'t': 'Dynamic duos · same team', 'd': "Most often on the same side when teams were picked in the chat.", 'rows': [row(r[:2], f'{r[2]}×') for r in G['duos']]},
        {'t': 'Chemistry', 'd': 'Together far more often than chance would give two players who come this often.', 'rows': [row(t[1:3], f'{t[0]:.1f}× chance') for t in chem]},
        {'t': 'The shadow', 'd': 'When the first one plays, the second is almost always there.', 'rows': [row(t[1:3], f'{pair(t[1], t[2])} of {s[t[1]]}', '→') for t in shadow]},
        {'t': 'Ride-or-die trios', 'd': 'Three regulars, same turf, again and again.', 'rows': [row(t[0], f'{t[1]} together') for t in trios]},
        {'t': 'Ships in the night', 'd': 'Two regulars who somehow rarely play on the same day.', 'rows': [row(t[1:3], f'{pair(t[1], t[2])}× (chance says {s[t[1]] * s[t[2]] / N:.0f})') for t in ships]},
    ]},
    {'t': 'Class of 2026', 'boards': [
        {'t': 'Rookie of the year', 'd': 'Most sessions in a first year on the turf.', 'rows': [row([n], f'{s[n]} · since {MON[int(first[n][5:7]) - 1]}') for n in by(lambda n: s[n], keep=lambda n: n in rook)]},
        {'t': 'Welcome committee', 'd': f"On the turf for the most first sessions of this year's {len(rook)} new players.", 'rows': [row([n], f'{v} debuts') for n, v in welcome.most_common(5)]},
        {'t': 'Glow-up', 'd': 'Biggest jump on 2025.', 'rows': [row([n], f'{s25.get(n, 0)} → {s[n]}') for n in by(lambda n: s[n] - s25.get(n, 0))]},
        {'t': 'Second-half surge', 'd': 'More sessions in July to December than January to June.', 'rows': ranked(surge, lambda v: f'+{v}')},
        {'t': 'Tuesday loyalists', 'd': 'Highest share of Tuesdays, 20+ sessions.', 'rows': ranked(share('Tuesday'), '{:.0%}'.format, keep=lambda n: s[n] >= 20)},
        {'t': 'Friday faithful', 'd': 'Highest share of Fridays, 20+ sessions.', 'rows': ranked(share('Friday'), '{:.0%}'.format, keep=lambda n: s[n] >= 20)},
    ]},
]
G['boards'] = boards
G['badges'] = [
    {'t': 'The 12/12 club', 'd': 'Played in every month of 2026.', 'names': sorted((n for n in att if len({d[5:7] for d in att[n]}) == 12), key=str.lower)},
    {'t': 'Bookends', 'd': f'At the first session ({int(D[0][8:])} {MON[int(D[0][5:7]) - 1]}) and the latest ({int(D[-1][8:])} {MON[int(D[-1][5:7]) - 1]}).', 'names': sorted((n for n in att if D[0] in att[n] and D[-1] in att[n]), key=str.lower)},
]

W['players'], W['total'] = players, len(players)
json.dump(W, open(OUT, 'w', encoding='utf-8', newline='\n'), ensure_ascii=False, separators=(',', ':'))

# self-check
assert all(len(pres[d]) <= size[d] for d in D), [(d, len(pres[d]), size[d]) for d in D if len(pres[d]) > size[d]]
assert all(p['duoN'] <= min(p['s'], s[p['duo']]) for p in players)
assert G['top'][0][1] == max(s.values()) and len(G['heat']) == 12 and sum(h['n'] for h in heat) == N
print(f"{N} sessions, {len(players)} named players, {G['years']['2026']['total']} attendances, {days} days of frisbee",
      f"| new in 2026: {sum(p['rookie'] for p in players)} | years: {G['years']}")
