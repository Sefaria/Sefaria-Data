"""
Replace the two Margalya Tikkunei Zohar versions directly in Mongo, then relink them.

Runs on your machine and sends short scripts to a pod with `kubectl exec` (no library load, so it is safe
next to gunicorn). Nothing is written without --apply. Order of work:

    db_replace.py ... backup  --dir B            save versions, links, citation markup and linker output
    db_replace.py ... replace --dir B [--apply]  swap the text of each version in one update
    db_replace.py ... relink  --dir B [--apply]  send changed segments to the linker, a few at a time
    db_replace.py ... tidy    --dir B [--apply]  put back / remove the few links the linker gets wrong
    db_replace.py ... check   --dir B            text, citation markup and links, compared with the backup
    db_replace.py ... rollback --dir B [--links] [--apply]

Common options: --context (kubectl), --pod, --expect-db (refuses to run against any other database).

Safeguards
  * The swap is a compare-and-swap: Mongo only applies it if the stored text is still exactly the backup's.
  * It refuses any change in the number of segments. All versions of the book share segment numbers, and
    equal counts also mean VersionState and the table of contents need no refresh.
  * `_id`, lock and every other version field are left alone.
  * A worker that dies drops its jobs silently, so relink polls each job's result and resends lost ones.
    Progress is kept in B/relink_state.json; re-running continues where it stopped.

Unlike the API, this writes no edit-history records.
"""
import argparse
import base64
import gzip
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TITLE = 'Tikkunei Zohar'
VTITLES = {'he': 'Constantinople, 1740',
           'en': 'Tiqqunei ha-Zohar, trans. by David Solomon. Margalya Press; Melbourne, 2024'}
MARK = '@@RESULT '

# Corrections after relinking, found by reviewing every link the rehearsal added or removed.
# Links from another book that names no page ("in the Tikkunim"), which the relinker drops as unsupported:
KEEP_LINKS = [['Peri Tzadik, Sukkot 20:1', 'Tikkunei Zohar 29a:15']]
# Text the linker misreads as a citation: (segment, language, text, what it was read as)
FALSE_CITATIONS = [('Tikkunei Zohar 42b:5', 'he', 'וס״א', 'Tikkunei Zohar 61')]  # "another version"

# ------------------------------------------------------------------ code that runs in the pod

REMOTE_HEAD = r'''
import base64, gzip, json, os, sys
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "sefaria.settings")
sys.path.insert(0, "/app")
A = json.loads(gzip.decompress(base64.b64decode(DATA)))
def out(x):
    from bson import json_util
    print("@@RESULT " + base64.b64encode(gzip.compress(json_util.dumps(x).encode())).decode(), flush=True)
def get_db():
    from sefaria.system.database import db
    assert db.name == A["expect_db"], "connected to %r, expected %r" % (db.name, A["expect_db"])
    return db
'''

REMOTE = {
    'backup': r'''
db = get_db()
rx = {"$regex": "^" + A["title"]}
r = {"versions": [], "db": db.name}
for lang, vt in A["vtitles"].items():
    docs = list(db.texts.find({"title": A["title"], "versionTitle": vt, "language": lang}))
    assert len(docs) == 1, (lang, len(docs))
    r["versions"] += docs
# two anchored prefix queries: an unanchored or alternated regex would scan every link
r["links"] = list(db.links.find({"refs": rx}))
for c in ("marked_up_text_chunks", "linker_output"):
    r[c] = list(db[c].find({"ref": rx, "versionTitle": {"$in": list(A["vtitles"].values())}}))
r["other_markup"] = list(db.marked_up_text_chunks.find({"ref": rx, "versionTitle": {"$nin": list(A["vtitles"].values())}}))
out(r)
''',
    'swap': r'''
from bson import ObjectId, json_util
db = get_db()
res = []
# check every version before changing any
if not all(db.texts.count_documents({"_id": ObjectId(j["_id"]), "title": A["title"], "chapter": j["old"]}) for j in A["jobs"]):
    A["apply"] = False
for j in A["jobs"]:
    q = {"_id": ObjectId(j["_id"]), "title": A["title"], "chapter": j["old"]}
    if A["apply"]:
        x = db.texts.update_one(q, {"$set": {"chapter": j["new"]}})
        res.append({"lang": j["lang"], "matched": x.matched_count, "modified": x.modified_count})
    else:
        res.append({"lang": j["lang"], "matched": db.texts.count_documents(q)})
if A["apply"] and all(x["matched"] for x in res):
    n = 0
    for ref, lang, vt in A["reindex"]:
        d = {"ref": ref, "lang": lang, "version": vt, "type": "ref"}
        n += db.index_queue.update_one(d, {"$setOnInsert": d}, upsert=True).upserted_id is not None
    from sefaria.system.varnish.common import ban_url
    from sefaria.settings import USE_VARNISH
    if USE_VARNISH:
        ban_url("/api/(v3/)?(texts|links|related)/" + A["title"].replace(" ", "_"))
    res.append({"queued_for_search": n, "varnish": bool(USE_VARNISH)})
out(res)
''',
    'restore': r'''
from bson import json_util
opts = json_util.JSONOptions(tz_aware=False)
db = get_db()
rx = {"$regex": "^" + A["title"]}
res = {}
for c, q in (("links", {"refs": rx}),
             ("marked_up_text_chunks", {"ref": rx, "versionTitle": {"$in": list(A["vtitles"].values())}}),
             ("linker_output", {"ref": rx, "versionTitle": {"$in": list(A["vtitles"].values())}})):
    want = {d["_id"]: d for d in json_util.loads(json.dumps(A[c]), json_options=opts)}
    have = {d["_id"]: d for d in db[c].find(q)}
    extra = [i for i in have if i not in want]
    fix = [d for i, d in want.items() if have.get(i) != d]
    res[c] = {"backup": len(want), "now": len(have), "remove": len(extra), "put_back": len(fix)}
    if A["apply"]:
        # removals first: links has a unique index on its ref pair
        if extra: db[c].delete_many({"_id": {"$in": extra}})
        moved = [d["_id"] for d in fix if d["_id"] in have]
        if moved: db[c].delete_many({"_id": {"$in": moved}})
        if fix: db[c].insert_many(fix)
if A["apply"]:
    from sefaria.system.varnish.common import ban_url
    from sefaria.settings import USE_VARNISH
    if USE_VARNISH: ban_url("/api/(links|related)/" + A["title"].replace(" ", "_"))
out(res)
''',
    'tidy': r'''
from bson import json_util
db = get_db()
res = []
opts = json_util.JSONOptions(tz_aware=False)
for l in json_util.loads(json.dumps(A["keep"]), json_options=opts):
    missing = not db.links.find_one({"refs": {"$all": l["refs"]}})
    res.append(["put back" if missing else "already there", l["refs"]])
    if missing and A["apply"]: db.links.insert_one(l)
for ref, lang, text, target in A["false"]:
    q = {"ref": ref, "language": lang, "versionTitle": A["vtitles"][lang]}
    for c in ("marked_up_text_chunks", "linker_output"):
        d = db[c].find_one(q)
        hit = [x for x in (d or {"spans": []})["spans"] if x.get("text") == text and x.get("ref") == target and not x.get("deleted")]
        res.append([c, ref, text, len(hit)])
        # "deleted" is the flag the linker admin uses; later relinks respect it
        for x in hit: x["deleted"] = True
        if hit and A["apply"]: db[c].update_one({"_id": d["_id"]}, {"$set": {"spans": d["spans"]}})
    lq = {"refs": {"$all": [ref, target]}, "generated_by": "add_links_from_text"}
    res.append(["false link", ref, target, db.links.count_documents(lq)])
    if A["apply"]: db.links.delete_many(lq)
if A["apply"]:
    from sefaria.system.varnish.common import ban_url
    from sefaria.settings import USE_VARNISH
    if USE_VARNISH: ban_url("/api/(v3/)?(texts|links|related)/" + A["title"].replace(" ", "_"))
out(res)
''',
    'jobs': r'''
import time
from sefaria.settings import CELERY_QUEUES
get_db()
from sefaria.celery_setup.app import app
queue = CELERY_QUEUES["tasks"]
sent = {}
for j in A["send"]:
    # this task name stores its result (the *_ignore_result one does not), so completion can be checked
    sent[j["key"]] = app.send_task("linker.link_segment_with_worker", args=(j["args"],), queue=queue).id
open_, done = dict(A["poll"], **sent), {}
end = time.time() + A["wait"]
while True:
    for k, tid in list(open_.items()):
        r = app.AsyncResult(tid)
        if r.ready():
            done[k] = {"state": r.state, "error": None if r.successful() else repr(r.result)[:300]}
            del open_[k]
    if time.time() > end or len(open_) <= A["low"]: break
    time.sleep(2)
with app.connection_for_read() as c:
    depth = c.default_channel.client.llen(queue)
out({"sent": sent, "done": done, "queue": queue, "depth": depth})
''',
}


class Pod:
    def __init__(self, a):
        self.a = a

    def run(self, name, timeout=300, **data):
        data.update(expect_db=self.a.expect_db, title=TITLE, vtitles=VTITLES)
        blob = base64.b64encode(gzip.compress(json.dumps(data, ensure_ascii=False).encode())).decode()
        src = f'DATA = "{blob}"\n' + REMOTE_HEAD + REMOTE[name]
        cmd = ['kubectl', '--context', self.a.context, '-n', 'default', 'exec', '-i', self.a.pod, '-c', self.a.container,
               '--', 'python', '-']
        p = subprocess.run(cmd, input=src.encode(), capture_output=True, timeout=timeout)
        for line in p.stdout.decode(errors='replace').splitlines():
            if line.startswith(MARK):
                return json.loads(gzip.decompress(base64.b64decode(line[len(MARK):])))
        raise RuntimeError(f'{name} failed in {self.a.pod}: ' + p.stderr.decode(errors='replace')[-1500:])


# ------------------------------------------------------------------ helpers

def daf_index(daf):
    m = re.fullmatch(r'(\d+)([ab])', daf)
    return (int(m[1]) - 1) * 2 + (m[2] == 'b')


def daf_name(i):
    return f'{i // 2 + 1}{"ab"[i % 2]}'


def load(path):
    with (gzip.open if path.endswith('.gz') else open)(path, 'rt') as fp:
        return json.load(fp)


def save(path, obj):
    tmp = path + '.tmp'
    with (gzip.open if path.endswith('.gz') else open)(tmp, 'wt') as fp:
        json.dump(obj, fp, ensure_ascii=False)
    os.replace(tmp, path)


def backup(a):
    return load(os.path.join(a.dir, 'backup.json.gz'))


def new_chapters(a, bak):
    """{lang: (backup doc, new chapter)}; stops if any daf's segment count would change."""
    res = {}
    for v in bak['versions']:
        lang = v['language']
        dapim = load(os.path.join(a.payloads, f'payload_{lang}.json'))['dapim']
        new = [list(d) for d in v['chapter']]
        for daf, segs in dapim.items():
            i = daf_index(daf)
            old = len(new[i]) if i < len(new) else 0
            if old != len(segs):
                raise SystemExit(f'{lang} {daf}: {old} segments stored, {len(segs)} in the payload. '
                                 'Segment numbers are shared with other versions and links; nothing written.')
            new[i] = segs
        res[lang] = (v, new)
    return res


def changed_segments(a, bak):
    for lang, (v, new) in new_chapters(a, bak).items():
        for i, (o, n) in enumerate(zip(v['chapter'], new)):
            for k, (x, y) in enumerate(zip(o, n)):
                if x != y:
                    yield f'{TITLE} {daf_name(i)}:{k + 1}', lang, y


def stale_spans(doc, text):
    return [s for s in doc['spans'] if not s.get('deleted') and text[s['charRange'][0]:s['charRange'][1]] != s['text']]


# ------------------------------------------------------------------ commands

def cmd_backup(a, pod):
    path = os.path.join(a.dir, 'backup.json.gz')
    if os.path.exists(path):
        raise SystemExit(f'{path} exists; use a new --dir')
    os.makedirs(a.dir, exist_ok=True)
    b = pod.run('backup')
    save(path, b)
    print(f'{b["db"]}:', {k: len(v) for k, v in b.items() if isinstance(v, list)}, '->', path)


def swap(a, pod, jobs, changed):
    r = pod.run('swap', jobs=jobs, apply=a.apply, reindex=[[ref, l, VTITLES[l]] for ref, l, _ in changed])
    if not all(x.get('matched', 1) for x in r):
        raise SystemExit(f'REFUSED, nothing changed: a stored text is not what this backup folder expects. {r}')
    print('APPLIED' if a.apply else 'dry run', r)


def cmd_replace(a, pod):
    bak = backup(a)
    jobs = [{'lang': l, '_id': v['_id']['$oid'], 'old': v['chapter'], 'new': new}
            for l, (v, new) in new_chapters(a, bak).items()]
    ch = list(changed_segments(a, bak))
    print({l: sum(1 for c in ch if c[1] == l) for l in VTITLES}, 'segments change; segment counts identical')
    swap(a, pod, jobs, ch)


def cmd_rollback(a, pod):
    bak = backup(a)
    jobs = [{'lang': l, '_id': v['_id']['$oid'], 'old': new, 'new': v['chapter']}
            for l, (v, new) in new_chapters(a, bak).items()]
    swap(a, pod, jobs, changed_segments(a, bak))
    if a.links:
        print('links and markup:', pod.run('restore', apply=a.apply, links=bak['links'],
              marked_up_text_chunks=bak['marked_up_text_chunks'], linker_output=bak['linker_output']))


def cmd_relink(a, pod):
    path = os.path.join(a.dir, 'relink_state.json')
    st = load(path) if os.path.exists(path) else {'done': {}, 'open': {}, 'tries': {}}
    only = set(a.dapim.split(',')) if a.dapim else None
    jobs = {f'{l}|{ref}': {'ref': ref, 'text': t, 'lang': l, 'vtitle': VTITLES[l], 'user_id': a.user, 'kwargs': {}}
            for ref, l, t in changed_segments(a, backup(a)) if not only or ref.split(' ')[-1].split(':')[0] in only}
    todo = [k for k in jobs if k not in st['done'] and k not in st['open']]
    print(f'{len(jobs)} segments to relink, {len(jobs) - len(todo) - sum(k in jobs for k in st["open"])} already done')
    if not a.apply:
        return
    t0 = last = time.time()
    fails = 0
    while todo or st['open']:
        now = time.time()
        for k, o in list(st['open'].items()):   # no result in time: the worker died with it
            if now - o['at'] > a.lost_after * 60:
                del st['open'][k]
                if st['tries'].get(k, 0) >= 3:
                    st['done'][k] = {'state': 'LOST', 'error': 'no result after 3 tries'}
                else:
                    todo.append(k)
        send, todo = todo[:max(0, a.window - len(st['open']))], todo[max(0, a.window - len(st['open'])):]
        try:
            r = pod.run('jobs', send=[{'key': k, 'args': jobs[k]} for k in send],
                        poll={k: o['id'] for k, o in st['open'].items()}, wait=45, low=a.window // 2 if todo else 0)
        except (RuntimeError, subprocess.TimeoutExpired) as e:   # dropped connection; relinking twice is harmless
            fails += 1
            print(f'connection problem {fails}: {str(e)[-200:]}', flush=True)
            if fails >= 5:
                raise SystemExit('Stopped after 5 failures in a row. Progress is saved; run the same command again.')
            todo = send + todo
            time.sleep(15)
            continue
        fails = 0
        for k, tid in r['sent'].items():
            st['open'][k] = {'id': tid, 'at': now}
            st['tries'][k] = st['tries'].get(k, 0) + 1
        for k, d in r['done'].items():
            st['open'].pop(k, None)
            st['done'][k] = d
        save(path, st)
        if time.time() - last > 60 or not (todo or st['open']):
            last = time.time()
            print(f'{len(st["done"])} done, {len(st["open"])} out, {len(todo)} left, '
                  f'{r["queue"]} depth {r["depth"]}, {last - t0:.0f}s', flush=True)
    bad = {k: d for k, d in st['done'].items() if d['state'] != 'SUCCESS'}
    print(f'finished: {len(st["done"]) - len(bad)} ok, {len(bad)} not ok, '
          f'{sum(v > 1 for v in st["tries"].values())} sent more than once')
    for k, d in list(bad.items())[:20]:
        print('  ', k, d)


def cmd_tidy(a, pod):
    links = {tuple(sorted(l['refs'])): l for l in backup(a)['links']}
    keep = [links[tuple(sorted(p))] for p in KEEP_LINKS if tuple(sorted(p)) in links]
    for row in pod.run('tidy', apply=a.apply, keep=keep, false=FALSE_CITATIONS):
        print('  ', row)
    print('APPLIED' if a.apply else 'dry run')


def cmd_check(a, pod):
    bak, now = backup(a), pod.run('backup')
    want = new_chapters(a, bak)
    only = set(a.dapim.split(',')) if a.dapim else None
    in_scope = lambda ref: not only or ref.split(' ')[-1].split(':')[0] in only
    text = {}
    for v in now['versions']:
        l = v['language']
        old, new = want[l]
        state = 'NEW' if v['chapter'] == new else 'OLD (backup)' if v['chapter'] == old['chapter'] else 'NEITHER'
        meta = {k: x for k, x in v.items() if k != 'chapter'} == {k: x for k, x in old.items() if k != 'chapter'}
        print(f'{l}: text is {state}; other fields unchanged: {meta}; status {v.get("status")}')
        for i, d in enumerate(v['chapter']):
            for k, s in enumerate(d):
                text[l, f'{TITLE} {daf_name(i)}:{k + 1}'] = s
    mu = {(d['language'], d['ref']): d for d in now['marked_up_text_chunks']}
    stale = sorted(k for k, d in mu.items() if in_scope(k[1]) and stale_spans(d, text.get(k, '')))
    print(f'citation markup: {len(mu)} segments (backup {len(bak["marked_up_text_chunks"])}); '
          f'out of date in {len(stale)}: {stale[:8]}')
    missed = [(r, m) for (l, r), s in text.items() if l == 'en' and in_scope(r)
              for m in re.findall(r'\(((?:[1-3] )?[A-Z][a-zḥ]+\. \d+:\d+)[^)]*\)', re.sub(r'<[^>]+>', '', s))
              if not any(m in re.sub(r'<[^>]+>', '', x['text']) or re.sub(r'<[^>]+>', '', x['text']) in m
                         for x in mu.get((l, r), {'spans': []})['spans'])]
    print(f'printed verse references with no citation markup: {len(missed)} {missed[:8]}')
    pair = lambda d: tuple(sorted(d['refs']))
    o, n = {pair(d): d for d in bak['links']}, {pair(d): d for d in now['links']}
    gone, added = [p for p in o if p not in n], [p for p in n if p not in o]
    auto = sum(o[p].get('generated_by') == 'add_links_from_text' for p in gone)
    print(f'links: {len(o)} -> {len(n)}; added {len(added)}, removed {len(gone)} ({len(gone) - auto} of them not from the linker)')
    cited = {(d['ref'], s.get('ref')) for d in now['marked_up_text_chunks'] + now['other_markup'] for s in d['spans']}
    print('  added without a citation behind them:',
          sum(not any((x, y) in cited for x, y in (p, p[::-1])) for p in added if len(p) == 2))
    ours = {(d['ref'], s.get('ref')) for d in bak['marked_up_text_chunks'] + bak['other_markup'] for s in d['spans']}
    inbound = [p for p in gone if len(p) == 2 and not any((x, y) in ours for x, y in (p, p[::-1]))]
    print(f'  removed, but never cited by our own text, so review by hand: {inbound}')
    selfl = [p for p in added if all(r.startswith(TITLE) for r in p)]
    print(f'  added links from the book to itself, often misreadings: {selfl}')
    save(os.path.join(a.dir, 'link_changes.json'), {'added': added, 'removed': gone})


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--context', required=True)
    ap.add_argument('--pod', required=True)
    ap.add_argument('--container', default='web')
    ap.add_argument('--expect-db', required=True)
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name in ('backup', 'replace', 'relink', 'tidy', 'check', 'rollback'):
        p = sub.add_parser(name)
        p.add_argument('--dir', required=True, help='backup folder')
        p.add_argument('--payloads', default=os.path.join(HERE, 'payloads'))
        if name in ('replace', 'relink', 'tidy', 'rollback'):
            p.add_argument('--apply', action='store_true')
        if name in ('relink', 'check'):
            p.add_argument('--dapim', help='only these dapim, comma-separated')
        if name == 'relink':
            p.add_argument('--window', type=int, default=7, help='most jobs out at once (default 7)')
            p.add_argument('--lost-after', type=float, default=20, help='minutes before a job counts as lost')
            p.add_argument('--user', type=int, help='user id recorded on link changes')
        if name == 'rollback':
            p.add_argument('--links', action='store_true', help='also restore links, citation markup and linker output')
    a = ap.parse_args()
    globals()[f'cmd_{a.cmd}'](a, Pod(a))


if __name__ == '__main__':
    sys.exit(main())
