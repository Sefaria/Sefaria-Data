"""
Check that every character printed on each main-text page reaches the extraction.

Reads the page with PyMuPDF's own text extraction, independently of extract_pdf.py's layout logic,
and compares character counts per page. Anything lost is listed for a person to explain: a real
bug (a note routed to the wrong place), text printed twice, or a margin note or source note that
has no marker in the text.

    python check_coverage.py "<vol PDF>"
"""
import html
import os
import re
import sys
import warnings
from collections import Counter

import pymupdf

import extract_pdf as X

IGNORED = set('\u200a\u200b\u2006\u2009.∞\x03\x07')  # spacing, ellipses, markers, InDesign controls


def letters(text):
    return Counter(c for c in text if not c.isspace() and c not in IGNORED)


def printed(page, lang):
    out = Counter()
    for block in page.get_text('dict')['blocks']:
        for line in block.get('lines', []):
            for s in line['spans']:
                x, y = s['origin']
                label = s['size'] >= 15 and ('Subh' in s['font'] or 'Light' in s['font']) \
                    and (x < X.EN_BODY_X if lang == 'en' else s['bbox'][2] > X.HE_DAF_X)
                if y >= X.HEADER_Y and 'Wingdings' not in s['font'] and not label:
                    out += letters(s['text'])
    return out


def extracted(stanzas):
    h = ' '.join(line['html'] for st in stanzas for line in st)
    h = re.sub(r'<i data-commentator="Endnotes" data-label="(\d+)"[^>]*></i>', r'\1', h)
    # a source note's numeral is printed twice (text and footer) but extracted once
    numerals = ''.join(re.findall(r'footnote-marker">([ivxlcdm]+)<', h))
    return letters(html.unescape(re.sub(r'<[^>]+>', '', h)) + numerals)


def main():
    pairs, _, _ = X.extract(sys.argv[1])
    doc = pymupdf.open(sys.argv[1])
    bad = 0
    for pair in pairs:
        for lang in ('en', 'he'):
            n = pair[f'{lang}_page']
            lost = printed(doc[n - 1], lang) - extracted(pair[lang])
            if lost:
                bad += 1
                print(f'p. {n} ({lang}): not extracted: {"".join(sorted(lost.elements()))}')
    print(f'{2 * len(pairs)} pages checked, {bad} with text not extracted')


if __name__ == '__main__':
    warnings.filterwarnings('ignore')
    main()
    sys.stdout.flush()
    os._exit(0)  # see the refcount note in extract_pdf.py
