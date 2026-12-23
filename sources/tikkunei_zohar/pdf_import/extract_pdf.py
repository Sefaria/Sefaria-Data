"""
Prototype extractor: Tikkunei Zohar (Margalya, vol. 2) InDesign PDF -> Sefaria-shaped segments.

This is a measurement tool, not an importer. It rebuilds the bilingual text from the PDF's
text layer and records every place where the layout does not fit its assumptions, so we
can see how far the PDF can be trusted.

Layout model (every facing pair of pages, 18-397):
  even page = English, odd page = Hebrew, same stanzas at the same vertical positions.
  English page columns: gloss margin (x<130) | verse-ref margin (Med 10pt) | body (x>=185)
  Footer: Roman-numeral source notes (Capt 8pt) under the body.
  Daf labels: Subh 16pt at x~56 (en) / RuhlLight 16pt at x~458 (he), on the line where the daf starts.

Usage: python3 -I tz_pdf_extract.py "TZ Margalya Vol 2.pdf" out_dir
"""
import bisect
import io
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict

import pymupdf as fitz

# PyMuPDF's get_texttrace() over-decrements None's refcount on this Python (3.10); pad it so a
# full-volume run doesn't crash with 'none_dealloc'.
_NONE_PAD = [None] * 50_000_000 if sys.version_info < (3, 12) else None  # None is immortal from 3.12
from fontTools.cffLib import CFFFontSet

FIRST_PAGE = 18  # 1-based; main text starts on an English (even) page; it ends before 'About the Translator'
GLOSS_TOL = 8         # same, in the gloss margin: accents sit up to 6pt off their marker
BIG_SIGN_TOL = 20     # an oversized accent can sit this far from the line it belongs to
LINE_TOL = 5.5        # baselines closer than this are one line (line pitch is 15pt)
PARA_GAP = 22         # baseline gap larger than this starts a new stanza (stanza gap is 30pt)
HEADER_Y = 45
EN_BODY_X = 185
EN_GLOSS_X = 130
HE_DAF_X = 440
SPACE_GAP = 0.12     # fraction of the font size that counts as a word gap in RTL runs

SYMBOLS = {'∞': '∞'}
WINGDINGS = {0xf076: '❖', 0xf0a4: '☉', 0x76: '❖', 0xa4: '☉'}
ROMAN_RE = re.compile(r'^[ivxlcdm]+$')
ELLIPSIS_RE = re.compile(r'[\s  ​ ]*\.[  ​  ]?\.[  ​  ]?\.[  ​ ]*')


class GlyphNames:
    """Glyph-name lookup for embedded CFF fonts; superior figures are only distinguishable by name."""

    def __init__(self, doc):
        self.doc = doc
        self.cache = {}

    def charset(self, xref):
        if xref not in self.cache:
            cs = None
            try:
                _, ext, _, buf = self.doc.extract_font(xref)
                if ext == 'cff' and buf:
                    fs = CFFFontSet()
                    fs.decompile(io.BytesIO(buf), None)
                    cs = fs[fs.fontNames[0]].charset
            except Exception:
                cs = None
            self.cache[xref] = cs
        return self.cache[xref]

    def names_for_page(self, page):
        by_font = defaultdict(list)
        for xref, ext, typ, basefont, *_ in page.get_fonts():
            by_font[basefont.split('+', 1)[-1]].append(xref)
        return by_font

    def is_superior(self, page_fonts, font, gid):
        for xref in page_fonts.get(font, []):
            cs = self.charset(xref)
            if cs and gid < len(cs) and cs[gid].endswith('.superior'):
                return True
        return False


def color_is_grey(color):
    return len(color) == 3 and color[0] > 0.4


def classify_char(span, ch, gid, glyphs, page_fonts, lang):
    """Return the role of one glyph in the body column."""
    font, size = span['font'], span['size']
    if 'Wingdings3' in font and ch.strip():
        return 'sym', '△'
    if 'Wingdings' in font and ch.strip():
        return 'sym', WINGDINGS.get(ord(ch), f'?{ord(ch):x}')
    if ch == '∞':
        return 'sym', '∞'
    if lang == 'en' and ch.isdigit() and glyphs.is_superior(page_fonts, font, gid):
        return 'endnote', ch
    # Roman source-note markers: small caps in vol. 2, plain Garamond at 9.6pt (raised) in vol. 3
    if lang == 'en' and 'GaramondPremrPro' in font and 'It' not in font and 'Med' not in font \
            and 9.3 <= size <= 11.5 and ch in 'ivxlcdm':
        return 'roman', ch
    return 'text', ch


def spans_of(page):
    out = []
    for s in page.get_texttrace():
        if s['type'] == 3 or s['opacity'] == 0:  # invisible text
            continue
        out.append(s)
    return out


def style_of(span, lang):
    f = span['font']
    return {
        'i': 'It' in f,  # also PremierDotsCaption-It, which sets the ḥ of italic glosses
        'b': any(k in f for k in ('Smbd', 'Bold', 'Semib')),
        'grey': color_is_grey(span['color']),
        'he': lang == 'en' and any(k in f for k in ('Ruhl', 'Shlomo', 'Koren', 'AdobeHebrew', 'Cunin', 'RFFrank')),
        'big': span['size'] >= 12.9 and not ('Capt' in f),
    }


class Glyph:
    __slots__ = ('ch', 'x', 'y', 'role', 'style', 'size', 'font', 'seq', 'x1')

    def __init__(self, ch, x, y, role, style, size, font, seq, x1=None):
        self.ch, self.x, self.y, self.role, self.style, self.size, self.font, self.seq = ch, x, y, role, style, size, font, seq
        self.x1 = x if x1 is None else x1


def _is_anchor(g):
    return g.role == 'text' and g.ch.strip() and not is_mark(g.ch) and g.ch != '∞' and 'Wingdings' not in g.font


def _baseline(l):
    """Baseline of a line = baseline of its largest ordinary text glyphs (markers and marks are raised)."""
    anchors = [g for g in l['g'] if _is_anchor(g)] or [g for g in l['g'] if g.ch.strip() and not is_mark(g.ch)]
    if not anchors:
        return l['y0']
    top = max(a.size for a in anchors)
    return Counter(round(a.y, 1) for a in anchors if a.size == top).most_common(1)[0][0]


def _placed_by_x(g, rtl):
    """Figures, and oversized accents on English pages, go by position, not stream order."""
    return g.font == 'figure' or (not rtl and is_mark(g.ch) and g.size > 20)


def group_lines(glyphs, rtl=False, body=False, tol=LINE_TOL):
    """Cluster glyphs into lines by baseline. In the body column, clusters with no ordinary
    text (raised ∞/△/❖ markers, roman footnote markers, accents) are folded into the nearest line."""
    glyphs = sorted(glyphs, key=lambda g: g.y)
    lines = []
    for g in glyphs:
        if lines and abs(g.y - lines[-1]['y0']) < tol:
            lines[-1]['g'].append(g)
        else:
            lines.append({'y0': g.y, 'g': [g]})
    for l in lines:
        l['y'] = _baseline(l)
    # clusters holding only raised marks (cantillation signs, nikud, ∞) belong to the nearest real line
    if body:
        only_marks = lambda l: not any(_is_anchor(g) for g in l['g'])
    else:
        only_marks = lambda l: all(is_mark(g.ch) or not g.ch.strip() for g in l['g'])
    real = [l for l in lines if not only_marks(l)]
    orphans = [l for l in lines if only_marks(l)]
    for l in orphans:
        big = [g for g in l['g'] if g.size > 20]
        reach = BIG_SIGN_TOL if big else 2.5 * LINE_TOL
        cands = [r for r in real if abs(r['y'] - l['y']) < reach]
        if big and len(cands) > 1:
            # an oversized standalone sign (e.g. the yeraḥ ben yomo accent) sits in a word gap
            c = (big[0].x + big[0].x1) / 2
            free = [r for r in cands if not any(b.x <= c <= b.x1 for b in r['g'] if _is_anchor(b))]
            cands = free or cands
        near = min(cands, key=lambda r: abs(r['y'] - l['y'])) if cands else None
        if near:
            near['g'] += l['g']
        else:
            real.append(l)
    lines = sorted(real, key=lambda l: l['y'])
    for l in lines:
        # The trace is in visual order. English: content-stream order is reading order.
        # Hebrew: rebuild logical order right-to-left from positions.
        l['g'].sort(key=lambda g: g.seq)
        figs = [g for g in l['g'] if _placed_by_x(g, rtl)]
        l['g'] = [g for g in l['g'] if not _placed_by_x(g, rtl)]
        l['g'] = rtl_order(l['g']) if rtl else fix_embedded_rtl(l['g'])
        if figs:
            l['g'] = place_figures(l['g'] + figs, rtl)
    return lines


def is_mark(ch):
    return len(ch) == 1 and unicodedata.category(ch) == 'Mn'


def clusters_of(glyphs):
    """Attach each combining mark (nikud, ta'amim) to the base letter it sits over."""
    bases = [g for g in glyphs if not is_mark(g.ch)]
    cl = {id(b): [b] for b in bases}
    alone = []
    for g in glyphs:
        if is_mark(g.ch):
            c = (g.x + g.x1) / 2
            over = [b for b in bases if b.x - 0.5 <= c <= b.x1 + 0.5 and b.ch.strip()]
            if over:
                cl[id(min(over, key=lambda b: abs((b.x + b.x1) / 2 - c)))].append(g)
            else:  # a sign shown on its own (e.g. 'the cantillation note yeraḥ ben yomo: ֪')
                alone.append([g])
    return [cl[id(b)] for b in bases] + alone


LTR_RE = re.compile(r'[0-9A-Za-z]')


def rtl_order(glyphs):
    # Space glyphs are unreliable in RTL runs (zero-width, shared origins), so drop them and
    # re-insert word spaces from the gaps between letters.
    cls = sorted([c for c in clusters_of(glyphs) if c[0].ch.strip()], key=lambda c: (-round(c[0].x1, 1), -c[0].x))
    spaced = []
    for c in cls:
        if spaced:
            prev = spaced[-1][0]
            if prev.x - c[0].x1 > SPACE_GAP * max(prev.size, c[0].size):
                sp = Glyph(' ', c[0].x1, c[0].y, 'text', c[0].style, c[0].size, c[0].font, c[0].seq, c[0].x1)
                spaced.append([sp])
        spaced.append(c)
    cls = spaced
    # re-reverse embedded left-to-right runs (digits, Latin)
    out, i = [], 0
    while i < len(cls):
        if LTR_RE.match(cls[i][0].ch):
            j = i
            while j < len(cls) and (LTR_RE.match(cls[j][0].ch) or cls[j][0].ch in '.,:-'):
                j += 1
            out += cls[i:j][::-1]
            i = j
        else:
            out.append(cls[i])
            i += 1
    return [g for c in out for g in c]


def fix_embedded_rtl(glyphs):
    """Hebrew words inside English lines are also in visual order; reverse each Hebrew run."""
    out, i = [], 0
    is_he = lambda g: g.style.get('he') and g.role == 'text'
    while i < len(glyphs):
        if is_he(glyphs[i]) and glyphs[i].ch.strip():
            j = i
            while j < len(glyphs) and (is_he(glyphs[j]) or (not glyphs[j].ch.strip() and j + 1 < len(glyphs) and is_he(glyphs[j + 1]))):
                j += 1
            out += rtl_order(glyphs[i:j])
            i = j
        else:
            out.append(glyphs[i])
            i += 1
    return out


def page_glyphs(page, glyphs_db, lang):
    page_fonts = glyphs_db.names_for_page(page)
    regions = defaultdict(list)
    seen, last_kept = set(), None
    seq = 0
    for s in spans_of(page):
        st = style_of(s, lang)
        for (u, gid, origin, bbox) in s['chars']:
            ch = chr(u)
            x, y = origin
            seq += 1
            if y < HEADER_Y:
                continue
            # some text is printed twice in the same spot; keep one copy. Letters of a ligature
            # ('ff') also share a spot, but they are adjacent in the stream
            spot = (ch, round(x), round(y))
            if ch.strip() and spot in seen and spot != last_kept:
                last_kept = None
                continue
            seen.add(spot)
            last_kept = spot
            font, size = s['font'], s['size']
            if lang == 'en':
                # page-foot source notes: 8pt. Glosses (9pt, symbols in Wingdings) can sit just as low.
                if size <= 8.05 and y > 640 and ch != '∞' and 'Wingdings' not in font:
                    regions['foot'].append(Glyph(ch, x, y, 'text', st, size, font, seq, bbox[2]))
                    continue
                if x < EN_BODY_X:
                    if 'Subh' in font and size >= 15:
                        region = 'daf'
                    elif (('Med' in font or 'Dots' in font) and 9.5 <= size <= 10.5) or (ch.isdigit() and x > EN_GLOSS_X and glyphs_db.is_superior(page_fonts, font, gid)):
                        region = 'ref'
                    else:  # glosses can spill right of EN_GLOSS_X when several share a line
                        region = 'gloss'
                    role = 'endnote' if ch.isdigit() and glyphs_db.is_superior(page_fonts, font, gid) else 'text'
                    regions[region].append(Glyph(ch, x, y, role, st, size, font, seq, bbox[2]))
                    continue
            else:
                if x > HE_DAF_X and 'RuhlLight' in font and size >= 15:
                    regions['daf'].append(Glyph(ch, x, y, 'text', st, size, font, seq, bbox[2]))
                    continue
            role, val = classify_char(s, ch, gid, glyphs_db, page_fonts, lang)
            regions['body'].append(Glyph(val, x, y, role, st, size, font, seq, bbox[2]))
    return regions


# ---------------------------------------------------------------- figures

FIGURES = []          # every diagram found: {'id', 'page', 'lang', 'bbox'}
FIG_DIR = None        # where PNGs are written (set in main)
FIG_TOKEN = '<img src="FIG:{}">'  # resolved to a real URL by post_versions.py
MERGE_GAP = 4.5      # pt between pieces of one diagram


def page_figures(page, lang, pageno, issues, text_glyphs):
    """Diagrams are vector paths, not images. Cluster the paths on a page into figures and return
    them as pseudo-glyphs (body, margin) so each lands inline at its position in the text.
    Pieces within MERGE_GAP of each other are one figure (dot grids, multi-part letters) unless
    a text glyph sits between them."""
    rects = [fitz.Rect(d['rect']) for d in page.get_drawings()
             if d['rect'].y0 > HEADER_Y and d['rect'].width < page.rect.width * 0.6
             and not (min(d['rect'].width, d['rect'].height) < 0.5 and max(d['rect'].width, d['rect'].height) > 20)]  # rules
    boxes = [fitz.Rect(g.x, g.y - 8, g.x1, g.y) for g in text_glyphs if g.ch.strip() and g.font != 'figure']

    def text_between(a, b):
        span = fitz.Rect(min(a.x1, b.x1), max(a.y0, b.y0) - 1, max(a.x0, b.x0), min(a.y1, b.y1) + 1)
        return span.x1 > span.x0 and any(span.intersects(t) for t in boxes)

    figs = [r for r in rects]
    merged = True
    while merged:
        merged = False
        for i in range(len(figs)):
            for j in range(i + 1, len(figs)):
                if (figs[i] + (-MERGE_GAP, -MERGE_GAP, MERGE_GAP, MERGE_GAP)).intersects(figs[j]) \
                        and not text_between(figs[i], figs[j]):
                    figs[i] |= figs.pop(j)
                    merged = True
                    break
            if merged:
                break
    body, margin = [], []
    for k, f in enumerate(sorted(figs, key=lambda r: (r.y0, r.x0))):
        fid = f'p{pageno:03d}-{k + 1}'
        in_margin = lang == 'en' and f.x1 < EN_BODY_X
        FIGURES.append({'id': fid, 'page': pageno, 'lang': lang, 'bbox': [round(v, 1) for v in f],
                        'where': 'margin' if in_margin else 'body'})
        if FIG_DIR:
            page.get_pixmap(clip=f + (-1.5, -1.5, 1.5, 1.5), dpi=600).save(f'{FIG_DIR}/{fid}.png')
        # sit the figure on the baseline of the text line it overlaps, if any
        bases = sorted({round(t.y1, 1) for t in boxes if f.y0 - 2 <= t.y1 <= f.y1 + 4}, key=lambda b: abs(b - f.y1))
        g = Glyph(FIG_TOKEN.format(fid), f.x0, bases[0] if bases else f.y1, 'text', {}, 12.0, 'figure', 10 ** 9 + k, f.x1)
        (margin if in_margin else body).append(g)
    return body, margin


def place_figures(glyphs, rtl):
    """Put figure pseudo-glyphs at their horizontal position in an already-ordered line."""
    figs = [g for g in glyphs if _placed_by_x(g, rtl)]
    rest = [g for g in glyphs if not _placed_by_x(g, rtl)]
    for f in figs:
        if rtl:  # logical order runs right to left: insert after everything to its right
            idx = max((i + 1 for i, g in enumerate(rest) if g.x >= f.x1 - 0.5), default=0)
        else:
            idx = max((i + 1 for i, g in enumerate(rest) if g.x1 <= f.x + 0.5), default=0)
        rest.insert(idx, f)
    return rest


# ---------------------------------------------------------------- rendering helpers

def norm_text(t):
    t = t.replace(' ', ' ').replace(' ', ' ').replace(' ', ' ')
    t = ELLIPSIS_RE.sub(lambda m: (' ' if m.group(0)[:1].isspace() else '') + '...' + (' ' if m.group(0)[-1:].isspace() else ''), t)
    t = t.replace('​', '').replace(' ', ' ').replace(' ', ' ').replace(' ', ' ')
    return re.sub(r' {2,}', ' ', t)


def wrap(text, st):
    if not text:
        return text
    if st.get('he'):
        text = f'<span dir="rtl">{text}</span>'
    if st.get('i'):
        text = f'<em>{text}</em>'
    if st.get('b'):
        text = f'<b>{text}</b>'
    if st.get('grey'):
        text = f'<span class="mediumGrey">{text}</span>'
    return text


def runs(glyphs, keys=('i', 'b', 'grey', 'he')):
    """Group consecutive text glyphs by style."""
    out = []
    for g in glyphs:
        k = tuple(g.style.get(x) for x in keys)
        if out and out[-1][0] == k:
            out[-1][1].append(g)
        else:
            out.append((k, [g]))
    return [(dict(zip(keys, k)), gs) for k, gs in out]


# ---------------------------------------------------------------- margins

def parse_glosses(gloss_glyphs):
    """Margin glosses: marker glyph(s) followed by a word, possibly several per line."""
    lines = group_lines(gloss_glyphs, tol=GLOSS_TOL)
    glosses = []
    for l in lines:
        cur = None
        for g in l['g']:
            mark = None
            if g.ch == '∞':
                mark = '∞'
            elif 'Wingdings3' in g.font and g.ch.strip():
                mark = '△'
            elif 'Wingdings' in g.font and g.ch.strip():
                mark = WINGDINGS.get(ord(g.ch), '?')
            if mark:
                cur = {'mark': mark, 'y': l['y'], 'g': []}
                glosses.append(cur)
            elif cur is None:
                if glosses and g.ch.strip():  # wrapped continuation of previous gloss
                    cur = glosses[-1]
                    cur['g'].append(Glyph(' ', g.x, g.y, 'text', {}, g.size, g.font, g.seq))
                    cur['g'].append(g)
                elif g.ch.strip():
                    glosses.append({'mark': None, 'y': l['y'], 'g': [g]})
                    cur = glosses[-1]
            else:
                cur['g'].append(g)
    for gl in glosses:
        gl['html'] = render_runs(gl['g']).strip()
        gl['text'] = norm_text(''.join(g.ch for g in gl['g'])).strip()
    return glosses


def render_runs(glyphs):
    html = ''
    for st, gs in runs(glyphs):
        txt = norm_text(''.join(g.ch for g in gs))
        lead = txt[:len(txt) - len(txt.lstrip())]
        trail = txt[len(txt.rstrip()):]
        html += lead + wrap(txt.strip(), st) + trail
    return html


def parse_refs(ref_glyphs):
    out = []
    for l in group_lines(ref_glyphs):
        # an endnote can hang off the verse reference itself (e.g. 'Ex. 20:21' + 705 on p. 264)
        note = ''.join(g.ch for g in l['g'] if g.role == 'endnote')
        text = ''.join(g.ch for g in l['g'] if g.role == 'text')
        # two references can share a line: 'Ex. 20:8   Deut. 5:12'
        texts = [norm_text(t).strip() for t in re.split(r'(?<=\d)\s{2,}(?=[1-3A-ZḤ])', text.strip())]
        out += [{'y': l['y'], 'text': t, 'endnote': None} for t in texts]
        out[-1]['endnote'] = int(note) if note else None
    return out


def ref_positions(gs, n):
    """Where a line's n verse references go: before its first quotations. A quotation is an italic
    run; runs are separated by roman words. A short italic term introducing a quotation after a
    colon ('Zarqa is: The fairest of sites') is not itself the quotation."""
    quotes, between, open_ = [], '', False
    for i, g in enumerate(gs):
        if g.role != 'text':
            continue
        if g.style.get('i'):
            if not open_ and g.ch.strip() and g.ch not in ':;,':
                quotes.append({'at': i, 'text': '', 'before': between})
                open_, between = True, ''
            if open_:
                quotes[-1]['text'] += g.ch
        else:
            between += g.ch
            if g.ch.isalpha() or g.ch == ':':
                open_ = False
    if not quotes:
        return []
    if n == 1:
        lead = len(quotes) > 1 and len(quotes[0]['text'].split()) <= 3 and quotes[1]['before'].rstrip().endswith(':')
        return [quotes[1 if lead else 0]['at']]
    return [q['at'] for q in quotes[:n]] if len(quotes) >= n else [quotes[0]['at']] * n


def ref_html(r):
    note = r.get('endnote')
    tag = f'<i data-commentator="Endnotes" data-label="{note}" data-order="{note}"></i>' if note else ''
    return f'({r["text"]}){tag} '


def parse_daf_labels(daf_glyphs, rtl=False):
    # Hebrew daf labels (RuhlLight) are stored in visual order: 'א/זי' for יז/א
    return [{'y': l['y'], 'text': ''.join(g.ch for g in l['g']).strip()}
            for l in group_lines(daf_glyphs, rtl)]


def parse_foot(foot_glyphs):
    """'iii See Shemot Rabbah 33:3  iv See BT Ta'anit 5a' -> {'iii': html, 'iv': html}
    A note starts with a lower-case roman numeral (regular, not italic) at the start of the
    line or after whitespace, followed by whitespace."""
    gs = []
    for l in group_lines(foot_glyphs):  # a note can wrap onto the next line
        if gs:
            gs.append(Glyph(' ', 0, l['y'], 'text', {}, 8.0, '', 0))
        gs += l['g']
    text = ''.join(g.ch for g in gs)
    starts = [m for m in re.finditer(r'(?<!\S)([ivxlcdm]+)\s', text)
              if not any(gs[k].style.get('i') for k in range(m.start(1), m.end(1)))]
    notes = {}
    for m, nxt in zip(starts, starts[1:] + [None]):
        notes[m.group(1)] = render_runs(gs[m.end():nxt.start() if nxt else len(text)]).strip()
    return notes


# ---------------------------------------------------------------- body

def body_lines_to_html(lines, lang, glosses, refs, foot, issues, pageno):
    """Render body lines. Inline markers are paired with margin glosses in reading order."""
    assign = pair_glosses(lines, glosses, issues, pageno)
    out_lines = []
    endnotes = []
    for l in lines:
        # verse reference aligned with this line
        line_refs = [r for r in refs if abs(r['y'] - l['y']) < LINE_TOL]
        for r in line_refs:
            r['used'] = True
        html = ''
        pending = []  # text glyphs
        ref_at = defaultdict(list)
        if lang == 'en':
            for at, r in zip(ref_positions(l['g'], len(line_refs)), line_refs):
                ref_at[at].append(r)
        ref_done = not line_refs or bool(ref_at)

        def flush():
            nonlocal html, pending
            if pending:
                html += render_runs(pending)
                pending = []

        gs = l['g']
        i = 0
        while i < len(gs):
            g = gs[i]
            if g.role == 'text':
                if i in ref_at:
                    flush()
                    if html and not html.endswith((' ', '“', '‘', '[', '(')):
                        html += ' '
                    html += ''.join(ref_html(r) for r in ref_at[i])
                    endnotes += [r['endnote'] for r in ref_at[i] if r.get('endnote')]
                pending.append(g)
                i += 1
                continue
            flush()
            if g.role == 'endnote':
                j = i
                num = ''
                while j < len(gs) and gs[j].role == 'endnote':
                    num += gs[j].ch
                    j += 1
                n = int(num)
                endnotes.append(n)
                html += f'<i data-commentator="Endnotes" data-label="{n}" data-order="{n}"></i>'
                i = j
            elif g.role == 'roman':
                j = i
                num = ''
                while j < len(gs) and gs[j].role == 'roman':
                    num += gs[j].ch
                    j += 1
                note = foot.pop(num, None)
                if note is None:
                    issues.append({'page': pageno, 'type': 'roman_without_foot', 'detail': num})
                    note = ''
                html += f'<sup class="footnote-marker">{num}</sup><i class="footnote">{note}</i>'
                i = j
            elif g.role == 'sym':
                gl = assign.get(id(g))
                body = gl['html'] if gl else ''
                html += f'<sup class="footnote-marker">{g.ch}</sup><i class="footnote">{body}</i>'
                i += 1
        flush()
        if not ref_done:
            html = ''.join(ref_html(r) for r in line_refs) + html.lstrip()
            endnotes += [r['endnote'] for r in line_refs if r.get('endnote')]
        out_lines.append({'y': l['y'], 'html': html.strip(), 'big': any(g.style.get('big') for g in gs if g.role == 'text' and not is_mark(g.ch))})
    for r in refs:
        if not r.get('used'):
            issues.append({'page': pageno, 'type': 'verse_ref_unplaced', 'detail': r['text']})
    return out_lines, endnotes


def pair_glosses(lines, glosses, issues, pageno):
    """Pair inline markers with margin glosses.
    1) same symbol on the same line, left-to-right; 2) same symbol within two lines (the margin
    sometimes slips a line when crowded); 3) any symbol on the same line. Everything else is reported."""
    markers = [(l, g) for l in lines for g in l['g'] if g.role == 'sym']
    used, assign = set(), {}
    passes = [(LINE_TOL, True), (2 * 15 + LINE_TOL, True), (LINE_TOL, False)]
    for tol, same_type in passes:
        for l, g in markers:
            if id(g) in assign:
                continue
            cands = [(abs(gl['y'] - l['y']), k) for k, gl in enumerate(glosses)
                     if k not in used and abs(gl['y'] - l['y']) < tol and (gl['mark'] == g.ch or not same_type)]
            if cands:
                _, k = min(cands)
                used.add(k)
                assign[id(g)] = glosses[k]
                gl = glosses[k]
                if gl['mark'] != g.ch:
                    issues.append({'page': pageno, 'type': 'marker_type_mismatch',
                                   'detail': f'inline {g.ch} vs margin {gl["mark"]} {gl["text"]}', 'line': line_text(l)})
                elif abs(gl['y'] - l['y']) > 10:
                    issues.append({'page': pageno, 'type': 'gloss_offset_from_marker',
                                   'detail': f'{g.ch} {gl["text"]} dy={gl["y"] - l["y"]:.0f}', 'line': line_text(l)})
    for l, g in markers:
        if id(g) not in assign:
            issues.append({'page': pageno, 'type': 'marker_without_gloss', 'detail': g.ch, 'line': line_text(l)})
    for k, gl in enumerate(glosses):
        if k not in used:
            issues.append({'page': pageno, 'type': 'gloss_without_marker', 'detail': f'{gl["mark"]} {gl["text"]}'})
    return assign


def line_text(l):
    return ''.join(g.ch for g in l['g'])[:80]


def he_line_html(l):
    html = ''
    for st, gs in runs(l['g'], keys=('b', 'grey')):
        txt = norm_text(''.join(g.ch for g in gs))
        lead = txt[:len(txt) - len(txt.lstrip())]
        trail = txt[len(txt.rstrip()):]
        html += lead + wrap(txt.strip(), st) + trail
    return {'y': l['y'], 'html': html.strip(), 'big': any(g.style.get('big') for g in l['g'] if not is_mark(g.ch))}


def stanzas(lines):
    """Split rendered lines into stanzas using the 30pt vs 15pt baseline gap."""
    out = []
    prev = None
    for l in lines:
        if not l['html']:
            continue
        if prev is None or l['y'] - prev > PARA_GAP:
            out.append([])
        out[-1].append(l)
        prev = l['y']
    return out


def harmonise_stanzas(en_st, he_st, issues, pageno):
    def starts(sts):
        return [st[0]['y'] for st in sts]

    def split(sts, other_starts, lang):
        out = []
        for st in sts:
            cur = [st[0]]
            for line in st[1:]:
                if any(abs(line['y'] - y) < LINE_TOL for y in other_starts):
                    issues.append({'page': pageno, 'type': 'stanza_gap_one_side',
                                   'detail': f'no stanza gap on the {lang} side before y={line["y"]:.0f}: {re.sub("<[^>]+>", "", line["html"])[:50]}'})
                    out.append(cur)
                    cur = []
                cur.append(line)
            out.append(cur)
        return out
    return split(en_st, starts(he_st), 'en'), split(he_st, starts(en_st), 'he')


# ---------------------------------------------------------------- driver

def extract(pdf_path):
    doc = fitz.open(pdf_path)
    glyphs_db = GlyphNames(doc)
    issues = []
    pairs = []
    all_endnotes = []
    last = next(i for i in range(doc.page_count) if 'About the Translator' in doc[i].get_text())  # 0-based index = last text page, 1-based
    for en_no in range(FIRST_PAGE, last + 1, 2):
        he_no = en_no + 1
        en_r = page_glyphs(doc[en_no - 1], glyphs_db, 'en')
        he_r = page_glyphs(doc[he_no - 1], glyphs_db, 'he')
        fb, fm = page_figures(doc[en_no - 1], 'en', en_no, issues, en_r['body'] + en_r['gloss'])
        en_r['body'] += fb
        en_r['gloss'] += fm
        fb, _ = page_figures(doc[he_no - 1], 'he', he_no, issues, he_r['body'])
        he_r['body'] += fb

        glosses = parse_glosses(en_r['gloss'])
        refs = parse_refs(en_r['ref'])
        foot = parse_foot(en_r['foot'])
        en_lines_raw = group_lines(en_r['body'], body=True)
        en_lines, ens = body_lines_to_html(en_lines_raw, 'en', glosses, refs, foot, issues, en_no)
        all_endnotes += [(n, en_no) for n in ens]
        for k in foot:
            issues.append({'page': en_no, 'type': 'foot_without_marker', 'detail': k})
        he_lines = [he_line_html(l) for l in group_lines(he_r['body'], rtl=True, body=True)]

        en_daf = parse_daf_labels(en_r['daf'])
        he_daf = parse_daf_labels(he_r['daf'], rtl=True)

        en_st, he_st = stanzas(en_lines), stanzas(he_lines)
        # vector diagrams carry no text; on the English side only their endnote number survives
        # as a one-line stanza. Fold it into the next stanza and report the diagram.
        for st_list, lang in ((en_st, 'en'), (he_st, 'he')):
            for k in range(len(st_list) - 1, -1, -1):
                plain = re.sub(r'<i data-commentator[^>]*></i>|<(?!img)[^>]+>|\s', '', ''.join(l['html'] for l in st_list[k]))
                if not plain:
                    if k + 1 < len(st_list):
                        st_list[k + 1][0]['html'] = ' '.join(l['html'] for l in st_list[k]) + ' ' + st_list[k + 1][0]['html']
                    del st_list[k]
        pair = {'en_page': en_no, 'he_page': he_no, 'en': en_st, 'he': he_st,
                'en_daf': en_daf, 'he_daf': he_daf}
        # A stanza gap present on only one side is a typesetting slip: split the other side
        # at the line facing the start of that stanza, and report it.
        if len(en_st) != len(he_st):
            trial = []
            e2, h2 = harmonise_stanzas(en_st, he_st, trial, en_no)
            if len(e2) == len(h2):
                en_st, he_st = e2, h2
                pair['en'], pair['he'] = e2, h2
                issues += trial
        # alignment invariants
        if len(en_st) != len(he_st):
            issues.append({'page': en_no, 'type': 'stanza_count_mismatch', 'detail': f'en {len(en_st)} he {len(he_st)}'})
        else:
            for a, b in zip(en_st, he_st):
                if abs(a[0]['y'] - b[0]['y']) > LINE_TOL:
                    issues.append({'page': en_no, 'type': 'stanza_y_mismatch', 'detail': f'en y={a[0]["y"]:.0f} he y={b[0]["y"]:.0f}'})
                if len(a) != len(b):
                    issues.append({'page': en_no, 'type': 'line_count_mismatch',
                                   'detail': f'en {len(a)} he {len(b)} @y={a[0]["y"]:.0f}: {a[0]["html"][:50]}'})
        if len(en_daf) != len(he_daf):
            issues.append({'page': en_no, 'type': 'daf_label_mismatch', 'detail': f'en {en_daf} he {he_daf}'})
        pairs.append(pair)

    # endnote sequence
    prev = 0
    for n, p in all_endnotes:
        if n != prev + 1:
            issues.append({'page': p, 'type': 'endnote_sequence', 'detail': f'{n} after {prev}'})
        prev = n
    return pairs, issues, all_endnotes


HE_DAF_RE = re.compile(r'^([א-ת]+)/([אב])$')


def he_daf_to_en(label):
    from_gem = {'א': 1, 'ב': 2, 'ג': 3, 'ד': 4, 'ה': 5, 'ו': 6, 'ז': 7, 'ח': 8, 'ט': 9, 'י': 10, 'כ': 20, 'ל': 30, 'מ': 40, 'נ': 50, 'ס': 60}
    m = HE_DAF_RE.match(label.replace('״', '').replace('"', ''))
    if not m:
        return None
    return f"{sum(from_gem.get(c, 0) for c in m.group(1))}{'a' if m.group(2) == 'א' else 'b'}"


def label_breaks(stanzas_, labels, to_name):
    """Map each daf label to the (stanza, line) it starts: the first body line at or below it."""
    out = {}
    flat = [(si, li, line['y']) for si, st in enumerate(stanzas_) for li, line in enumerate(st)]
    for lab in labels:
        nxt = [(si, li) for si, li, y in flat if y >= lab['y'] - LINE_TOL]
        if nxt:
            out[nxt[0]] = to_name(lab['text'])
    return out


def assemble(pairs, issues):
    """Flow stanzas into dapim. A stanza is split where a daf label falls on one of its lines.
    Daf breaks are taken from both pages of a spread, so a label missing on one side is recovered."""
    text = {'en': defaultdict(list), 'he': defaultdict(list)}
    cur = {'en': None, 'he': None}
    continuations = []
    for pi, pair in enumerate(pairs):
        en_b = label_breaks(pair['en'], pair['en_daf'], lambda t: t)
        he_b = label_breaks(pair['he'], pair['he_daf'], he_daf_to_en)
        if en_b != he_b:
            issues.append({'page': pair['en_page'], 'type': 'daf_break_disagreement', 'detail': f'en {en_b} he {he_b}'})
        breaks = {**he_b, **en_b}
        sig = page_break_signal(pairs[pi - 1]) if pi > 0 else 'new'
        if pi > 0 and LIVE_STARTS is not None:
            lv = live_says(pairs[pi - 1], pair)
            if lv is not None:
                if sig != 'ambiguous' and (sig == 'continue') != lv:
                    issues.append({'page': pair['en_page'], 'type': 'page_break_live_vs_punctuation',
                                   'detail': f'live {"continues" if lv else "new"}, punctuation {sig}; en ends "{_last_plain(pairs[pi - 1], "en")[-40:]}"'})
                sig = 'continue' if lv else 'new'
        if sig == 'ambiguous':
            issues.append({'page': pair['en_page'], 'type': 'ambiguous_page_break',
                           'detail': f'en ends "{_last_plain(pairs[pi - 1], "en")[-40:]}" / he ends "{_last_plain(pairs[pi - 1], "he")[-30:]}"'})
        cont = sig == 'continue' and (0, 0) not in breaks
        if cont:
            continuations.append(pair['en_page'])
        for lang in ('en', 'he'):
            for si, st in enumerate(pair[lang]):
                seg_lines = []
                for li, line in enumerate(st):
                    if (si, li) in breaks:
                        if seg_lines:
                            text[lang][cur[lang]].append(seg_lines)
                            seg_lines = []
                        cur[lang] = breaks[(si, li)]
                    seg_lines.append(line)
                if seg_lines:
                    if si == 0 and cont and text[lang][cur[lang]]:
                        text[lang][cur[lang]][-1].extend(seg_lines)
                    else:
                        text[lang][cur[lang]].append(seg_lines)
    return text, continuations


BOTTOM = {}


def _last_plain(pair, lang):
    h = pair[lang][-1][-1]['html']
    h = re.sub(r'<sup class="footnote-marker">.*?</sup><i class="footnote">.*?</i>|<i data-commentator[^>]*></i>', '', h)
    return re.sub('<[^>]+>', '', h).strip()


def page_break_signal(prev_pair):
    """InDesign paragraphs are not marked in the PDF, so whether a stanza runs over a page break
    must be guessed. Signal: does the last line on each side end a sentence?"""
    if not prev_pair['en'] or not prev_pair['he']:
        return 'new'
    en_term = bool(re.search(r'[.!?’”\]\)…:]$', _last_plain(prev_pair, 'en')))
    he_term = _last_plain(prev_pair, 'he').endswith(('.', ':'))
    if not en_term and not he_term:
        return 'continue'
    if en_term and he_term:
        return 'new'
    return 'ambiguous'


LIVE_STARTS = None  # (word list, set of segment-start offsets) from the live Hebrew, when given


def _he_norm(h):
    return re.sub(r'[^א-ת ]', '', re.sub(r'<[^>]+>', ' ', h)).split()


def load_live(path):
    """The 2023 live segmentation came from InDesign paragraphs, and the Hebrew text is
    essentially unchanged, so it tells us whether a stanza ran over a page break."""
    global LIVE_STARTS
    live = json.load(open(path))
    words, starts = [], set()
    for d in live['he']:
        for seg in live['he'][d]:
            starts.add(len(words))
            words += _he_norm(seg)
    offs, c = [], 0
    for w in words:
        offs.append(c)
        c += len(w) + 1
    LIVE_STARTS = (' '.join(words), offs, starts)


def live_says(prev_pair, pair):
    """Does the live text run on across this page break? The words either side of the break are
    looked up together: an opening phrase alone can match an earlier passage that repeats it."""
    text, offs, starts = LIVE_STARTS
    if not prev_pair['he'] or not pair['he']:
        return None
    before = _he_norm(' '.join(l['html'] for st in prev_pair['he'][-2:] for l in st))
    after = _he_norm(' '.join(l['html'] for st in pair['he'][:2] for l in st))
    for n_before, n_after in ((6, 6), (4, 4), (3, 3), (2, 5), (5, 2)):
        b, a = before[-n_before:], after[:n_after]
        phrase = f" {' '.join(b + a)} "
        hay = f' {text} '
        k = hay.find(phrase)
        if k >= 0 and hay.find(phrase, k + 1) < 0:
            word = bisect.bisect_left(offs, k + len(' '.join(b)) + (1 if b else 0))
            # live's Hebrew break can fall a word or two off the page turn (35a)
            return not any(w in starts for w in range(word - 2, word + 3))
    return None


def continues(prev_pair, pair):
    return page_break_signal(prev_pair) == 'continue'


def segment_html(lines, lang):
    parts = [l['html'] for l in lines]
    html = ' <br>'.join(parts)
    html = re.sub(r' {2,}', ' ', html)
    if all(l['big'] for l in lines):
        html = f'<big><strong>{html}</strong></big>'
    return html


def main():
    pdf, out_dir = sys.argv[1], sys.argv[2]
    if len(sys.argv) > 3:
        load_live(sys.argv[3])
    global FIG_DIR
    FIG_DIR = os.path.join(out_dir, 'figures')
    os.makedirs(FIG_DIR, exist_ok=True)
    pairs, issues, endnotes = extract(pdf)
    for lang in ('en', 'he'):
        BOTTOM[lang] = max(p[lang][-1][-1]['y'] for p in pairs if p[lang])
    text, continuations = assemble(pairs, issues)
    out = {}
    for lang in ('en', 'he'):
        out[lang] = {daf: [segment_html(s, lang) for s in segs] for daf, segs in text[lang].items()}
    with open(f'{out_dir}/extracted.json', 'w') as fp:
        json.dump(out, fp, ensure_ascii=False, indent=1)
    with open(f'{out_dir}/figures.json', 'w') as fp:
        json.dump(FIGURES, fp, indent=1)
    with open(f'{out_dir}/issues.json', 'w') as fp:
        json.dump(issues, fp, ensure_ascii=False, indent=1)
    c = Counter(i['type'] for i in issues)
    print('dapim en', list(out['en'])[:3], '...', list(out['en'])[-2:], len(out['en']), 'he', len(out['he']))
    print('segments en', sum(len(v) for v in out['en'].values()), 'he', sum(len(v) for v in out['he'].values()))
    print('endnotes', len(endnotes), 'max', max(n for n, _ in endnotes))
    print('page-break continuations', len(continuations))
    print('figures', len(FIGURES), 'placed;', sum(s.count('FIG:') for segs in out['en'].values() for s in segs), 'in en,',
          sum(s.count('FIG:') for segs in out['he'].values() for s in segs), 'in he')
    for k, v in c.most_common():
        print(f'{v:5d} {k}')


if __name__ == '__main__':
    main()
    sys.stdout.flush()
    import os; os._exit(0)
