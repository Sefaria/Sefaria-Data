# Tikkunei Zohar vols. 2–3: what we can get out of the designer's PDFs

*Sources:*

| File | Pages | Covers | Internal title |
|---|---|---|---|
| `TZ Margalya Vol 2.pdf` | 398 | **17a – 42a** (51 dapim): introduction, Tiqqunim 1–19 | "volume 2 intro r027 **draft 24**" |
| `TZ Margalya Vol 3.pdf` | 353 | **42b – 63a** (42 dapim): Tiqqunim 20–21 | "TZ Kushta vol 3 intro r012 **draft 12**" |

Both are InDesign 21.4 exports dated 21 July 2026. The "draft" titles mean they may not be final.

*Tools:* `extract_pdf.py` (extractor + invariant checks), `compare_live.py` (comparison against live Sefaria) and `post_versions.py` (merge, checks, payloads, posting). See `README.md` for setup and commands. Extraction output goes to `work/vol2` and `work/vol3`, and payloads to `payloads/` (all git-ignored).

*Status (updated Dec 2026):* the importer is built and a dry run over both volumes passes all its checks: 93 dapim (17a–63a), 1,993 segments per language, divided exactly as on production, 1,726 endnote placeholders. On 20 Nov 2026 both versions were posted to the `tz` cauldron, replacing the 2023 versions there, and read back exactly as sent. A structural comparison with production on 23 Dec 2026 then turned up about 25 extraction errors (see *Structural comparison* below); these are fixed in the scripts. Nothing has been posted to production.

## Bottom line

Vol 3 doesn't change the picture; it confirms it. The PDFs' text layers are clean and well structured. We can rebuild the bilingual text, at Sefaria quality, for every page of the main text in both volumes. Three things are missing or need work:

1. **The endnote texts are not in either PDF.** There are 1,026 endnote markers in vol 2 (numbered up to 1,027) and 700 in vol 3, but no notes. Numbering restarts at 1 in each volume and has changed since 2023, so the old notes can't be reused. **This is the one thing we must get from them.**
2. **Paragraph continuity across page breaks is lost.** The PDF doesn't say whether a stanza continues onto the next page. For text already on Sefaria, the live 2023 segmentation recovers it:
   - vol 2: all 51 dapim match live's segment count;
   - vol 3: 41 of 42 match. 62b has one more, following a stanza break in the Hebrew; the importer joins it back (`KEEP_JOINED`);
   - in each volume, punctuation disagrees with live at 18 page turns.

   Volumes not yet on Sefaria have nothing to lean on.
3. **A handful of diagrams are vector art, not images:** 10 spreads in vol 2 and 4 in vol 3. The importer handles them: all 44 diagram images in vols 2–3 reuse live's existing image URLs (checked visually), so none need uploading. A volume with no live text would need new images rendered from the PDF.

Everything else comes through: the text, the formatting, all four margin-gloss types, the Roman-numeral source notes, verse references, daf boundaries and he/en alignment.
- Hebrew matches the live Constantinople text at **99.98% word level (vol 2) and 100% (vol 3)**.
- Roman source notes pair **181 of 184 (vol 2) and 143 of 143 (vol 3)**.

**New from vol 3:**
- **Wrong endnote numbers on verse references.** Every endnote attached to a margin verse reference carries the wrong number: one in vol 2, two in vol 3. Each repeats an earlier number and leaves its own slot empty. That looks like hand-typed numbers that weren't updated. `post_versions.py` corrects the three (`ENDNOTE_FIXES`: 34a 705→712, 49b 246→250, 50a 272→277), and stops if a new PDF moves them. The designer should still confirm.
- **Inconsistent styling between volumes.** The designer styled the Roman-numeral markers differently in vol 3, so the extractor needed a small change. Each new volume should get the same validation run before we trust it.

## How the page is encoded

The encoding is the same in both volumes unless noted.

| Element | How it appears in the PDF | Recovered |
|---|---|---|
| English body | Garamond Premier; italic, semibold, grey `#939598` | ✅ as `<em>`, `<b>`, `<span class="mediumGrey">` |
| Hebrew body | MF Frank Ruhl, stored in **visual order** | ✅ rebuilt right to left from glyph positions; nikud and ta'amim attached by geometry |
| Hebrew inside the English | Frank Ruhl runs, also visual order | ✅ `<span dir="rtl">`, logical order |
| Endnote markers | **superior-figure glyphs that look like ordinary digits** ("radiance3") | ✅ told apart by glyph name (`three.superior`), so detection is exact |
| ∞ transliteration glosses | ∞ in text; ∞ + gloss in the left margin, on the same line | ✅ Sefaria footnote markup, as live |
| △ gematria, ❖ letter, ☉ sephirah | Wingdings3 `r`, Wingdings U+F076 / U+F0A4 (Symbol Key, p. xiii) | ✅ mapped by font to △ ❖ ☉ |
| Roman-numeral source notes | marker in the text; note in the page footer. **Marker style differs:** small caps in vol 2, plain Garamond at 9.6pt in vol 3 | ✅ 181/184 (vol 2), 143/143 (vol 3) |
| Verse references | Medium 10pt in the inner margin, on the line; sometimes carry an endnote | ✅ as `(Gen. 1:1)`, known to the line only |
| Daf boundaries | "17a" in the outer margin (en) and "יז/א" (he), on the line where the daf starts, often mid-stanza | ✅ the stanza is split there; both pages are cross-checked |
| Stanzas / `<br>` | 30pt gap between stanzas vs 15pt line pitch; English and Hebrew stanzas sit at the same heights | ✅ checked on every spread; one-sided gaps are repaired and reported |
| Diagrams | vector paths | ✅ placeholder at the spot, rendered to PNG; reuses live's image URL when the count matches |

## Accuracy

| Check | Vol 2 (17a–42a) | Vol 3 (42b–63a) |
|---|---|---|
| Hebrew words identical to live | 22,964 / 22,969 (99.98%) | 19,688 / 19,688 (100%) |
| En/he segment counts equal, per daf | 51 / 51 | 42 / 42 |
| Segments (PDF vs live) | 1,110 vs 1,110 | 884 vs 883 |
| Dapim with exactly live's segment count | 51 / 51 | 41 / 42 |
| Roman source notes paired | 181 / 184 | 143 / 143 |
| Verse references placed | all | all |
| English words unchanged from live (editorial drift) | 96.7% | 97.5% |

- **Hebrew differences:**
  - Vol 2 has one real correction: in 18b it now reads אודה יק, as in Ps. 118:19, where live has אודם.
  - The rest are an oversized cantillation sign and spacing.
  - Vol 3's single difference is a grey editorial letter (אתמ<grey>ר</grey>) splitting a word.
- **English drift** is editorial: capitalisation, spelling, ellipses, fixes to old import bugs and some retranslation. It measures how much the edition changed, not extraction error.

Element counts against live:

| | Vol 2 live | Vol 2 PDF | Vol 3 live | Vol 3 PDF |
|---|---|---|---|---|
| endnote markers | 1,016 | 1,026 | 687 | 700 |
| ∞ / △ / ❖ / ☉ | 897 / 191 / 478 / 113 | 914 / 191 / 479 / 119 | 896 / 108 / 329 / 57 | 912 / 112 / 330 / 61 |
| Roman source notes | 179 | 181 | 143 | 143 |
| verse refs | 796 | 836 | 771 | 770 |
| grey (added) words | 1,645 | 1,603 | 1,280 | 1,277 |

## What is lost or approximate

1. **Endnote texts: not present** in either volume. Numbering was renumbered since 2023: in vol 2, live #174 is PDF #177. So the 2023 notes files and the live "Endnotes" commentary don't line up with this text.
2. **Stanza continuity at page breaks.** There are no paragraph markers in the PDF. With the live 2023 segments as a guide, 65 (vol 2) and 66 (vol 3) stanzas are merged across page turns. The 18 + 18 page turns where live and punctuation disagree are listed as `page_break_live_vs_punctuation` in each `issues.json`. Live isn't perfect ground truth, and new volumes have nothing to guide this.
3. **Verse-ref position.** We know the line, not the word. The reference goes before the first italic run on that line.
4. **Vector diagrams.** Handled by the importer (see above). If new images are ever needed, the rendered PNGs can include a neighbouring comma or marker, so trim them before uploading.
   - Vol 2: PDF pp. 54, 60, 130, 308, 326, 342, 348, 356, 372, 374.
   - Vol 3: PDF pp. 54, 164, 290, 334.
   - Live has 16 + 6 `<img>` tags for these.

## Errors in the PDFs, to raise with the author or designer

Page numbers are the book's own; the PDF page is 16 higher in both volumes.

**Endnote numbering.**

| Vol | Missing | Repeated | Notes |
|---|---|---|---|
| 2 | 175, 712 | 705 | The second 705 is on the margin ref "Ex. 20:21" (p. 248), in 712's slot. 175 is simply absent. |
| 3 | 250, 277 | 246, 272 | The second 246 (p. 118) and second 272 (p. 130) are both on margin verse refs, in the slots for 250 and 277. |

So **all three endnotes attached to verse references carry a stale number.** Those numbers are evidently typed by hand. They should be checked against the notes file, and the notes file should be checked for 175.

**Missing or misplaced markers.**
- Vol 2:
  - p. 368: source notes clxxxii–clxxxiv have no markers in the text, so they are not in the extraction (clxxxiv runs off the page).
  - p. 276: the gloss "∞bezeq" has no ∞ in the text.
  - p. 342: "the 28" lost its △ (the margin has ∞Ko-aḥ, ∞power, △28).
  - p. 108: the English page has no 24b daf label (recovered from the Hebrew).
- Vol 3, where one margin gloss serves two inline markers:
  - p. 4: "‘sea’∞△△" has only one △ gloss;
  - p. 88: "slow of anger∞";
  - p. 154: "EQYeQ∞ … EQYeQ∞";
  - p. 298: "KOS∞△ … ELQYM△";
  - p. 310: "‘My heart’∞△△";
  - p. 322: "hav∞ and hav∞", glossed "∞hav hav".

  Probably deliberate, but on Sefaria the second marker gets an empty note unless we copy the gloss. Also on p. 116, a stray "Ḥ" sits in the margin with no marker.

**Layout slips.** Vol 3 p. 318: the English has no stanza break before "Because She wanted to be:", but the Hebrew does. The extractor splits it to match and reports it.

## Structural comparison with production

Comparing `tz` with production segment by segment, and every PDF page with the extraction, found errors the earlier checks had missed. All are fixed:

- 35a and 49b: two segments merged, because the page-break lookup matched an earlier passage with the same words.
- 37a, 57b: source notes cut off where they wrap to a second footer line.
- 34a: a gloss on the last line of the page treated as a footer note.
- 61a: accent signs in the margin attached to the wrong markers. 29b: oversized accents on the wrong line or word.
- 21a, 39b, 49b, 52a: the ḥ of "Naḥ." and "Ḥab." put in a gloss instead of the reference.
- Verse references doubled where the PDF prints them twice, fused where two share a line, or placed before the wrong phrase.
- Italics broken around ḥ.

`check_coverage.py` now lists any printed text that doesn't reach the extraction, and `post_versions.py` warns about empty notes and malformed references. What is left comes from the PDFs: the markers and notes listed above, and references printed twice.

## What to ask the designer for

1. **The endnotes for these exact revisions** (vols 2 and 3), numbered to match, as InDesign-exported HTML, RTF or Word. This is essential. Ask them to fix the hand-numbered endnotes on verse references while they're at it.
2. **An IDML or "Export to HTML"** of each file. Optional for vols 2–3, where live text covers most of the gap. **Important for later volumes**, because it gives real paragraph boundaries and diagram images.
3. Confirmation of which drafts are final (vol 2 is "draft 24", vol 3 is "draft 12"). Re-running the extractor on a new PDF takes seconds.

## Mapping to the Sefaria data model

- **Index:** `Tikkunei Zohar` (Talmud × Integer: Daf → Paragraph). Extraction output is `{lang: {daf: [segments]}}`; `post_versions.py` merges the volumes into `payloads/payload_en.json` and `payload_he.json`. The two volumes meet cleanly at 42a / 42b.
- **Versions:** `Constantinople, 1740` (he) and `Tiqqunei ha-Zohar, trans. by David Solomon. Margalya Press; Melbourne, 2024` (en). Markup follows the live conventions, so the versions can be swapped in place.
- **Endnotes:** numbering restarts per volume, both in the PDFs and on live. The Endnotes commentary needs per-volume addressing, or an offset, when re-posted from the new notes files.
- **Mapping:** no segment numbers move. The Hebrew page has a stanza break inside 62b:3, but `Tikkunei Zohar - Vocalized` and all links use the undivided numbering, and segment numbers are shared by every version of a book. So `post_versions.py` keeps 62b at 22 segments with the break inside segment 3, as live has it. In 35a one Hebrew word moves between segments 13 and 14, and 18b and 57a each have a small Hebrew text change. `../map.py` / `../align.py` already do this for the Hebrew.
- **Locks:** the versions are locked; posting through the API needs a staff key or unlocking first. `db_replace.py` writes to Mongo directly and leaves the lock as it is.

## Posting notes

Learned posting to the `tz` cauldron:

- **The `local_settings.py` API key can't write locked versions.** Its user isn't staff, and only staff may edit past a lock. Use a staff user's key, or remove the lock and set it back afterwards.
- **Deleting a version needs a staff login, not an API key.** The texts API's DELETE checks for a logged-in staff session and ignores API keys. On `tz` the old versions were removed directly in the cauldron's own database, after backing them up.
- **Deleting and re-posting drops version metadata.** A version created through the API carries only its title, language and source. Restore license, priority, purchase info, notes and lock from the backup afterwards.
- **Small servers run out of memory under bulk posting.** The cauldron's 3 GiB web pod was OOM-killed mid-run. Posts that hit the restart page fail, and a few that looked successful came back empty. Use `--delay`, retry with `--dapim`, and always read the text back to verify.

## Re-running

See `README.md`. In short:

```
.venv/bin/python -I extract_pdf.py "<vol PDF>" work/volN  <live json>
.venv/bin/python -I post_versions.py --volume 2:work/vol2/extracted.json --volume 3:work/vol3/extracted.json \
    --live <live json> --live <live json> --out payloads      # dry run: checks + payloads + report.txt
```

- The live-text argument is optional; it resolves page breaks.
- The page range is found automatically: from p. 18 up to "About the Translator".
- On Python 3.10, PyMuPDF's `get_texttrace()` over-decrements `None`'s refcount. The script pads it so the run doesn't crash.
- Tables above were measured on the PDFs dated 21 July 2026 ("draft 24" / "draft 12"); re-run on any new draft.
