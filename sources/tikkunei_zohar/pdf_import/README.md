# Tikkunei Zohar: import from the Margalya InDesign PDFs

These scripts build the Hebrew (`Constantinople, 1740`) and English
(`Tiqqunei ha-Zohar, trans. by David Solomon. Margalya Press; Melbourne, 2024`) versions of
*Tikkunei Zohar* from the designer's print PDFs, and post them one daf at a time.

| Script | What it does |
|---|---|
| `extract_pdf.py` | Reads one volume PDF. Writes `extracted.json` (`{lang: {daf: [segment html]}}`), `issues.json` and `figures/*.png` + `figures.json` |
| `post_versions.py` | Merges volumes, fixes known endnote numbers, resolves diagrams to image URLs, runs checks, writes payloads and `report.txt`, and posts on request |
| `check_coverage.py` | Lists any text printed on a PDF page that didn't reach the extraction. Run it on every new PDF |
| `compare_live.py` | Word-level comparison of an extraction against live Sefaria text (accuracy report) |

The findings behind this (layout, accuracy, errors in the PDFs) are in `FINDINGS.md`.

## Setup

```bash
cd sources/tikkunei_zohar/pdf_import
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python pymupdf fonttools bleach
```

Nothing here needs Django or `sources.functions`. Posting reads the API key from `SEFARIA_API_KEY`, or from `API_KEY` in `sources/local_settings.py`.

## Run

```bash
T="/path/to/TZ Import Test"     # PDFs and live snapshots

# 1. extract each volume (3rd argument optional: live text, used to resolve page-break stanzas)
.venv/bin/python -I extract_pdf.py "$T/TZ Margalya Vol 2.pdf" work/vol2 "$T/live/live_17a_42a.json"
.venv/bin/python -I extract_pdf.py "$T/TZ Margalya Vol 3.pdf" work/vol3 "$T/live/live_42b_63b.json"

# 2. dry run: checks + payloads + report, posts nothing
.venv/bin/python -I post_versions.py \
  --volume 2:work/vol2/extracted.json --volume 3:work/vol3/extracted.json \
  --live "$T/live/live_17a_42a.json" --live "$T/live/live_42b_63b.json" --out payloads

# 3. post (asks for confirmation; --lang en|he|both)
.venv/bin/python -I post_versions.py ...same args... --post --server http://localhost:8000
```

**Testing without touching the real versions:** `--test-suffix " [PDF import test]"` posts to throwaway versions whose titles carry that suffix.

## How the text is held

**Endnotes.** The PDFs have the markers but not the notes. Each marker becomes an empty inline-reference tag, as on live today:

```html
<i data-commentator="Endnotes" data-label="12" data-order="12"></i>
```

Sefaria's reader hides these tags. They render as a superscript only when a commentary whose collective title is `Endnotes` is open beside the text, linked with a matching `inline_reference`. No such commentary exists yet, so the tags are pure placeholders until the notes arrive. Numbering restarts at 1 in each volume, as on live.

**Corrected endnote numbers.** Three numbers in the PDFs are stale. They are the endnotes attached to margin verse references, which look hand-typed. `ENDNOTE_FIXES` in `post_versions.py` corrects them:

| Vol | Daf | Verse ref | Printed | Corrected |
|---|---|---|---|---|
| 2 | 34a | Ex. 20:21 | 705 | 712 |
| 3 | 49b | Prov. 20:27 | 246 | 250 |
| 3 | 50a | Gen. 32:11 | 272 | 277 |

If a new PDF moves them, the script stops rather than guessing. Use `--no-endnote-fixes` to post the numbers as printed. Vol 2's endnote 175 doesn't exist in the PDF at all.

**Margin notes.** Margin glosses (∞ △ ❖ ☉) and Roman-numeral source notes become regular Sefaria footnotes: `<sup class="footnote-marker">∞</sup><i class="footnote">…</i>`.

**Diagrams.** Diagrams are vector drawings in the PDF. The extractor places a `<img src="FIG:pNNN-k">` placeholder at their spot and renders a PNG. In each daf and language, the importer then does one of two things:
- **reuse:** if live has the same number of images, it reuses live's image URLs in order. All 44 in vols 2–3 do; this was checked visually.
- **new image:** otherwise it gives the diagram a new URL under `https://textimages.sefaria.org/Tikkunei_Zohar/` and copies the PNG to `payloads/images_to_upload/`. **Upload those before posting.**

The rendered PNGs can include a neighbouring comma or marker, so trim them before uploading.

## Checks that block a post

These stop `--post` unless you pass `--force`:
- empty segments;
- unbalanced tags;
- anything Sefaria's sanitizer would change;
- malformed or unresolved placeholders;
- English and Hebrew segment counts differing in any daf;
- endnote repeats, gaps or ordering, beyond the known gap above.

`report.txt` also lists the dapim whose segmentation or Hebrew differs from live. Links and sheets on those segments may need re-mapping (`../map.py`, `../align.py`). For vols 2–3 only 62b's segment numbers move; 18b, 35a and 57a have small Hebrew differences.

It also warns, without blocking, about empty notes and malformed verse references.

## Before posting to a shared server

- **The versions are locked.** Sefaria only lets staff accounts write past a lock (`sefaria/tracker.py`), so post with a staff user's API key, or unlock the versions first.
- **Scope.** Posting replaces whole dapim (17a–63a); dapim outside the imported range are not touched.
- **Endnotes are placeholders.** Readers see no endnote markers until the Endnotes commentary is posted.

## Volumes with no live text

Without `--live`:
- **Page-break stanzas:** whether a stanza continues across a page break is decided by punctuation alone. Review the `ambiguous_page_break` entries in `issues.json`.
- **Diagrams:** every diagram needs a new image.
- **Styling drift:** check `issues.json` first. Vol 3's restyled Roman markers showed up there as `foot_without_marker`.
