"""
Post the Margalya Tikkunei Zohar versions (Hebrew "Constantinople, 1740" and David Solomon's English)
built from the designer's InDesign PDFs by extract_pdf.py.

    extract_pdf.py  PDF -> <out>/extracted.json ({lang: {daf: [segment html]}}) + issues.json
    post_versions.py  extracted.json files (one per volume) -> checks -> payloads -> per-daf POSTs

Endnotes: the PDFs carry the endnote markers but not the notes. Each marker is held as an empty
inline-reference tag, the same convention the live version already uses:

    <i data-commentator="Endnotes" data-label="12" data-order="12"></i>

Sefaria hides these in the reader; they only render (as a superscript) once a commentary whose
collective title is "Endnotes" is posted with links carrying a matching inline_reference. No such
commentary exists on Sefaria today, so nothing shows until the notes arrive. Numbering restarts at 1
in each volume, as on live.

Usage (dry run is the default and touches nothing but the output folder):

    python post_versions.py --volume 2:"../../../../TZ Import Test/out/extracted.json" \\
                            --volume 3:"../../../../TZ Import Test/out3/extracted.json" \\
                            --live "../../../../TZ Import Test/live/live_17a_42a.json" \\
                            --live "../../../../TZ Import Test/live/live_42b_63b.json" \\
                            --out payloads

    # then, to post (API key from SEFARIA_API_KEY or Sefaria-Data/sources/local_settings.py;
    # no Django needed):
    python post_versions.py ... --post --server http://localhost:8000 [--lang en|he|both]
"""
import argparse
import html
import json
import os
import re
import sys
from collections import Counter, defaultdict
from html.parser import HTMLParser

TITLE = 'Tikkunei Zohar'
VERSIONS = {
    'he': {'versionTitle': 'Constantinople, 1740',
           'versionSource': 'https://margalya.com/pages/tz'},
    'en': {'versionTitle': 'Tiqqunei ha-Zohar, trans. by David Solomon. Margalya Press; Melbourne, 2024',
           'versionSource': 'https://margalya.com/products/tz'},
}

IMAGE_BASE = 'https://textimages.sefaria.org/Tikkunei_Zohar'
FIG_RE = re.compile(r'<img src="FIG:([^"]+)">')
LIVE_IMG_RE = re.compile(r'<img src="([^"]+)"[^>]*>')

ENDNOTE_RE = re.compile(r'<i data-commentator="Endnotes" data-label="(\d+)" data-order="(\d+)"></i>')

# Endnote numbers attached to margin verse references are hand-typed in the PDFs and went stale.
# Each repeats an earlier number and sits exactly where a missing number belongs. Corrected here so
# data-order stays unique within a volume; confirm with the designer when the notes file arrives.
ENDNOTE_FIXES = [
    # volume, daf, printed number, which occurrence in the volume, correct number
    (2, '34a', 705, 2, 712),  # on "Ex. 20:21", between 711 and 713
    (3, '49b', 246, 2, 250),  # on "Prov. 20:27", between 249 and 251
    (3, '50a', 272, 2, 277),  # on "Gen. 32:11", between 276 and 278
]
# Stanza breaks the Hebrew page prints but Sefaria keeps inside one segment, because every version of the
# book shares segment numbers. "Tikkunei Zohar - Vocalized" and the existing links use the undivided
# numbering, so splitting here would shift them. daf: first segment of the pair to join.
KEEP_JOINED = {'62b': 3}
STANZA_JOIN = {'he': ' <br> <br>', 'en': ' <br>'}  # as the live text already has it

# Numbers absent from the PDF itself (not an extraction gap).
KNOWN_ENDNOTE_GAPS = {2: {175}}

SANITIZER_TAGS = ("i", "b", "br", "u", "strong", "em", "big", "small", "img", "sup", "sub", "span", "a")
SANITIZER_ATTRS = {  # mirrors sefaria/constants/model.py ALLOWED_*_IN_ABSTRACT_TEXT_RECORD
    'sup': ['class'],
    'span': ['class', 'dir'],
    'i': ['data-overlay', 'data-value', 'data-commentator', 'data-order', 'class', 'data-label', 'dir'],
    'img': ['src', 'alt'],
    'a': ['dir', 'class', 'href', 'data-ref', "data-ven", "data-vhe", 'data-scroll-link'],
}


def daf_key(daf):
    m = re.fullmatch(r'(\d+)([ab])', daf)
    if not m:
        raise ValueError(f'bad daf {daf!r}')
    return int(m.group(1)) * 2 + (m.group(2) == 'b')


def load_volumes(specs):
    vols = []
    for spec in specs:
        num, path = spec.split(':', 1)
        with open(path) as fp:
            data = json.load(fp)
        data['_figdir'] = os.path.join(os.path.dirname(path), 'figures')
        vols.append((int(num), path, data))
    return vols


# ------------------------------------------------------------------ endnotes

def fix_endnotes(vol, data, log):
    """Apply ENDNOTE_FIXES to the English of one volume, walking dapim in reading order."""
    fixes = [f for f in ENDNOTE_FIXES if f[0] == vol]
    seen = Counter()
    for daf, segs in data['en'].items():
        for i, seg in enumerate(segs):
            def repl(m):
                n = int(m.group(1))
                seen[n] += 1
                for _, fdaf, printed, occ, correct in fixes:
                    if n == printed and seen[n] == occ:
                        if daf != fdaf:
                            raise SystemExit(f'vol {vol}: endnote {printed} occurrence {occ} is on {daf}, expected {fdaf}; '
                                             'the PDF changed, so review ENDNOTE_FIXES')
                        log.append(f'vol {vol} {daf}:{i + 1}  endnote {printed} -> {correct}')
                        return f'<i data-commentator="Endnotes" data-label="{correct}" data-order="{correct}"></i>'
                return m.group(0)
            segs[i] = ENDNOTE_RE.sub(repl, seg)
    if len(log) < len(fixes):
        missing = [f for f in fixes if not any(f'endnote {f[2]} -> {f[4]}' in l for l in log)]
        raise SystemExit(f'vol {vol}: endnote fixes not applied: {missing}')


def endnote_problems(vol, data):
    nums = [int(m.group(1)) for segs in data['en'].values() for s in segs for m in ENDNOTE_RE.finditer(s)]
    problems = []
    c = Counter(nums)
    dupes = sorted(n for n, k in c.items() if k > 1)
    gaps = sorted(set(range(1, max(nums) + 1)) - set(nums) - KNOWN_ENDNOTE_GAPS.get(vol, set()))
    order = [(a, b) for a, b in zip(nums, nums[1:]) if b <= a]
    if dupes:
        problems.append(f'vol {vol}: repeated endnote numbers {dupes}')
    if gaps:
        problems.append(f'vol {vol}: missing endnote numbers {gaps}')
    if order:
        problems.append(f'vol {vol}: endnotes out of order at {order[:5]}')
    return nums, problems


def join_segments(merged, log):
    for daf, n in KEEP_JOINED.items():
        if daf not in merged['en']:
            continue
        if not (merged['he'][daf][n - 1].rstrip().endswith('בשכמל״ו.') and merged['he'][daf][n].startswith('בגין')):
            raise SystemExit(f'{daf}:{n}-{n + 1} is not the expected stanza break; review KEEP_JOINED')
        for lang in ('en', 'he'):
            segs = merged[lang][daf]
            segs[n - 1:n + 1] = [segs[n - 1].rstrip() + STANZA_JOIN[lang] + segs[n]]
        log.append(f'{daf}: segments {n} and {n + 1} joined to keep the shared segment numbers')


# ------------------------------------------------------------------ figures

def resolve_figures(vols, merged, live_paths, out_dir):
    """Diagrams come out of extract_pdf.py as <img src="FIG:pNNN-k"> plus a PNG. Where the live text
    has the same number of images in that daf and language, reuse the live image URLs in order (the
    images are already hosted). Otherwise give the figure a new URL and stage its PNG for upload."""
    live = {'en': {}, 'he': {}}
    for p in live_paths:
        with open(p) as fp:
            d = json.load(fp)
        for lang in live:
            live[lang].update(d.get(lang, {}))
    figdir = {}
    for vol, _, data in vols:
        for lang in ('en', 'he'):
            for daf in data[lang]:
                figdir[daf] = (vol, data['_figdir'])
    upload_dir = os.path.join(out_dir, 'images_to_upload')
    reused, new = [], []
    for lang in ('en', 'he'):
        for daf, segs in merged[lang].items():
            ours = [m.group(1) for seg in segs for m in FIG_RE.finditer(seg)]
            if not ours:
                continue
            theirs = [m.group(1) for seg in live[lang].get(daf, []) for m in LIVE_IMG_RE.finditer(seg)]
            vol, fdir = figdir[daf]
            if len(ours) == len(theirs):
                url = dict(zip(ours, theirs))
                reused += [(lang, daf, f, url[f]) for f in ours]
            else:
                url = {f: f'{IMAGE_BASE}/v{vol}_{f}.png' for f in ours}
                os.makedirs(upload_dir, exist_ok=True)
                for f in ours:
                    import shutil
                    shutil.copy(os.path.join(fdir, f'{f}.png'), os.path.join(upload_dir, f'v{vol}_{f}.png'))
                new += [(lang, daf, f, url[f], len(theirs)) for f in ours]
            merged[lang][daf] = [FIG_RE.sub(lambda m: f'<img src="{url[m.group(1)]}">', seg) for seg in segs]
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'figure_map.json'), 'w') as fp:
        json.dump([{'lang': l, 'daf': d, 'figure': f, 'url': u, 'png': os.path.join(figdir[d][1], f + '.png')}
                   for l, d, f, u in reused] +
                  [{'lang': l, 'daf': d, 'figure': f, 'url': u, 'png': os.path.join(figdir[d][1], f + '.png'), 'new': True}
                   for l, d, f, u, _ in new], fp, indent=1)
    return reused, new


# ------------------------------------------------------------------ checks

class TagBalance(HTMLParser):
    VOID = {'br', 'img'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f'unexpected </{tag}>')
        else:
            self.stack.pop()


def tag_errors(seg):
    p = TagBalance()
    p.feed(seg)
    p.close()
    return p.errors + [f'unclosed <{t}>' for t in p.stack]


def sanitizer_changes(seg):
    """Would Sefaria's bleach pass change this segment? Returns None if bleach isn't installed."""
    try:
        import bleach
    except ImportError:
        return None
    cleaned = bleach.clean(seg, tags=SANITIZER_TAGS, attributes=SANITIZER_ATTRS)
    norm = lambda s: html.unescape(re.sub(r'<br\s*/?>', '<br>', s))
    return None if norm(cleaned) == norm(seg) else cleaned


def structure_warnings(en):
    """Notes and references that parse but look wrong; each needs a look at the PDF."""
    out = []
    for daf, segs in en.items():
        for i, seg in enumerate(segs):
            ref = f'{daf}:{i + 1} (en)'
            for m in re.finditer(r'<sup class="footnote-marker">([^<]*)</sup><i class="footnote">\s*</i>', seg):
                out.append(f'{ref}: empty {m.group(1)} note (no margin note in the PDF?)')
            text = re.sub(r'<[^>]+>', '', seg)
            for m in re.findall(r'\([^()]*\d+:\d+[^()]*\d+:\d+[^()]*\)', text):
                out.append(f'{ref}: two references in one bracket {m}')
            for m in re.findall(r'\([a-z]{1,5}\. \d+:\d+\)', text):
                out.append(f'{ref}: reference missing its first letter {m}')
            for m in re.findall(r'\w\((?:[1-3] )?[A-Z][a-zḥ]+\. \d', text):
                out.append(f'{ref}: no space before reference {m}')
    return out


def check(merged, vols):
    errors, warnings = [], []
    for lang in ('en', 'he'):
        for daf, segs in merged[lang].items():
            for i, seg in enumerate(segs):
                ref = f'{daf}:{i + 1} ({lang})'
                if not re.sub(r'<(?!img)[^>]+>|\s', '', seg):
                    errors.append(f'{ref}: empty segment')
                for e in tag_errors(seg):
                    errors.append(f'{ref}: {e}')
                ch = sanitizer_changes(seg)
                if ch:
                    errors.append(f'{ref}: Sefaria\'s sanitizer would alter this segment')
                if 'FIG:' in seg:
                    errors.append(f'{ref}: unresolved figure placeholder')
                bad = re.findall(r'<i data-commentator[^>]*>', seg)
                if len(bad) != len(ENDNOTE_RE.findall(seg)):
                    errors.append(f'{ref}: malformed endnote placeholder')
    warnings += structure_warnings(merged['en'])
    if set(merged['en']) != set(merged['he']):
        errors.append(f'dapim differ between languages: {sorted(set(merged["en"]) ^ set(merged["he"]))}')
    for daf in merged['en']:
        if len(merged['en'][daf]) != len(merged['he'].get(daf, [])):
            errors.append(f'{daf}: {len(merged["en"][daf])} English vs {len(merged["he"].get(daf, []))} Hebrew segments')
    for vol, _, data in vols:
        _, probs = endnote_problems(vol, data)
        errors += probs
    try:
        import bleach  # noqa: F401
    except ImportError:
        warnings.append('bleach not installed: skipped the sanitizer check (pip install bleach)')
    return errors, warnings


# ------------------------------------------------------------------ live comparison

def he_words(seg):
    return re.sub(r'[^א-ת ]', '', re.sub(r'<[^>]+>', ' ', seg)).split()


def compare_live(merged, live_paths):
    live = {'en': {}, 'he': {}}
    for p in live_paths:
        with open(p) as fp:
            d = json.load(fp)
        for lang in live:
            live[lang].update(d.get(lang, {}))
    rows = []
    for daf in sorted(merged['he'], key=daf_key):
        if daf not in live['he']:
            rows.append((daf, 'not on live', ''))
            continue
        new, old = merged['he'][daf], live['he'][daf]
        same_bounds = len(new) == len(old) and all(he_words(a) == he_words(b) for a, b in zip(new, old))
        if len(new) != len(old):
            rows.append((daf, 'segment count', f'{len(old)} live -> {len(new)} new'))
        elif not same_bounds:
            moved = sum(he_words(a) != he_words(b) for a, b in zip(new, old))
            rows.append((daf, 'Hebrew text or boundaries differ', f'{moved} segment(s)'))
        if any('<img' in s for s in live['en'].get(daf, []) + old) and not any('<img' in s for s in merged['en'][daf] + new):
            rows.append((daf, 'live has images the new text lacks', ''))
    extra_live = sorted(set(live['he']) - set(merged['he']), key=daf_key)
    return rows, extra_live


# ------------------------------------------------------------------ posting

def api_key():
    """SEFARIA_API_KEY env var, else API_KEY from Sefaria-Data/sources/local_settings.py."""
    if os.environ.get('SEFARIA_API_KEY'):
        return os.environ['SEFARIA_API_KEY']
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'local_settings.py')
    spec = importlib.util.spec_from_file_location('sefaria_data_local_settings', path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.API_KEY


def post_text(server, ref, payload, key, count_after=False):
    """Same request as sources.functions.post_text (POST /api/texts/<ref>, status=locked), without
    importing that module's long dependency chain."""
    import urllib.parse
    import urllib.request
    params = {'status': 'locked'}
    if count_after:
        params['count_after'] = 1
    url = f'{server}/api/texts/{urllib.parse.quote(ref.replace(" ", "_"))}?{urllib.parse.urlencode(params)}'
    data = urllib.parse.urlencode({'apikey': key, 'json': json.dumps(payload)}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=data, method='POST'), timeout=120) as r:
            body = r.read().decode()
    except Exception as e:  # HTTPError carries the server's message
        body = getattr(e, 'read', lambda: str(e).encode())().decode(errors='replace')
        return {'error': body[:500]}
    try:
        return json.loads(body)
    except ValueError:
        return {'error': body[:500]}


def post(merged, langs, server, yes, suffix='', only=None, delay=0.0):
    key = api_key()
    import time
    dapim = sorted(merged['en'], key=daf_key)
    if only:
        dapim = [d for d in dapim if d in only]
    total = len(dapim) * len(langs)
    if not yes:
        ans = input(f'Post {total} daf-level texts ({", ".join(langs)}; {dapim[0]}–{dapim[-1]}) to {server}? [y/N] ')
        if ans.strip().lower() != 'y':
            print('Nothing posted.')
            return
    failures = []
    for lang in langs:
        for k, daf in enumerate(dapim):
            payload = {'language': lang, 'text': merged[lang][daf], **VERSIONS[lang]}
            payload['versionTitle'] += suffix
            resp = post_text(server, f'{TITLE} {daf}', payload, key, count_after=(k == len(dapim) - 1))
            if not isinstance(resp, dict) or resp.get('error'):
                failures.append((lang, daf, str(resp.get('error') if isinstance(resp, dict) else resp)[:200]))
                if len(failures) == 1 and k == 0:
                    print(f'First POST failed, stopping: {failures[0][2]}')
                    raise SystemExit(1)
            print(f'\r{lang} {daf} ({k + 1}/{len(dapim)})', end='', flush=True)
            if delay:
                time.sleep(delay)
        print()
    if failures:
        print(f'{len(failures)} POSTs failed:')
        for f in failures:
            print('  ', f)
        raise SystemExit(1)
    print(f'Posted {total} daf-level texts to {server}.')


# ------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--volume', action='append', required=True, metavar='N:PATH',
                    help='volume number and its extracted.json, e.g. 2:out/extracted.json (repeat per volume)')
    ap.add_argument('--live', action='append', default=[], help='live text JSON for comparison (optional, repeatable)')
    ap.add_argument('--out', default='payloads', help='folder for payloads and the report')
    ap.add_argument('--no-endnote-fixes', action='store_true', help='keep the stale endnote numbers as printed')
    ap.add_argument('--post', action='store_true', help='actually POST (default is a dry run)')
    ap.add_argument('--server', help='server to post to, e.g. http://localhost:8000 (required with --post)')
    ap.add_argument('--lang', choices=['en', 'he', 'both'], default='both')
    ap.add_argument('--force', action='store_true', help='post even if checks report errors')
    ap.add_argument('--yes', action='store_true', help='skip the confirmation prompt')
    ap.add_argument('--dapim', help='post only these dapim, comma-separated (e.g. to retry failures)')
    ap.add_argument('--delay', type=float, default=0.0, help='seconds to wait between POSTs (gentler on small servers)')
    ap.add_argument('--test-suffix', default='', metavar='TEXT',
                    help='append TEXT to the version titles, e.g. " [PDF import test]", to post to throwaway versions')
    args = ap.parse_args()

    vols = load_volumes(args.volume)
    fix_log = []
    if not args.no_endnote_fixes:
        for vol, _, data in vols:
            vlog = []
            fix_endnotes(vol, data, vlog)
            fix_log += vlog

    merged = {'en': {}, 'he': {}}
    for vol, path, data in sorted(vols, key=lambda v: daf_key(next(iter(v[2]['en'])))):
        for lang in ('en', 'he'):
            overlap = set(merged[lang]) & set(data[lang])
            if overlap:
                raise SystemExit(f'vol {vol} repeats dapim already loaded: {sorted(overlap, key=daf_key)}')
            merged[lang].update(data[lang])

    join_log = []
    join_segments(merged, join_log)
    reused, new_figs = resolve_figures(vols, merged, args.live, args.out)
    errors, warnings = check(merged, vols)
    live_rows, extra_live = compare_live(merged, args.live) if args.live else ([], [])

    os.makedirs(args.out, exist_ok=True)
    for lang in ('en', 'he'):
        ordered = {d: merged[lang][d] for d in sorted(merged[lang], key=daf_key)}
        with open(os.path.join(args.out, f'payload_{lang}.json'), 'w') as fp:
            json.dump({'title': TITLE, 'language': lang, **VERSIONS[lang], 'dapim': ordered}, fp, ensure_ascii=False, indent=1)

    dapim = sorted(merged['en'], key=daf_key)
    lines = [
        f'{TITLE}: {dapim[0]}–{dapim[-1]}, {len(dapim)} dapim, '
        f'{sum(map(len, merged["en"].values()))} segments per language',
        f'volumes: ' + ', '.join(f'{v} ({len(d["en"])} dapim)' for v, _, d in vols),
        f'endnote placeholders: {sum(len(ENDNOTE_RE.findall(s)) for segs in merged["en"].values() for s in segs)}',
        '',
        f'diagrams: {len(reused)} reuse the live image URL, {len(new_figs)} need new images '
        f'(PNGs in {os.path.join(args.out, "images_to_upload")}, upload to {IMAGE_BASE}/ before posting)',
        *[f'  new: {lang} {daf} {f} -> {u.rsplit("/", 1)[-1]} (live has {n} image(s) in this daf)' for lang, daf, f, u, n in new_figs],
        '',
        f'endnote fixes applied ({len(fix_log)}):' if fix_log else 'endnote fixes: none',
        *[f'  {l}' for l in fix_log],
        *join_log,
        '',
        f'errors ({len(errors)}):' if errors else 'checks: all passed',
        *[f'  {e}' for e in errors[:200]],
        *[f'warning: {w}' for w in warnings],
    ]
    if args.live:
        lines += ['', f'changes vs live ({len(live_rows)} dapim flagged; links and sheets on these segments may need re-mapping):',
                  *[f'  {d:5} {what}{": " + detail if detail else ""}' for d, what, detail in live_rows]]
        if extra_live:
            lines.append(f'  live has dapim beyond this import (left untouched): {extra_live[0]}–{extra_live[-1]}')
    report = '\n'.join(lines)
    with open(os.path.join(args.out, 'report.txt'), 'w') as fp:
        fp.write(report + '\n')
    print(report)
    print(f'\nPayloads and report written to {os.path.abspath(args.out)}')

    if not args.post:
        print('Dry run: nothing posted. Re-run with --post --server URL to post.')
        return
    if not args.server:
        raise SystemExit('--post needs --server')
    if errors and not args.force:
        raise SystemExit('Checks reported errors; fix them or pass --force.')
    post(merged, ['en', 'he'] if args.lang == 'both' else [args.lang], args.server.rstrip('/'), args.yes, args.test_suffix,
         set(args.dapim.split(',')) if args.dapim else None, args.delay)


if __name__ == '__main__':
    main()
