"""Compare PDF extraction against the live Sefaria versions (17a-42a)."""
import json, re, difflib, sys, unicodedata
from collections import Counter
OUT = sys.argv[1] if len(sys.argv) > 1 else 'out'
LIVE = sys.argv[2] if len(sys.argv) > 2 else 'live/live_17a_42a.json'
x = json.load(open(f'{OUT}/extracted.json')); L = json.load(open(LIVE))
def he_words(h):
    h = re.sub(r'<[^>]+>', ' ', h)
    return h.split()
def strip_he(w):
    w = unicodedata.normalize('NFC', w)
    return re.sub(r'[^א-ת֑-ׇ"\'״׳()\[\]*.:,]', '', w)
tot = eq = 0; diffs = []
for d in L['he']:
    a = [strip_he(w) for s in L['he'][d] for w in he_words(s)]; a = [w for w in a if w]
    b = [strip_he(w) for s in x['he'].get(d, []) for w in he_words(s)]; b = [w for w in b if w]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    m = sum(bl.size for bl in sm.get_matching_blocks())
    tot += len(a); eq += m
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != 'equal':
            diffs.append((d, op, ' '.join(a[i1:i2]), ' '.join(b[j1:j2])))
print(f'HEBREW words live={tot} matched={eq} ({eq/tot:.4%}); diff hunks={len(diffs)}')
c = Counter(op for _, op, _, _ in diffs); print(c)
with open(f'{OUT}/hebrew_diffs.tsv', 'w') as fp:
    fp.write('daf\top\tlive\tpdf\n')
    for r in diffs: fp.write('\t'.join(r) + '\n')
for r in diffs[:40]: print(r)

# ---------------- English: editorial drift + structural element counts
def en_plain(h):
    h = re.sub(r'<sup class="footnote-marker">.*?</sup><i class="footnote">.*?</i>', ' ', h)
    h = re.sub(r'<[^>]+>', ' ', h)
    h = h.replace('’', "'").replace('‘', "'").replace('“', '"').replace('”', '"')
    return re.findall(r"[\w'’]+|[^\s\w]", h)
def counts(segs):
    j = ' '.join(segs)
    return Counter({
        'endnotes': len(re.findall(r'data-commentator="Endnotes"', j)),
        'sym∞': len(re.findall(r'footnote-marker">∞<', j)),
        'sym△': len(re.findall(r'footnote-marker">△<', j)),
        'sym❖': len(re.findall(r'footnote-marker">❖<', j)),
        'sym☉': len(re.findall(r'footnote-marker">☉<', j)),
        'roman': len(re.findall(r'footnote-marker">[ivxlcdm]+<', j)),
        'verse_refs': len(re.findall(r'\((?:[1-3] )?[A-Z][a-z]+\.? \d+:\d+[^)]*\)|\(ibid\.\)', j)),
        'grey': j.count('mediumGrey'),
        'img': j.count('<img'),
    })
tw = tm = 0; cl = Counter(); cp = Counter(); per = []
for d in L['en']:
    a = [w for s in L['en'][d] for w in en_plain(s)]
    b = [w for s in x['en'].get(d, []) for w in en_plain(s)]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    m = sum(bl.size for bl in sm.get_matching_blocks()); tw += len(a); tm += m
    per.append((d, len(a), m / max(1, len(a))))
    cl += counts(L['en'][d]); cp += counts(x['en'].get(d, []))
print(f'\nENGLISH words live={tw} unchanged={tm} ({tm/tw:.2%})  -> editorial change ~{1-tm/tw:.1%}')
print('least similar dapim:', sorted(per, key=lambda r: r[2])[:6])
print(f'{"element":12} {"live":>6} {"pdf":>6}')
for k in sorted(set(cl) | set(cp)): print(f'{k:12} {cl[k]:6} {cp[k]:6}')
