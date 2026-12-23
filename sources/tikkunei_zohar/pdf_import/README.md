# Tikkunei Zohar: import from the Margalya InDesign PDFs

These scripts build the Hebrew (`Constantinople, 1740`) and English
(`Tiqqunei ha-Zohar, trans. by David Solomon. Margalya Press; Melbourne, 2024`) versions of
*Tikkunei Zohar* from the designer's print PDFs, and post them one daf at a time.

| Script | What it does |
|---|---|
| `extract_pdf.py` | Reads one volume PDF. Writes `extracted.json` (`{lang: {daf: [segment html]}}`), `issues.json` and `figures/*.png` + `figures.json` |
| `post_versions.py` | Merges volumes, fixes known endnote numbers, resolves diagrams to image URLs, runs checks, writes payloads and `report.txt`, and posts on request |
| `db_replace.py` | Swaps the text of both versions directly in Mongo, relinks the changed segments, checks the result, and can roll back. **Use this for shared servers** |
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

`report.txt` also lists the dapim whose segmentation or Hebrew differs from live. Links and sheets on those segments may need re-mapping (`../map.py`, `../align.py`). For vols 2–3 no segment numbers move; 18b, 35a and 57a have small Hebrew differences.

Segment numbers are shared by every version of the book, so a new stanza division can't go in for these two versions alone. `KEEP_JOINED` in `post_versions.py` lists the one place (62b:3) where the PDF divides a segment that Sefaria keeps whole.

It also warns, without blocking, about empty notes and malformed verse references.

## Replacing the text on a shared server

`db_replace.py` runs on your machine and sends short scripts to a pod over `kubectl exec`. It needs exec access to the pod, not an API key, and never loads the Sefaria library in the web pod. Without `--apply` nothing is written.

```bash
X="--context <kube context> --pod <web pod> --expect-db <database name>"
python3 db_replace.py $X backup  --dir work/<server>_<date>            # versions, links, citation markup
python3 db_replace.py $X replace --dir work/<server>_<date>            # dry run
python3 db_replace.py $X replace --dir work/<server>_<date> --apply    # swap both versions
python3 db_replace.py $X relink  --dir work/<server>_<date> --dapim 18b --apply   # one daf first
python3 db_replace.py $X check   --dir work/<server>_<date> --dapim 18b
python3 db_replace.py $X relink  --dir work/<server>_<date> --apply    # the rest; safe to interrupt and re-run
python3 db_replace.py $X tidy    --dir work/<server>_<date> --apply    # known linker mistakes
python3 db_replace.py $X check   --dir work/<server>_<date>
python3 db_replace.py $X rollback --dir work/<server>_<date> --links --apply      # if needed
```

(In zsh write `${=X}`.)

- **The swap is all or nothing.** Each version's text is replaced in one update that applies only if the stored text still equals the backup. Dapim outside the import, the lock and the other version fields are untouched.
- **Segment counts can't change.** The script refuses, because links and other versions share the numbering. Equal counts also mean VersionState and the table of contents need no refresh.
- **Between `replace` and `relink`** citations in changed segments are plain text: Sefaria skips markup that no longer matches. Links in the side panel keep working.
- **Relinking** goes through the server's Celery workers, a few jobs at a time (`--window`), because production's workers also serve the public linker. A worker that dies drops its jobs without an error, so the script watches each job's result and resends lost ones.
- **Review the links the relink adds and removes** (`check` writes them to `link_changes.json`). `KEEP_LINKS` and `FALSE_CITATIONS` in the script hold the corrections found for vols 2–3; `tidy` applies them.
- **Rollback** with `--links` puts back links and markup exactly as they were in the backup, so run it soon after: later changes to this book's links would be undone too.
- **Not done:** edit-history records. The API writes these; a direct swap doesn't.
- **Search** entries are queued for the changed segments; the server's scheduled job picks them up.

`post_versions.py --post` still works for a local server. It goes through the API, so it needs a staff user's key while the versions are locked.

**Endnotes are placeholders.** Readers see no endnote markers until the Endnotes commentary is posted.

## Volumes with no live text

Without `--live`:
- **Page-break stanzas:** whether a stanza continues across a page break is decided by punctuation alone. Review the `ambiguous_page_break` entries in `issues.json`.
- **Diagrams:** every diagram needs a new image.
- **Styling drift:** check `issues.json` first. Vol 3's restyled Roman markers showed up there as `foot_without_marker`.
