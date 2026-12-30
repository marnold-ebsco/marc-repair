# Handoff Notes

For closed-out work from prior sessions (the full `fix_marc8_diacritic_escapes`
project, the 010/880 missing-`$a` categories, the `parse_directory` phantom-entry
fix, log-formatting history, etc.), see
[docs/HANDOFF_HISTORY.md](docs/HANDOFF_HISTORY.md). This file only carries the
current state and open items.

## CHANGE 2026-12-30 (2) -- note-only 852s merged, missing 852 built (the Pitt check-in file)
- Trigger: `working/pitt_checkin-records.mrc` has 136 records with a note-only 852 (`$z`/`$x`, no location) beside ONE real location 852; `incomplete_852` dropped them (notes moved when one 852 remained, but still filed NOT FIXED). Extract: `working/pitt_incomplete_852.{mrc,mrk,tsv}`. All 136 had exactly one location 852, note-only 852s first.
- New category `merged_note_only_852` (INFORMATIONAL, NO DATA LOSS; switch `--no-split-multiple-852`): an 852 whose subfields are only `$x`/`$z` is merged into the nearest PRECEDING location 852 (else the first); `$x` carried too. `split_holdings_multiple_852` now returns a 3-tuple `(records, incomplete, merged)`. `incomplete_852` stays (POSSIBLE DATA LOSS) for any other 852 with no `$b`/usable `$c` (e.g. `$a` + `$h`); its `$x/$z` notes also move to a location 852.
- `fix_missing_852_location` (switch `--no-add-missing-852-location`, category `added_missing_852_location`; it runs BEFORE the split, so it never touches the 852s being worked on): (1) record with NO 852 -> build one with `$b Migration` (`$c` for a WMS record, 004 starts on/ocn/ocm); (2) several 852s, none with `$b`/`$c`, none with `$a` -> existing 852s untouched, ONE new `$b Migration` 852 inserted ahead of the first, notes merge into it at split time; (3) several 852s, none with `$b`/`$c`, some with `$a` -> `$b Migration` (`$c` WMS) prepended to each `$a` 852 (FOLIO's holdings mapping reads only `$b`/`$c`, so `$a` alone would not load and the split would otherwise drop every 852). `$a` NO LONGER COUNTS AS A LOCATION anywhere in this rule (user, 2026-12-30: FOLIO reads only `$b`/`$c`; the tool's philosophy is "do whatever it takes to load, change as little as possible"): a SINGLE `$a`-only 852 now also gets `$b Migration` (`$c` WMS), `$a` kept. Five existing tests were adjusted (the WMS `add_missing_852c` ones now carry a `$b`; `test_852_with_only_a_is_given_a_b_placeholder` replaces the old "usable $a is not given a placeholder"). Expect many more `added_missing_852_location` lines on real files whose 852 uses `$a` only.
- Tests: `tests/test_note_only_852.py` (+9); kitchen sink holdings gained 8 records (written counts 53 / 52 in `test_repairs_synthetic_kitchen_sink_holdings_file`). README, `docs/REPAIR_CATEGORIES.md` (generator) and switch help updated. EC2 needs the installer update.

## STATE AT END OF 2026-12-30 -- READ THIS FIRST (wins over the 2026-12-29 state further down where they differ)
- Everything is pushed; `main` = `origin/main` (code at `1b4cfd7`, plus this handoff commit). Suite 1597 passed, 9 skipped; flake8 clean. The skip count rose from 7 because `tests/test_switches.py` skips the "turn on" check for switches that are off by default (the deprecated `$9` rewrite is now one).
- Today's work, in order: "available upon request" wording (`bdac70d`); the `$9` investigation on bugfest sunflower + trillium; `removed_nonuuid_subfield_9` (`3470ed5`, `0c77ebb`); then renamed and widened to `removed_subfield_9_authority_id` (`1b4cfd7`). Details, FOLIO facts and the real-data counts are in the CHANGE section just below. Then (`2cfa72a`) moved the category from FIXED/REQUIRES ATTENTION (DATA LOSS) to INFORMATIONAL (NO DATA LOSS) and reworded its description.
- EC2 does NOT have any of today's changes (it is installed with the installer, not cloned): update it before the next real run. It also still lacks `653c1d9` / `8e3ebc5` / `a5d4a7e` from 2026-12-29.
- NEW RULE (user, 2026-12-30), also saved to memory: deprecating a rule = default off, REMOVE it from its `GROUPS` entry, label it deprecated in the switch help, the log description, the README and the docs generator, keep an opt-in test and a default-off test, note it here.
- Behaviour change to know about: a run with default switches now removes every `$9` from the 30 mapped tags (logged as a count plus a side file; filed under INFORMATIONAL, NO DATA LOSS, since FOLIO would discard or reject the value anyway) and no longer rewrites any other `$9` to `$0`. `--no-remove-subfield-9-authority-id` for an ETL that writes FOLIO authority UUIDs into `$9` on purpose.
- Open / loose ends: (1) the UUID-in-246/247/653/688 behaviour was seen on TRILLIUM only; sunflower not tried. (2) `tests/fixtures/kitchen_sink_holdings.log` is probably as stale as the deleted bib one (nothing reads either); delete it if it bothers you. (3) `loadability_tests/subfield9_uuid/subfield9_uuid_repaired.mrc` on disk (gitignored) was made with the earlier rule and still keeps UUIDs: rebuild it with the builder + `marc_repair.py --no-profile` if you need it. (4) Test records left on the bugfest tenants: `s9-*`, `s9b-*` on both, `s9c-*` (13 raw + 13 repaired) on trillium only, plus four dead jobs on sunflower (32572-32575). (5) 9XX relocation of meaningful local `$9` data: discussed, not built (see below). (6) Still untracked and not mine: `sample_files/`, the `kitchen_sink_bib_2026*/` run folders, `tests/test_idempotent.py`, the 2026-12-18 loadability run extras.

## CHANGE 2026-12-30 -- `$9`: new `removed_subfield_9_authority_id` REPLACES the `$9` -> `$0` rewrite (pushed as `3470ed5`, `0c77ebb`, `1b4cfd7`)
- Why (tested on bugfest sunflower AND trillium; test records + builders in `loadability_tests/subfield9/`, `subfield9_1xx2xx/`, `build_subfield9*.py`; each file loaded raw and repaired; loads go through the Data Import UI only, the API upload stalls at NEW/INITIALIZATION as before):
  - FOLIO's mapping rules (`GET /mapping-rules/marc-bib`, identical on both tenants) map `$9` -> `authorityId` in 30 bib tags: 100 110 111 130 240 246 247, 600-662 (not 659/660/661), 688, 700 710 711, 800 810 811 830. The id must match FOLIO's UUID pattern.
  - Data Import silently DROPS `$9` on the authority-linkable tags (1XX, 240, 6XX, 7XX, 8XX), even a real-looking UUID. It KEEPS `$9` everywhere else (245, 250, 255, 260, 264, 210, 222, 020, 035, 891 all load as written). A non-UUID `$9` in a mapped tag that import does not strip rejects the WHOLE record: raw 246 -> `must match "^[0-9a-fA-F]{8}-..." [alternativeTitles[].authorityId]`. VERIFIED on trillium 2026-12-30 (`loadability_tests/subfield9_uuid/`, raw job 14044, repaired 14045): a bare number in 247, 653, 654, 656, 657, 658, 662 or 688 rejects the whole record the same way (8 of 13 raw records); the repaired file (made with the earlier non-UUID-only rule) loads 13/13. A well-formed UUID `$9` loads in 246/247/653/688 whether or not the authority exists (even a real one): FOLIO checks only the pattern, stores it as `authorityId` on the instance (alternativeTitles / subjects) and quickMARC reports a partial link (`authorityId` only). UI (user, 2026-12-30, oin00110320783): the 246 row shows greyed read-only boxes and an eye icon; the eye opens the MARC authority app EMPTY (no search, nothing displayed); saving breaks nothing. Harmless but useless and confusing, and a UUID from another system cannot be told stale from good -- hence the rule now removes UUIDs too. Sunflower not tested for this.
  - The old rewrite never broke a load or a quickMARC open/save (API and UI, both tenants); linking a 650 afterwards works on both (FOLIO replaces the bogus `$0`, drops the extra `$0`, writes its own `$9` UUID). It rescued the 246 by accident but turned local keys into meaningless `$0` values and would turn a FOLIO link UUID in `$9` into a `$0`.
  - Real data: psu_a 690 `$9` in 321 records (891: 643 = the OCLC/CONSER embedded-holdings convention `$9 853/863`; 020: 37 `Active Record`; 650/651/700: 7 bare numbers = old authority keys; 035: 1; 505: 2); `ub_bib_records.mrc` 11,911 (035, `(DLC)...` and local codes); nashvillestate 131. None is a UUID or URI. Why Sierra uses `$9`: not found (no docs); the 891 use is a holdings convention, not authority linking.
- Built: `remove_subfield_9_authority_id` (patching.py), switch `--remove-subfield-9-authority-id` (default ON, bib, group `heading-cleanup`), category `removed_subfield_9_authority_id` in INFORMATIONAL, NO DATA LOSS (moved there in `2cfa72a` after the user pointed out FOLIO discards or rejects that value anyway, so nothing FOLIO would keep is lost; the description now says so; no longer in the always-full set; README, REPAIR_CATEGORIES.md and the test updated). If a user on EC2 does not see it, look under Informational, and update the EC2 install (install.sh) since the rule is from 2026-12-30. The log shows only a count per tag (`2 $9 subfield(s) removed: 246 ×1, 650 ×1. A complete list is available upon request.`; the reason is in the category description) and every removed value goes to `<log>_removed_subfield_9_authority_id.txt` (same mechanism as `added_default_008`). EVERY `$9` in those 30 tags is removed, UUID or not (decided 2026-12-30 after the trillium UUID test: a UUID kept in 246/247/653/688 is stored as a dangling `authorityId`, the authority app opens empty, and no one can tell stale from good; FOLIO writes its own UUID when a heading is linked in that tenant). Every other tag is untouched. Runs before the old rewrite. ONE CASE WHERE REMOVING A UUID DOES HARM (user, 2026-12-30): someone's own ETL that deliberately writes FOLIO authority UUIDs into `$9` and runs this tool as a step -- they must pass `--no-remove-subfield-9-authority-id`; stated in the README, `REPAIR_CATEGORIES.md` and the switch help (judged unlikely: only colleagues know the tool). (First built as "remove only a non-UUID" as `--remove-nonuuid-subfield-9` / `removed_nonuuid_subfield_9`, pushed as `3470ed5`, then renamed and widened the same day; no alias kept.)
- DEPRECATED: `--normalize-subfield-9` (`normalized_subfield_9_to_0`) is now OFF by default and labelled deprecated in help, log description, README and `docs/REPAIR_CATEGORIES.md`. Kept as an opt-in so old command lines work; remove it later. It is no longer in the `normalization` group (a deprecated rule leaves its group, so a group switch cannot turn it back on). If anyone opts in, it also rewrites a UUID `$9` (a FOLIO link) to `$0`.
- Tests: `TestRemoveSubfield9AuthorityId` + the default-off test; the old `$9` tests now use a 500 and the deprecated rewrite needs `--normalize-subfield-9`. Kitchen sink gained `ks-sub9-removed`. The stale sample `tests/fixtures/kitchen_sink_bib.log` was deleted (nothing read it; dated 2026-12-09). `kitchen_sink_holdings.log` is probably stale too: left alone.
- Discussed, NOT built: moving meaningful local `$9` data to a 9XX field (opt-in, library names the tag, refuse 999, keep 891 in place, carry the source tag/heading). Build only if a library asks.
- Leftovers on the bugfest tenants: ~120 test instances (`s9-*`, `s9b-*` 001s) on each of sunflower and trillium (linked and edited ones included), and four dead jobs on sunflower (32572-32575) from the failed API upload. Harmless; delete if the tenants get crowded.
- EC2 needs the installer update to get this (it is installed, not cloned).

## FIX 2026-12-29 (3) -- psu_a: literal "|" turned into a delimiter, first-subfield uppercase codes, 907a label (pushed `653c1d9`)
- Real psu_a data (`working/psu_a_2026-11-13.mrc`): 720 `recovered_miscoded_subfield` entries, 676 of them the SAME defect (`=092 $Electronic Book -> $aElectronic Book`, ebook feed); the rest are a handful of lost codes and a literal `|` (imprints "De|G Press", "Brill|Sense", "Ambra|V", German titles "Ent|grenz|ungen") that the source turned into subfield delimiters.
- New rule 2b in `recover_invalid_subfield_codes`: an uppercase-led bad subfield cutting a word of the previous text subfield (prev ends on a letter; the bad part starts lowercase/space/`,;:`) is joined back with `|` (context "pipe restored in text"), BUT only where `_guess_lost_code` has no answer for that tag/position. No tag or client list: a structural lost-code slot (650 after `$z`, 700 with no `$t`) wins, which keeps the Nashville cases. Known limit: a real pipe where a slot exists is indistinguishable from a lost code. Not detectable: a pipe followed by a lowercase letter that is itself a valid code (`Ent|grenz|ungen` -> `$g`, `$u`).
- Old rule 3 was wrongly lowercasing the code of a field's first subfield when the field has no `$a` (`$DLC` -> `$dLC`, `$PE1628` -> `$pE1628`, `$DHHS publication` -> `$d...`); now those fall to rule 4 (lost `$a`). Also stopped it turning `De$G Press,` into `$g Press,`.
- Log labels: `(001 X)` is now `(907a X)` when the id came from 907 $a (a `RecordId`, i.e. Sierra); the legend line says so. Sirsi 002 ids still show `001`.
- DONE: identical entries (same detail text, >= 5) in a NO DATA LOSS category are collapsed to one `\t×676\t<detail>` line followed by every record label, wrapped (`collapse_identical_entries` in `report.py`; nothing dropped, no option). DATA LOSS / POSSIBLE categories are never collapsed. Tests: `tests/test_log_collapse.py`.

## STATE AT END OF 2026-12-29 (older: the 2026-12-30 state above wins where they differ)
- Everything is pushed; `main` = `origin/main` at `ebd01a9` (this note may add one commit). Suite 1577 passed, 7 skipped; flake8 clean.
- Pushed today, newest first: collapse of identical NO DATA LOSS log entries (`8e3ebc5`); psu_a pipe / uppercase-code / 907a-label fixes (`653c1d9`); duplicate-recode entry wording `585edf1` (entries in `moved_duplicate_dropped_subfield` / `merged_duplicate_040_dropped_data` now end `DATA LOSS`, matching the header; a demoted-only 040 merge says `NO DATA LOSS`; `TestEntryCallMatchesSectionHeader` ties entry call to header); streaming accent scans + progress bar (OOM on a 1.4 GB file, verified on EC2) -- see the sections below.
- EC2 has the streaming scans and progress bar. It does NOT yet have `653c1d9` / `8e3ebc5` / `a5d4a7e` (the pipe fix, the 907a labels, the collapsed log lines, the new size-bar progress line): update with `install.sh`, rerun `psu_a_2026-11-13.mrc`, expect `×676` on the `092` line, `(907a ...)` labels and a `[####...] NN% (x of y MB) | ETA` progress line.
- Progress line (bib run) is now a size bar: `[###.......]  16% (160 of 1,000 MB) | ETA 8m56s | elapsed 1m42s` (shared `progress_bar` in `common.py`, also used by the accent-scan bar). Falls back to record counts only if the input size is unknown.
- DECIDED 2026-12-29 (do not build): no 092->099 move; no attempt at a pipe followed by a valid-looking code (`Ent|grenz|ungen` -> `$g`/`$u`: undetectable); Sirsi 002 ids stay labelled `001`.
- PIPE CAUSE: TABLED by the user 2026-12-29 (findings and the next step are in the "PIPE -> DELIMITER cause" bullet below; resume only when asked).
- WATCH FOR (act only if seen in real data): a real pipe inside a field where a lost-code slot exists (650 after `$z`, 700 with no `$t`) is read as a lost code.
- TO DO: audit the remaining full-file reads (`fh.read()` / whole-file `findall` on the input) for memory on big files; the three accent scans were the ones that OOM-killed a 1.4 GB run.
- PIPE -> DELIMITER cause, studied 2026-12-29 (`/tmp/pipe_study.py` over the original client files; NOT conclusive): (1) psu_a has ZERO literal `|` in any data field (tag >= 010) in 703,688 records, while other clients have a few (NSCC/Nashville 3 in 510 + 1 in 082 per ~48k records; GTU 2 in 505 per 405k; ub 15 in 700 per 70k) -- so in psu_a every pipe appears to have been converted, which points at a systematic step, not random damage. (Beware: `|` is also the 008 fill character, so count data fields only.) (2) The 16 records with a restored pipe are all vendor/e-resource records (001 shapes `EBC#` x10 Ebook Central, `JOAon#` x5, `on#` x1), not locally cataloged ones. (3) GTU (Sierra, 405k records) shows no uppercase bad codes at all, so it is not affected; NSCC/Nashville (not Sierra) have 50 odd-code records but no pipe-shaped ones; HACC and ub (Symphony) none. (4) Not checked: bucknell (3 GB), WTS (only repaired copies on disk). The damage is already in the export file; the data cannot say whether it happened when Sierra loaded the vendor records or at export. NEXT STEP (needs the Sierra/vendor side): take one affected vendor record (e.g. EBC4880140 "De|G Press", JOAon1141019683 "Brill|Sense") from the ORIGINAL vendor file and see whether it carries a literal `|`. If yes, the Sierra load is turning it into a delimiter (Sierra shows delimiters as `|` in its editor, so looking at the bib in Sierra cannot settle it). If the export step is the cause, ask whether it can be fixed at source. Meanwhile `recovered_miscoded_subfield` ("pipe restored in text") covers the detectable cases.

## FIX 2026-12-29 (2) -- whole-file accent scans stream instead of reading the file whole (pushed with this note)
- Bug: on EC2 (15 GiB RAM, no swap) `marc_repair` on a 1.4 GB `a_2026-11-13.mrc` printed "Scanning input file for misread-accent evidence..." then `Killed` (OOM, no traceback). `build_misread_accent_index` read the whole file, decoded it, NFC-copied it, `re.sub`-copied it and built a list of every word.
- Fix: new `_iter_record_chunks` in `marc_repair_lib/marc8.py` (16 MB chunks cut at 0x1D; `_SCAN_CHUNK_BYTES` is monkeypatchable). `build_misread_accent_index`, `build_marker_accent_index`, `build_marc8_corpus_index` all use it. Tests: `TestChunkedWholeFileScans` (tiny chunks == unchunked; no trailing terminator).
- Progress bar added to the same helper (`a97d979`): `[####....] 40% (560 of 1,400 MB)`, in place on a tty, a line every 10s when redirected. Silent until a scan has run `_SCAN_PROGRESS_AFTER_SECS` (15s). Byte-based, so no record count needed. Test: `test_progress_shown_only_for_slow_scans`.
- VERIFIED 2026-12-29: the streaming version (before the progress bar) ran to completion on the real 1.4 GB file on EC2. The progress bar was also confirmed working on the real file (user, 2026-12-29). Other full-file reads elsewhere (e.g. other `fh.read()` on the input) were not audited.

## FIX 2026-12-29 -- note-only 852s no longer get a `Migration` location (pushed `02e44a9`)
- Bug (Pitt MFHD check-ins, 217 of 2,882 records got FOLIO location `Migration`): a source record with `$z`-only 852s plus one real 852 (`$b` code). `fix_missing_852_location` ran BEFORE `split_holdings_multiple_852`, gave each note-only 852 `$bMigration`, so the split made one holding per 852 and only one sibling kept the real code (`.cID`, `.cID-2`, `-3`).
- Fix (patching.py): `fix_missing_852_location` skips an 852 when another 852 on the record has a usable $a/$b/$c. `split_holdings_multiple_852` drops such location-less 852s as `incomplete_852` and moves their `$z` notes onto the one remaining 852 (log detail says so). No new switch/category: both ride existing switches (`add_missing_852_location`, `split_multiple_852`). Tests: `tests/test_note_only_852.py`.
- NOT changed: a record with a single location-less 852 and no other location still gets `Migration` (user's point 3, "never emit Migration", not done); a record with several REAL 852s plus a note-only one drops the note-only one's text to the log, not merged.
- Needs a human: 3 records with `$b` = `a` (`.c10244906`, `.c10245054`, `.c10245066`; add an `a` row to `locations_mfhd.tsv` or pick a code), `.c10195737` (no `$b` anywhere), `krf` -> `crf` in `locations_mfhd.tsv` (typo?).
- NEXT: re-run the repair on `pitt_checkin-records.mrc`, then count `Migration`/`a` in the prepped 852 `$b` (expect ~1 + the 3 `a`) and the `e5e0c3dd-...` UUID count in the transform output (expect ~1 + 3). Open idea: extract the distinct `$z` note texts and have the data owner say which are staff-only (route to `$x`) vs public.

## CHANGE 2026-12-28 (6) -- prompt order: deleted-records question first, then the split offer (committed on `main`)
- `run()` now calls `resolve_remove_deleted_records` BEFORE `_offer_merged_checkin_split`; the sub-runs inherit the answer (no second prompt). Order on a terminal: profile, remove deleted [y/N], NOTE + split [Y/n], bib files / output folder, then (bib half) source system.

## FIX 2026-12-28 (5) -- merged-record hand-off no longer skips silently (committed on `main`)
- First EC2 run on the Pitt file (iteration_1/source_data/holdings) showed the flag (2669 NOT FIXED) but NO note or prompt: `split_merged_checkins.py` was not installed yet (the first installer run only replaces `install.sh`; a second run fetches the new file list's files). The offer used to return silently on ImportError.
- Now the 500-record scan uses the library (`find_merged_bib_holdings` over `iter_repair_stream`), so the NOTE always prints; with the tool missing it says to run `install.sh` again. Test added.

## DONE 2026-12-28 (4) -- marc_repair detects merged check-in records and hands off to the splitter (committed on `main`, NOT pushed)
- `--check-merged-checkin-records` (holdings, default on, category `merged_bib_holdings_record`, NOT FIXED, header + count only): a holdings-type record (leader/06 u v x y) with a 245, an 852 and 2+ 008s. `find_merged_bib_holdings` in `patching.py`.
- Hand-off in `cli.run()` (`_offer_merged_checkin_split`), before the deleted-records prompt: scans the first 500 records with `split_merged_checkins.scan_file`. If any look merged it prints a NOTE; from a terminal it asks "Split ... then repair the holdings and bib files? [Y/n]", runs the splitter (which asks for the bib file(s) already loaded and the output folder, default = the input's folder), then re-enters `run()` once for `X_holdings.mrc` (as `--repair-holdings`) and once for `X_bibs.mrc` (bib pipeline), with this run's switches. "n" carries on with the normal holdings repair. Without a terminal it only prints the NOTE and the command to run. The switch off = no scan, no prompt. An install without `split_merged_checkins.py` skips it silently.
- `split_merged_checkins` itself now asks for the existing bib file(s) and the output folder when run from a terminal and they were not given (`--no-prompt` to stop that).
- Tests: 9 more in `tests/test_split_merged_checkins.py` (hand-off, decline, no-terminal, switch off, prompts). 1544 pass; docs regenerated.
- NOT DONE: `--out` is ignored on a hand-off run (outputs are derived from the split folder); the bib repair uses the holdings profile's settings (same convention as `--split-bib-holdings`), so a bib-specific profile is not applied.

## DONE 2026-12-28 (3) -- `split_merged_checkins.py` for merged Sierra check-in records (committed on `main`, NOT pushed)
- CORRECTION to entry (2) below: `pitt_checkin-records.mrc` (Pittsburg State) is NOT plain holdings. Every record is a Sierra bib + check-in record MERGED into one (leader 06 = y, but the whole bib description is inside; 001/003/004/005/008 repeat once for the bib and once for the holdings). The "bib 008 copied in" and "001 = 004 = bib number" explanations in (2) were wrong.
- Tool: standalone `split_merged_checkins.py` (repo root; also `split_merged_checkins` wrapper from `install.sh`, listed in its file list, README table). `split_merged_checkins IN.mrc --existing-bibs psu_a_2026-11-13.mrc -o DIR` writes `_holdings.mrc` (all check-ins), `_bibs.mrc` (only bibs not in the existing file; all distinct bibs without `--existing-bibs`) and `_split_report.txt`. Field routing is in its docstring: bib 001 = the non-`.c` one, holdings 001 = `.c########`; 004 -> the bare 7-digit number (`.b18462133` -> `1846213`, no `.b`, no check digit), numeric 004 and numeric 001 dropped; 005 by fraction; 008 by holdings layout; 007 -> holdings (and bib when bib 008/23 is a/o); 852-855, 863-868 holdings; 856 both; the rest -> bib, with 907 $a rewritten to the bare number; bib leader 06 -> a, 07 -> s. Bytes are not re-encoded (Latin-1 in/out).
- Why bare number: PSU bibs (`psu_a_2026-11-13.mrc`, 703,688) all have a 7-digit 907 $a (no .b); 2,638 of 2,669 check-in `.b` numbers matched it before the split.
- Pitt result: 2,669 holdings, 1,989 distinct bibs, 1,958 already in the bib file, 31 MISSING (one check-in each, all have 245/008/040; none of their OCLC numbers is in `psu_a`) -> written to `_bibs.mrc`. Both outputs run clean through `marc_repair` (`mark-holdings`: no duplicate-001, no extra-004, no NOT FIXED; `mark-bib`: 31/31). Output in `working/pitt_split/`.
- NOT VERIFIED: no FOLIO load of the 31 bibs or of holdings with a bare-number 004 (assumes FOLIO takes the bib HRID from 907 $a). Ask whether the 31 are missing on purpose (deleted/suppressed). 46 check-ins have a bib half that differs from another check-in of the same bib (e.g. 092/086); the first one is used. A "looks like merged records" detector in `marc_repair.py` was proposed but NOT built.
- Tests: `tests/test_split_merged_checkins.py` (8). 1535 pass.

## DONE 2026-12-28 (2) -- holdings: bib-side fixes ported (see CORRECTION in (3) above) after the Pitt check-in log review (committed on `main`, NOT pushed)
- Source: re-ran `pitt_checkin-records.mrc` (`--profile mark-holdings`); every record had TWO 008s (a copied-in 40-byte bib serial 008 plus the holdings 008), all leaders have byte 9 blank (MARC-8), 001 = 004 = bib number on every record.
- `--remove-non-holdings-008` (group duplicate-fields, default on, `removed_non_holdings_008`, POSSIBLE DATA LOSS, original quoted): with several 008s and exactly ONE holdings-layout (008/06 in `012345u|`, 008/07 in `cdefghmnpquz|`) drop the others. Ambiguous records are left alone. Pitt: 2,669 removals.
- `--transcode-holdings-marc8` (group marc8-encoding, default ON as requested): runs `transcode_marc8_to_utf8` on a holdings record containing ESC. Failure -> `transcode_marc8_failed` + the old `holdings_escape_sequence` flag; a record that already declares UTF-8 (leader/09 `a`) is a no-op and is still flagged. Pitt: 1 record (`May 2013\x1b(N[\x1b(BD`) converted; NOT checked against a FOLIO load. Other records are not transcoded (no ESC), and the output leaders are unchanged for them.
- Log: link-only (only `$8`) 863-868 removals counted, not listed (57 of 64 on Pitt); `duplicate_identifier` adds a note when 001 equals the 004; a 008 truncation whose cut-off tail is all blanks is now `fixed_008_length` (no data loss), not `truncated_008` (bib too).
- OPEN: Pitt holdings share the bib number as 001 (508 ids on 1,188 records) -- check what FOLIO does with duplicate holdings HRIDs before loading. Not changed.
- Tests: 5 new in `test_marc_repair_holdings.py`, one updated in `test_marc_repair_core.py`; 1526 pass; docs regenerated.

## DONE 2026-12-28 -- holdings 863/864/865 without `$a` kept when `$i` has content (committed on `main`)
- Trigger: `pitt_checkin-records.mrc` (2,669 holdings records) logged `removed =863/864/865 ... (missing required $a; content discarded)`. Most of the ~250 discarded fields carried real chronology (`$i1886-1889$j07-04$k5-20`) with only an empty `$a`.
- Change: 863/864/865 are now checked against {`$a`, `$i`} (`HOLDINGS_ENUM_CHRON_TAGS` / `HOLDINGS_ENUM_CHRON_VALID_CODES` in `patching.py`, called from `cli.py`), the same idea as 853/854/855's {a,g,i}. 866/867/868 unchanged (`$a` only).
- Still removed and logged: fields with neither `$a` nor `$i` content (link-only `$8`, `$8$w`, empty `$i`). Pitt file: removals 863-868 fell ~250 -> 63.
- NOT VERIFIED: no live FOLIO import of an 863 with `$i` but no `$a`. The assumption rests on the 853-855 precedent. Test it on a tenant, as was done for bib 7xx (see "FOLIO load results depend on the tenant's stored mapping rules").
- Test: `test_863_without_a_kept_when_chronology_present`; docs regenerated (`docs/REPAIR_CATEGORIES.md`).

## DONE 2026-12-23 -- stale-venv detection (pushed `823a3ca`)

Cause: install.sh builds the venv with plain `python3 -m venv`; on a mise machine `python3` is a floating alias, so after it
moved 3.14 -> 3.15 the venv's packages (under `lib/python3.14`) were invisible (pymarc missing, "No module named pip" in
self-update). Built: `self_update.venv_built_version / venv_mismatch_message / rebuild_command`; `cli.main()` checks before
`self_update.handle()` (exit 2, names both versions and the rebuild command; silent outside a venv or without pyvenv.cfg);
install.sh sets RECREATE_VENV=1 when pyvenv.cfg's version differs from `python3`; hints added to the "pymarc not installed" and
"self-update failed" messages; tests in `tests/test_venv_version.py`. README Installation has a callout.
EC2 (WTS box) fixed: needed `./install.sh --dir . --recreate-venv` TWICE (first run only updates install.sh). Any other EC2
whose alias already moved needs the same manual step once; boxes that haven't moved heal themselves on the next self-update.
Lesson: write helper scripts to the WSL path (`//wsl.localhost/ubuntu-24.04/tmp/`) and run them with `wsl.exe -d Ubuntu-24.04
bash`; a Git Bash heredoc to `/tmp` lands on the wrong side, and a stale `/tmp/p.py` once ran by mistake (deleted).

## STATE AT END OF 2026-12-22 -- READ THIS FIRST (older sections below may still say "not merged")

All three fixes below are MERGED into `main` and PUSHED (`feature/per-record-encoding`, the per-field fix, the marker engine and the
misread-accent fix are all in `main`; the feature branches can be deleted). 1495 tests pass. README and `docs/REPAIR_CATEGORIES.md`
describe the three new behaviours. Open items, none started: (1) a word list (es/pt/fr/en, accented) for ~1,000 UBahamas records whose
corrected word never appears in the file; (2) ~148k unresolved GTU marker occurrences (short French/English fragments) -- language-aware
defaults or a word list; (3) the German lost-`ä` tilde pattern in GTU (318 records, below); (4) spot-check WTS (60 tier-A subfields) and
run `fix_misread_marc8_accents` on other UTF-8 exports; (5) real Latin-1 `e9` conversion under a blank leader and holdings transcode
are still not done; (6) the earlier "NEXT WEEK" list from 2026-12-18 (FOLIO control-character load tests etc.) is untouched. EC2:
update through the installer, not git. Throwaway scripts of the day live in `working/` (`count_latin1_marc8.py`,
`measure_esc_marker.py`, `dryrun_reverse_marc8.py`); run output is in `working/gtu_speed/` (~1 GB) and `working/ubahamas_run/` --
delete when no longer needed.

## SESSION 2026-12-22 -- encoding-damage measurements and the plan (details of the day; steps 1-3 are DONE, see the STEP notes below)

**Plan, in this order (token figures are guesses; `build_marc8_corpus_index` / `fix_marc8_b2_umlaut` not read yet):**
1. **Per-field fix** (the "better fix" of 2026-12-21; ~120-200k): decide per FIELD in `reinterpret_utf8_record` / the transcode
   path instead of per record, so the 4,923 GTU mixed records (UTF-8 fields plus ESC fields) come out right. NEW branch from `main`.
2. **Corpus engine for the `ESC p + ESC s` marker** (~150-250k, separate branch, AFTER 1): accept a guessed accent only if the
   SAME word already appears with a real accent elsewhere in the file and the file gives exactly one answer. Reuse
   `build_marc8_corpus_index` if it fits. New switch/group/gating/docs/tests required.
3. **UBahamas pattern as a second candidate set for that engine** (~40-80k after 2; ~100k+ alone). Do NOT build it standalone.

**STEP 1 DONE 2026-12-22 on branch `feature/per-field-encoding` (committed, NOT merged, not pushed).** `transcode_marc8_to_utf8(parsed,
utf8_per_field, utf8_fields)` (`marc8.py`): in a blank-leader record with an ESC anywhere, an ESC-free non-ASCII subfield that is valid
UTF-8 is read as UTF-8, the rest as MARC-8. Gated on `--fix-record-encoding` and a Latin-1 file read; logged under the existing
`relabelled_utf8_record` (wording in `report.py` widened). The ESC-anywhere guard in `reinterpret_utf8_record` is deliberately KEPT
(those records go through the transcode). 1476 tests pass (3 new in `TestRecordEncoding`). GTU full run (`working/gtu_speed/`):
main 258 s vs branch 287 s (+11%, single runs, may include noise); 4,847 of 404,956 records changed, all spot-checked ones are
real fixes (`Søren`, `Regulæ`, `©1988`, `¡.`); double-encoding-looking records 202 -> 202 (no regression). Merge decision pending the user.

**STEP 2 DONE 2026-12-22 on branch `feature/marker-corpus-engine` (committed, NOT merged, not pushed; per-field branch IS merged
into local `main`, `fee2142`).** `--fix-marc8-marker-accents` (default ON, group `marc8-encoding`, category
`restored_marc8_marker_accent`, NO DATA LOSS): `build_marker_accent_index` (one extra full read of a Latin-1 file) maps each word
spelled correctly with ANSEL accents to its accents; `fix_marc8_marker_accents` runs AFTER the transcode on `letter + U+207A` and
restores the accent only if every correct spelling in the file agrees (support needed: 3-letter words 10, 4-letter 3, longer 2).
Deliberately post-transcode: removing the ESC marker before the transcode would turn off the per-field UTF-8 decision (it keys on
ESC anywhere in the record). Bug found by the end-to-end test: the subfield-code letter after `\x1f` was glued to the first word.
GTU full run (`working/gtu_speed/engine/out.mrc` vs `.../branch/out.mrc`): 44,636 records changed (11%), 110,898 word fixes,
4,140 distinct words (fur 14,442, uber 4,462, Tubingen, Gottingen, Beitrage, Munchen, ... all spot-checked as correct);
records still holding a U+207A 73,466 -> 53,741; occurrences 259,427 -> 148,468 (43% resolved). Time 246 s vs 287 s for the
per-field branch (single runs; no slowdown seen, differences are noise). 1486 tests pass. NEXT: step 3 (UBahamas pattern as a
second candidate source for this engine), or a language-aware default for the remaining ~148k occurrences (French/English fragments).

**STEP 3 DONE 2026-12-22 on branch `feature/misread-marc8-accents` (committed, NOT merged, not pushed; the marker-engine branch IS merged
into local `main`, `b797531`).** `--fix-misread-marc8-accents` (default ON, group `marc8-encoding`, category `fixed_misread_marc8_accent`,
NO DATA LOSS): UTF-8-read files only (`encoding_used == "utf-8"`; a Latin-1 read skips it). `build_misread_accent_index` counts every
non-ASCII word of the NFC-normalised file; `fix_misread_marc8_accents` reads a word back as MARC-8 (`marc8_to_unicode`) when all its
non-ASCII characters are U+00E0-U+00FE each followed by an ASCII letter, and rewrites it only if the converted word appears >= 2 times in
the file. NOT "more often than the damaged form": that test was tried first and rejected because in UBahamas the damaged spelling is
often commoner (`Josâe` 84 vs `José` 54). A subfield is NFC-normalised only when a word in it is rewritten. Shares the
accept-only-if-the-file-spells-it-correctly rule with the marker engine but NOT its code (different evidence index).
**UPDATE (same day): threshold lowered from 2 to 1 correct spelling** (`_MISREAD_MIN_SUPPORT = 1`) after measuring what was left:
converted form appears once = 151 words / 309 uses / 186 records (24 of 24 sampled right); converted form NEVER appears = 1,672 words /
3,271 uses / 1,178 records, a MIX of real damage (`Atenciâon`, `marðco`, `Atatèurk`) and valid text that converts to something else
(`Sebastião` -> `Sebastiô`, `español`, `Esthétique`, `Cézanne`); only a word list (es/pt/fr/en, accented; none found locally) could
split it. With threshold 1: 622 records (was 522), 1,423 word fixes (was 1,123), 189 NEW distinct fixes, 45 of 45 sampled right;
26 s; 1495 tests pass. Record 001 `20578` 520: `Napolâeon` -> `Napoléon` fixed; `Josâephine` and `nâee` NOT (file has no correct
`Joséphine`/`née`); the `{7f0292}` hex part is untouched (owned by `suspect_hex_encoded_marc8`).
First-pass numbers (threshold 2): UBahamas `BIB_RECORDS-marc.exp.20261207.1049` (70,499 recs): 522 records changed, 1,123 word fixes, 392 distinct (`José` 52+18,
`Brasília`, `Gusmão`, `Fundação`, `München`, `María`, `für`, `América`, `Jürgen`, `política`, `siècle`...); 40 random once-seen fixes
all looked right except `Hãeakan -> Hêakan` (probably should be a ring-a; unresolved). Tier-A leftovers 252 -> 2 subfields. Time 26 s vs
22 s before (single runs). 1494 tests pass. Not tested on GTU/WTS/CU (their damage is different; WTS has 60 tier-A subfields, not
spot-checked). Known limits: the evidence counts damaged spellings too, so a converted form that is itself a damaged spelling of
something else could pass (seen once); and `áa` -> `à` etc. depends on the file.

**GTU marker measurement** (`working/measure_esc_marker.py GTU_bibs.mrc`): 586,383 marker tokens in 115,367 records. Corpus
evidence in the same file resolves ~30% of occurrences to one accent, 7% ambiguous, 63% no evidence (by DISTINCT word only ~2% have
evidence). By record language: ger 55% resolved, ita 30%, eng 19%, fre 16%, spa 9%. The marker is NOT always an umlaut: confirmed
German words are fur/Beitrage/Universitat/uber/Munchen/Gottingen/Tubingen (umlauts); French/Italian words show other accents
(the script's accent LABELS are off by one -- do not trust them; check the LoC code table). Top unresolved: short French/English
fragments (`re+`, `me+`, `de+`, `bibliothe+`, `universite+`) -> would need a language-aware word list or per-language defaults (guesses).

**Lost-`ä` tilde pattern (GTU, found 2026-12-22 while reviewing the per-field diff; NOT built, low priority):** words like
`Ans̃tze`, `universit̃t`, `beitr̃ge`, `verh̃ltnis` -- a combining tilde on a CONSONANT where an `ä` was lost (same in `main` and the branch,
so unrelated to the per-field fix). Count on the branch GTU output (`/tmp/tilde.py` logic, not saved in the repo): 960 words, 657
subfields, 318 records (0.08%); 752 of 960 in German records; top words universit~t 94, beitr~ge 39, identit~t 18, verh~ltnis 15,
verst~ndnis 12. Corpus corroboration is weak (my check wrongly accepted plain `a`; ~24% looked unique, ~59% no evidence). Exclude real
tildes (`nguye~` = Vietnamese). Possible German-only rule: consonant + tilde in a `ger` record = `ä` (a guess; review first).
Not in UBahamas (1 word).

**Latin-1-misread MARC-8 accents (UBahamas)** (`working/count_latin1_marc8.py FILE`): MARC-8 combining bytes read as Latin-1/cp1252
letters, e.g. `Josâe` for `Jose`+acute, `Gollâas`, `Lèofstrèom`, `Franðcois`. The file stores some accents DECOMPOSED (letter + combining
mark), so NFC-normalise before counting (my first count missed this and said ~220). Today's file
`working/BIB_RECORDS-marc.exp.20261207.1049` (70,499 recs, all leader/09 `a`): Tier A (the corrected word also appears correctly
elsewhere) 252 subfields / 193 records; looser "stays in Latin-1" set ~1,870 subfields / ~1,010 records (samples were real damage, not
all reviewed). Other files: Bucknell sample Tier A 0 (looser hits are natural German like `Länder`, false positives); CU repaired 2
(source typos); WTS repaired9 60 subfields / 52 records (not spot-checked); GTU not testable (all blank leader). Our repair does NOT
cause or change this: counts are identical before/after repair on UBahamas (`sample_files/ub_bib_records*.mrc` and today's run) and WTS
(`libsplit` vs `repaired9`). `working/dryrun_reverse_marc8.py`/`dryrun_report.txt` (a migration-dir file not on this machine) converts
valid accents too (`América` -> `Amřica`, `©` -> `♭`), so it is NOT safe to apply blindly; only the corroborated cases are.
Today's UBahamas repair run (mark-bib profile, source system unset because no tty): 70,499 records, 0 not fixed; output
`working/ubahamas_run/ub_20261222T145813Z/`; there is also a duplicate stray run folder `BIB_RECORDS-marc.exp.20261207.1049_20261222T145807Z` to delete.

**Reading list given to the user** (titles only, links unverified): Spolsky "Absolute Minimum ... Unicode"; Python Unicode HOWTO; LoC MARC 21
"Character Sets and Encoding Options"; Wikipedia MARC-8, ANSEL, ISO/IEC 2022, Mojibake, Unicode equivalence.

## START HERE -- picking up after 2026-12-18 (written when the user stopped for the weekend)

**Where things are.** Repo `/home/marnold/scratch/marc_repair`, checked out on `main`. Everything below is COMMITTED LOCALLY;
NOTHING WAS PUSHED (remote `origin`). Untracked `sample_files/` and some `loadability_tests/runs/...` logs are deliberate
leftovers, not part of any commit. Run everything in WSL (the Windows `require-wsl.ps1` hook was fixed today to use a literal
path; running `claude` from an Ubuntu terminal inside the repo is the surest way to avoid Windows-shell mistakes).

**Done today (all on `main` except the last):**
- `--remove-control-chars` (aliases `--strip-control-chars`): NUL and ESC stripped from subfield text; INFORMATIONAL
  `stripped_control_chars`. Verified on `loadability_tests/records/6_encoding.mrc`, NOT yet loaded into FOLIO.
- Emoji double-encoding fixed (C1 control characters added to the mojibake table).
- Authority records (leader/06 `z`) set aside unchanged in `<output>_authority.mrc`; `--no-check-authority-records` undoes it.
  Authority handling itself is NOT done (see "TO DO LATER -- AUTHORITY RECORDS" below).
- Branch `feature/per-record-encoding` (NOT merged): relabel UTF-8 bytes under a MARC-8 leader (`--fix-record-encoding`),
  and the honest log for a dangling accent (`--check-dangling-marc8-accent`). 1477 tests pass on it; `main` has 1471
  (it lacks the encoding branch). On 2026-12-18 `main` was merged INTO the branch, so the branch also has the authority guard and this section
  (1482 tests pass there); merging the branch into `main` is the remaining step, after the GTU review below.

**NEXT WEEK, in this order:**
1. **Find out what FOLIO does with tab, newline, carriage return and the other control characters -- with test records.**
   Build records (add a `build_part6()`-style builder in `loadability_tests/build_parts.py`, same one-defect-per-record
   style and `lt-` ids as parts 1-5) with TAB (0x09), LF (0x0A), CR (0x0D), the other C0 controls 0x01-0x1F, and DEL (0x7F)
   inside ordinary text in several fields (245 `$a`, 100 `$a`, 020 `$a`, 500 `$a`, 650 `$a`) and one inside a control field
   (008). Include a control character in the MIDDLE of a title, not only blank-only values (part 4 already showed that a
   value made ONLY of characters <= U+0020 fails the blank check; embedded ones are untested). Load on both bugfest
   tenants (trillium, sunflower; the user uploads in the Data Import UI and says when each job is done, you read the logs --
   see "Reading the tenant" in this file) and record what loads, what fails, and how the text is stored. THEN decide what to
   build: probably extend `strip_control_chars` to tab/LF/CR -> space, but let the FOLIO result decide.
2. **Load the NUL/ESC test records and the encoding test records** (`6_encoding.mrc`, repaired by the current code) into
   FOLIO to confirm the NUL record now loads and the relabelled UTF-8 record shows `e-acute` correctly. Can ride along with
   step 1's upload.
3. **Hold-over review before merging `feature/per-record-encoding`:** pull ~50 of the 12,365 GTU records it relabels
   (`working/GTU_bibs.mrc`; run takes ~3.5 min) and read each as UTF-8 vs MARC-8; also explain the ~721 of 13,086 candidates
   that were NOT relabelled. Merge only if the sample is clean.
4. Remaining items in the TO DO list below: item 4 (invalid UTF-8 bytes -> NEEDS REVIEW), item 6 (symbol subfield codes
   like `$!`), and the Latin-1 `e9`-under-a-blank-leader conversion (the log is honest about it now, the character is still
   lost).
5. Authority records: decide handling (see below). Lower priority.

## Current state

### OPEN (2026-12-21, feasibility study only; nothing built) -- interleaved bib/holdings/authority files

Question: for a file with bibs, holdings and authority records interspersed, split them as encountered and apply each
type's own repair rules. **Feasible, and most of it already exists on `main`** (it is NOT what
`feature/per-record-encoding` does; that branch is per-record text encoding). Today `--split-bib-holdings` is
multi-pass: (1) `core.split_bib_holdings` byte-copies by leader/06 into bib / holdings / authority / unclassified
files; (2) holdings go through `repair_holdings_records`; (3) bibs go through a second `run()` call that inherits the
resolved args (profile and source system are NOT re-asked: `test_split_forwards_profile_to_bib_repair_without_reselecting`);
(4) authority records are set aside unrepaired (no authority rules exist).
**Prompts:** the remove-deleted and source-system questions are asked once up front, then the passes run unattended.
**USER REQUIREMENT: ALL prompts must be asked up front, before any pass starts** (including any a future authority
pass needs). Not yet verified end to end on an interleaved file; check that no bib-only prompt appears in pass 2.
**Speed:** measured on `sample_files/Bucknell00000448.mrc` (4.3 MB, 1000 bibs): split 0.014 s (~300 MB/s) vs 1.6 s full
bib repair, so the split is ~1% of the work; a true single pass would save almost no time. Costs of multi-pass: temp
disk about 1x the input and a second read. One small bib-only sample, so rough.
**Gaps:** no authority repair rules (rules must be defined by the user); three runs give separate logs/summaries, not
one combined report; bib and holdings switches/logs are separate.
**Options (token figures are my guesses):** A keep multi-pass, add combined log/summary and all-prompts-up-front
(~100-200k, recommended); B true single-pass dispatcher merging the bib loop in `run()` with
`repair_holdings_records` (~300-500k, regression risk in the 3,600-line `cli.py`, little speed gain); C authority repair
rules (~100-200k once the rules are defined). User has not chosen.

### DONE (2026-12-22) -- `suspect_hex_encoded_marc8` wording (pushed `7d93bc5`, `cc29662`, `9a98302`)

User reported the description was wrong ("in practice, always an 880": a real finding was a `=520 $a`). Changes: the
category description now says "most often an 880, but any field can be hit, e.g. a 520" and "naming its $6 link (880s
only)" (`report.py`, plus the generator line in `tools/generate_repair_categories_doc.py`; `docs/REPAIR_CATEGORIES.md`
regenerated). The entry no longer repeats "POSSIBLE DATA LOSS --" (the section header and the description already say it).
The unrecoverable-run message is now: `... could not be fully read back; decoded bytes (not readable as text): '...';
sits between 'BEFORE' and 'AFTER'; compare against an authoritative source (e.g. LoC)`. Context is up to 20 characters
per side (was 10), with the OUTER edge trimmed back to a whole word (`_word_bounded_context` in `marc8.py`; the edge next
to the damage is left alone; a side with no space keeps its raw slice). Tests: `TestHexContextWords` (3). 1488 pass.
Not done: other detect-only messages that show raw bytes plus context (e.g. the cut-off-character entries around
`marc8.py` lines 1788 and 1814, `context: ... >>> bad <<< ...`) may be equally unclear; not looked at.

### STATE (2026-12-21, end of session) -- branches
**UPDATE 2026-12-21 (later): `feature/per-record-encoding` was MERGED into `main` (ESC-anywhere fix included).** Anything
below that says the branch is "NOT merged" / "open" is out of date. The better per-field fix and the lexicon step are
future work; start a NEW branch from `main` for them (the old branch is finished).

On `main`, in sync with `origin/main` (last commit `faacd71` plus this handoff). `feature/per-record-encoding` is
STILL OPEN and unmerged: `main` was merged into it today (merge commit `1c7c021`, pushed, 1484 tests pass), so it
already contains the folder-per-run and `#N (001 X)` label changes. A one-time reminder fires 2026-12-22 07:00 local
to decide: finish it, merge it into `main`, or leave it. (Its text says the branch was left checked out; it was not.)
**Merge readiness of `feature/per-record-encoding`: NOT ready; one gate left.** Built and tested (1484 tests pass after the
latest `main` merge): `--fix-record-encoding` (relabel UTF-8 bytes under a MARC-8 leader, INFORMATIONAL
`relabelled_utf8_record`) and `--check-dangling-marc8-accent` (`dropped_dangling_marc8_accent`, POSSIBLE DATA LOSS).
LEFT TO DO before merging (from the branch's own handoff, user held it for later): (1) the manual review: pull ~50 of the
12,365 GTU records it relabels (`working/GTU_bibs.mrc`, run ~3.5 min), read each as UTF-8 vs MARC-8, merge only if the
sample is clean; (2) explain the ~721 of 13,086 GTU candidates that were NOT relabelled (guess: ESC, or a field that is
not valid UTF-8 by itself).
**GTU REVIEW RESULT (2026-12-21): the gate is NOT passed -- a defect was found.** Review file:
`working/gtu_review.txt` (regenerate with the throwaway script logic: read `working/GTU_bibs.mrc`, blank-leader records with
high bytes, run `marc8.reinterpret_utf8_record` on a copy). Numbers: 33,153 blank-leader records have non-ASCII bytes;
12,365 relabelled (matches the branch); 19,303 not relabelled because a non-ASCII subfield has an ESC (correct, real
MARC-8); 1,485 not relabelled because a field is not valid UTF-8 (look like MARC-8 combining accents, correct to leave).
Relabelled characters are sane (copyright sign, o-stroke, ae, inverted exclamation...). DEFECT: **4,923 of the 12,365
relabelled records also contain an ESC code in some OTHER (ASCII-only) subfield**, e.g. titles like `Abendlap\x1bp+\x1bsndische`
(records #108412, #381814). Those records are really MARC-8; relabelling them `a` (UTF-8) leaves the escape sequences as
garbage. Cause: `reinterpret_utf8_record` only checks for ESC in the NON-ASCII subfields. Fix: skip the record when ESC
appears ANYWHERE in it. **SIMPLE FIX DONE 2026-12-21 on `feature/per-record-encoding` (commit on the branch, pushed;
1485 tests pass): GTU now relabels 7,442 records, 0 with an ESC anywhere (was 12,365 / 4,923).** The 4,923 mixed
records (UTF-8 in some fields, MARC-8 ESC codes in others) are back to the old MARC-8 behaviour: ESC fields right, UTF-8
fields still garbled. **BETTER FIX (not done, ~120-200k tokens): decide per FIELD** -- decode UTF-8-valid subfields as
UTF-8 and run ESC subfields through the MARC-8 transcode -- so those 4,923 come out right too; read the transcode path
first (it works per record and the leader is one byte). Removes the ESC-anywhere guard in `reinterpret_utf8_record`
and rewrites `test_esc_in_another_subfield_blocks_relabelling`. The branch is now merge-ready apart from the
user's go-ahead (not merged as of this note).
**LATER STEP (user asked to record it; diminishing returns, not scheduled): recover the legacy `ESC p + ESC s` marker.**
GTU titles like `Abendla<ESC>p+<ESC>sndische` (MARC-8 superscript `+`) show as `Abendla⁺ndische` after the transcode; neither the
simple fix nor the per-field fix changes them. The intended text is almost certainly umlauts (`Abendländische`, `Köln`), but the
SAME marker appears to mean a macron in transliterated Arabic (`al-Ra<ESC>p+<ESC>s...zi` = al-Razi, `Di<ESC>p+...n` = Din), so
a fixed rule (vowel + marker = umlaut) would be wrong; it needs a lexicon or the record's language. Existing machinery to look at:
`fix_marc8_b2_umlaut(parsed, lexicon)` and `build_marc8_corpus_index` in `marc8.py` (not examined for this pattern). Example to
test against: GTU position #108412 (OCLC 4241462, LCCN 74421896, Braunfels, Wolfgang, "Abendländische Klosterbaukunst",
Köln: DuMont Schauberg, 1969). SIZE (measured 2026-12-21 on GTU, 404,957 bibs): the `ESC p + ESC s` marker is in **115,367 records (28%), 589,177
occurrences**. By record language (008/35-37): ger 44,470; eng 33,293; fre 17,882; spa 4,193; ita 4,058; lat 3,082; gre 2,452.
Cumulative coverage of affected records: top 1 language 39%, top 2 67%, top 3 (ger, eng, fre) 83%, top 5 90%, top 8 96%.
Preceding letter: e 183k, a 124k, u 100k, o 85k, i 26k (vowels dominate). Caveats: record language is not the subfield's
language (English records carry German names/titles, so an English word list would not help there); the macron/Arabic
case was seen in samples but NOT counted; the existing corpus-index idea may need no external lexicon at all (words
already spelled correctly elsewhere in the same file). NOT covered by any lexicon plan: Arabic, Hebrew (658 affected records),
Japanese (412), Chinese, Korean (each Arabic/Chinese/Korean < 221): about 1% of affected records. There the marker sits in
ROMANIZED text, whose diacritics depend on the romanization scheme (Hepburn, ALA-LC Arabic, Pinyin), not on a word list;
native-script text uses different ESC sequences and is a separate path (not checked). The lexicon plan only helps the
European-language ~90%. Branch `feature/per-record-encoding` was deleted (local and origin) after the merge; the
2026-12-22 reminder was cancelled. Also unfixable by any of this: `¡.` (U+00A1) in 300 `$a/$b` where "ℓ." (leaf) is intended (~839 records). Also: ~839 `¡` (U+00A1) appear where a leaf abbreviation
(script small l) is expected -- a source-data problem the relabel neither causes nor fixes; 1 relabelled record has a
U+FFFD. The earlier "721 of 13,086 not relabelled" figure does not reconcile with today's 1,485 of 13,850. Not part of the gate: real Latin-1 conversion (byte `e9` under a blank leader) is still not
done and holdings are not covered (no transcode there). The branch's handoff section has the full notes.

### DONE (2026-12-22) -- repaired .mrc goes back beside the original (supersedes the 2026-12-21 note below)

The repaired `.mrc` and its companions (`_error`, `_additional004s`, `_needs_review`, `sampled_problems.mrc`, and in split
mode `_bib_repaired` / `_holdings_repaired`) are written NEXT TO THE ORIGINAL INPUT, not in the run folder. The run folder
(`<input>_<UTC ts>/`) holds only logs, PDFs, text reports and the split intermediates (`_bib`, `_holdings`, `_authority`,
`_unclassified`). Code: `_default_output_path` and the `--repair-holdings` / split paths in `cli.py`. 8 tests updated
(`test_marc_repair_core.py`, `test_marc_repair_holdings.py`, `test_profiles.py`). 1510 tests pass, flake8 clean.

### DONE (2026-12-21) -- one folder per run holds every output -- SUPERSEDED for the .mrc, see above

Each run writes ALL outputs (repaired `.mrc`, `_error`/`_deleted`/split files, log, PDF, `_added_default_008.txt`,
`_non_standard_fields.txt`, `_deleted_list.txt`) into `<input minus extension>_<run UTC timestamp>/` next to the
input, e.g. `bib_20261221T190109Z/`. Supersedes the first version (`0db768f`, folder named only after the input, `.mrc`
left beside the input), which the user said was a mistake. Code: `run_dir_for` / `_default_log_path` in
`marc_repair_lib/report.py`; `run()` in `cli.py` sets `args.run_dir` / `args.run_ts` once (the bib half of
`--split-bib-holdings` inherits them, so there is ONE folder). Explicit `-o` / `--log` are used as given; everything
else still goes in the run folder. Extensionless inputs no longer clash (timestamp suffix). Tests: `test_report_dir.py`
plus 7 updated to look in the run folder. `loadability_tests` scripts don't read marc_repair logs (README step 4
updated). Not done: `--mrk` / `--sample-problems` bare-path defaults derive from the output (so land in the run
folder); an explicit relative `--log` is not moved.

### DONE (2026-12-21) -- clearer record label in reports (user chose option C)

Log rows now read `#15293 (001 17652)` (was `record 15293 (17652)`): `#N` = position in file, `(001 X)` = system record
number; no-id rows are just `#N`. Multi-id displays stay inside the parens (`#0 (001 HOLD1 / ocm123)`). A one-line
legend (`Record labels: ...`) follows `Script version:` in every log header. Code: `record_label` / `RECORD_LABEL_LEGEND`
in `common.py`, used by `LogEntry.render`, the non-standard-fields supplement (`patching.py`) and the group fallback in
`report.py`. Caveats: the `(001 ...)` text is fixed even where the id comes from another field (Sierra `.b` number,
Sirsi 002); the `_non_standard_fields.txt` supplement uses the new labels but has no legend line of its own; the
PDF renders log rows as-is (no change needed).

### DONE (2026-12-18, pushed through 3353c73) -- `loadability_tests/` suite built and run on sunflower + trillium

Done: category files `loadability_tests/records/1_..5_*.mrc` (+ `oversized.mrc`), `build.py`/`build_parts.py`,
`analyze.py` (log JSON -> `results.tsv`), `bundle.py`, `probe_upload.py`, runs in
`loadability_tests/runs/2026-12-18_{sunflower,trillium}_run1/` (results, failing bundles, repaired bundles), and the
regression write-up + repro records in `loadability_tests/regressions/2026-12-18_contributor_name_mapping_rules/`.
Findings: the Data Import API upload works but the job then stalls at NEW/INITIALIZATION, so loads are done in the UI,
ONE job at a time (running five at once truncated logs and stalled two jobs). Job logs: a parent job has a child job;
read the child's `/metadata-provider/jobLogEntries/{id}`; `sourceRecordOrder` is the 0-based file order. All 331
sunflower and 350 trillium failures load after `marc_repair` EXCEPT 47 on trillium (see below).
Also done: technical + plain-language reports (`loadability_tests/reports/`, regenerate with `report.py`; the PDF with
`md_to_pdf.py`), suite README (run checklist), regression write-up, `rules_diff.py`.

**Next / open (nothing is blocking):**
- Holdings (and items) are not in the suite yet; the holdings load-test TODO further down still applies. Leave room in
  `records/` (add `holdings_*.mrc` files plus the same results/report flow).
- `records/oversized.mrc` (aborts a whole batch) was not re-loaded in this run; last result is from 2026-12-16.
- Re-run the suite after the next FOLIO release on each environment, run `rules_diff.py` for each, and compare with
  `runs/2026-12-18_*_run1/results.tsv`.
- Optional: tell the bugfest administrators that bugfest-trillium stores pre-2023 mapping rules (nothing reported to
  FOLIO). Never call the restore-default-rules endpoint on the shared bugfest tenants without asking.
- Not committed (regenerable): `runs/*/raw/` job logs, `failing_bundle*.mrc`, repair-log PDFs/txt in the run folders.
- Tenant jobs from this work (about 30 import jobs and ~1,300 instances per run, plus stuck probe jobs 32417/32419 and
  13862 and cancelled 32422/32423) remain in the bugfest tenants.
### OPEN (2026-12-21, parked by the user; do after the current problem) -- `--split-bib-holdings` hides the holdings `_deleted` output

Found by reading the code (nothing was run, nothing changed): in the `--split-bib-holdings` branch of `run()`
(`marc_repair_lib/cli.py`, the `if counts["holdings"]:` block, about lines 2363-2410) the call to `repair_holdings_records`
does write `<base>_holdings_repaired_deleted.mrc` when `--remove-deleted-records` is on and a holdings record has LDR/05 `d`
(the function creates it lazily), but the branch never uses `result["deleted"]`. So there is NO "N deleted holdings record(s)
removed ... list in ..." message and NO `_deleted_list.txt` (`write_deleted_list`) -- the user sees no deleted file.
The standalone `--repair-holdings` branch (about lines 2481-2488) does both.
Fix: copy that `result["deleted"]` block into the split branch (using `holdings_repaired_path`), add a test for the split path
(holdings tests are in `tests/test_marc_repair_holdings.py`, near `test_remove_deleted_records_copies_to_deleted_file`),
and confirm the `_deleted_list.txt` lands next to the holdings `_deleted.mrc`.
Also unconfirmed: whether the user's run had `--remove-deleted-records` on (default is off; with it off nothing is written) and
whether the input actually had deleted holdings. Order of operations for reference: deleted records are removed BEFORE any repair
(bib loop about line 2776, holdings loop about line 856), after the structural parse and the unfixable check only.

### OPEN (2026-12-18, end of session) -- new loadability tests and marc_repair encoding gaps

Added tests (folded into `1_core_fields_and_structure.mrc`, now 66 records; encoding records in `6_encoding.mrc`; plus `malformed.mrc`): see `loadability_tests/runs/2026-12-18_new_tests_findings.md`
(what was loaded, job numbers, results, and a table of which encoding records vanish from the DI job log).
Status (end of day): run2 results are built (`runs/2026-12-18_{sunflower,trillium}_run2/results.tsv`) and the plain-language
report/PDF are regenerated from them (committed a8e7037). Sunflower consolidated file 1 = job 32488 (66/66, complete).
Trillium's consolidated file 1 was never loaded as one file: its run2 log was merged from the separate 44/10/5/7-record
loads (equivalent records). The 008-over-40 test (41 and 60 chars) loaded on both tenants: (2A.3/B1.5 in `report.py`
updated, c9965f7.) The technical report is still run1-only (needs run1 `log_bundle_*.json`).
Not traced (no budget): which damage types make DI reject the whole file or drop log entries (`malformed.mrc` rejected
outright on both tenants; the encoding file's logs are incomplete every time).

**BRANCH `feature/per-record-encoding` (2026-12-18, NOT merged, NOT pushed) builds items 2+3 (per-record encoding: relabel UTF-8 bytes under a MARC-8 leader; honest log for a dangling accent) and item 5. Its HANDOFF.md section next to item 5 has the full notes. Merge only after the held ~50-record GTU review.**
**TO DO LATER -- AUTHORITY RECORDS (2026-12-18).** Found by comparing against the old `marcfix` script: `marc_repair` ran
authority records (leader/06 `z`) through the BIB repairs (changed leader/07, added a placeholder `No title` 245). Guard now
added (switch `--check-authority-records`, on by default; `--no-check-authority-records` restores the old behaviour):
authority records are written UNCHANGED to `<output>_authority.mrc` (repair run) or `<input>_authority.mrc`
(`--split-bib-holdings`, was `_unclassified`), logged as `authority_record_not_repaired`, not counted as errors. Nothing
repairs them yet. To decide later: what an authority load needs (marcfix added a default authority 008 when missing:
`780615|| |||||aa||          |n aaa      `), which of the bib repairs are valid for them, a FOLIO authority-load test.
Holdings pipeline (`repair_holdings_records`) not guarded. Also from the marcfix comparison, NOT done: tab/newline/CR inside
text are left as is (marcfix turned them into spaces); a NUL inside a control field (001/008) is not removed.

**TO DO -- marc_repair fixes (none started; each new check needs a registry switch, group, gating, docs, tests).
Token estimates are rough guesses, most important first:**
1. DONE (2026-12-18, committed): NUL (0x00) and ESC (0x1b) inside subfield text are stripped and logged as INFORMATIONAL
   `stripped_control_chars`. Switch `--remove-control-chars` (aliases `--strip-control-chars`, `--no-strip-control-chars`),
   group `normalization`. Control fields (001/008...) untouched. ESC is stripped only when leader/09 is `a` (after the
   MARC-8 transcode); holdings strip NUL only, because that pipeline keeps ESC on purpose (`holdings_escape_sequence`).
   Verified on `loadability_tests/records/6_encoding.mrc` (NUL and ESC titles both become `AB`). NOT yet re-loaded into
   FOLIO. 1462 tests pass, flake8 clean. Reference: the old `marcfix` bash/awk script did a blunt file-wide `tr -d '\000'`
   and only flagged ESC at the start of `$a`.
2. (~50-80k) Leader/09 blank with REAL UTF-8 bytes is "transcoded from MARC-8" and corrupts the text (e-acute becomes
   "(c)" + flat sign). Detect valid UTF-8 and flip only the leader to `a`. Least understood: the MARC-8 path was not read.
3. (~40-70k) Leader/09 blank with a Latin-1 byte (e9) silently drops the character while the log says NO DATA LOSS.
   At minimum make the log honest; better, convert the byte properly.
4. (~20-40k) Invalid UTF-8 bytes become mojibake text (loadable, but a guess). Add a NEEDS REVIEW log entry.
5. DONE (2026-12-18): the emoji was NOT a `fixed_mojibake` false positive. Cause: `detect_encoding` reads the WHOLE file
   as Latin-1 if the first 4 MB has any invalid UTF-8 (here the badutf8/latin1 test records), which double-encodes every
   valid UTF-8 record in it; `fixed_mojibake` undoes that, but its table only knew cp1252 characters, not the C1 controls
   U+0080-U+009F a Latin-1 decode gives (emoji bytes 9F 98 80). Fixed by mapping those too (`_MOJIBAKE_CHAR_TO_BYTE`,
   `_mojibake_class`). Items 2 and 3 share the same root (per-FILE encoding decision); a per-RECORD decision would be the
   real fix but touches byte offsets in the parser.
   **SCOPE for the per-record encoding fix (items 2+3; scoped 2026-12-18, nothing built; token figures are guesses):**
   Part A (~115-185k): (1) `core.py` streaming `fill()` and `_read_text_with_encoding` split raw bytes on 0x1D (never inside
   a multibyte char) with a carry buffer for a record cut by a chunk boundary, then decode each record on its own: leader/09
   `a` + valid UTF-8 -> UTF-8; blank leader + non-ASCII + valid UTF-8 -> UTF-8 and flip the leader to `a`; else Latin-1
   as now. (2) Each record must remember its encoding: 14 sites in `cli.py` write raw `rec_text` back using the file-level
   `encoding_used` (review/error/deleted/sample files), so use a small `str` subclass. (3) `core.py` already measures field
   lengths by leader/09 (lines ~513, 1458, 1569), so mixed files reuse the normal UTF-8 path. (4) New switch + log
   category + registry/group/docs/tests for the blank-leader-UTF-8 heuristic. (5) Fix existing tests that assume a
   file-level encoding; check speed on a 91 MB / 48k-record file (smart-char step was 40% of runtime once).
   Part B: honest log only (~20-30k): flag a dropped trailing combining mark as DATA LOSS instead of NO DATA LOSS.
   Real Latin-1 detection/conversion (~40-70k more) only if a real file needs it; leans on `marc8_corpus_lookup`.
   **Measured on `working/GTU_bibs.mrc` (404,956 bibs, all blank leader/09):** 371,803 ASCII-only; 20,067 non-ASCII and
   NOT valid UTF-8 (genuine MARC-8, unchanged by Part A); **13,086 (3.2%) non-ASCII and VALID UTF-8** -- the records Part A
   would reclassify. Six sampled read as real text as UTF-8 (`©` `æ` `ø` `¡`) and as nonsense as ANSEL (C3 B8 = "©" +
   dotless i), and today they come out with different characters after the MARC-8 transcode while the log says NO DATA
   LOSS. Review ~50 of the 13,086 before trusting the heuristic. Also: GTU has no leader/09 `a` records, so the emoji-class
   fix does not touch it.
   **BUILT on branch `feature/per-record-encoding` (2026-12-18, not merged, not pushed).** Design changed from the scope above:
   NO reader rewrite. Parsing stays on Latin-1 text (1 char = 1 byte, offsets right, raw side-files byte-exact); a
   per-record step runs right after parsing. `marc8.reinterpret_utf8_record(parsed, encoding_used)`: only when the file was
   read as Latin-1 and every non-ASCII field of the record is valid UTF-8 (and, for a blank leader, no ESC): decode the
   fields; blank leader -> set leader/09 to `a`, logged INFORMATIONAL `relabelled_utf8_record`; leader already `a` -> fixed
   silently. Switch `--fix-record-encoding` (bib only, group marc8-encoding). Honest log: `marc8.find_dangling_marc8_accents`
   -> FIXED/REQUIRES ATTENTION `dropped_dangling_marc8_accent`, POSSIBLE DATA LOSS, for a subfield ending in an ANSEL accent
   byte (E0-FE) with nothing after it (converter drops it; if really Latin-1 a letter is lost). Switch
   `--check-dangling-marc8-accent`. Holdings NOT done (no transcode there). 1477 tests pass, flake8 clean.
   **GTU result:** 12,365 records relabelled (of 13,086 candidates; the other ~721 not yet explained -- probably ESC or a field
   that is not valid UTF-8 by itself), 5 dangling accents in 4 records, runtime 201 s (no slowdown). The ~50-record manual
   review of the relabelled GTU records has NOT been done (user: HOLD it for later; do it before merging the branch: pull
   ~50 of the 12,365 and read each as UTF-8 vs MARC-8). Real Latin-1 conversion (a byte like e9 under a blank leader)
   still NOT done; the log is now honest about it.
6. (~40-60k) Symbol subfield codes (e.g. `$!`): marc4j throws "Invalid code: !" and damages the DI job log. Not yet
   tested against marc_repair; first find out what it does now. Repro record: `lt-struct-650-code-sym` in `malformed.mrc`.
Items 1+2 about 100-140k; all six about 220-360k.
Repro: `loadability_tests/records/6_encoding.mrc`; run `marc_repair.py ... --no-profile --source-system sierra` and compare
the fixed records byte for byte. `malformed.mrc` is handled well (7 of 30 diverted to the error file, rest repaired).
Also TO DO (cheap): commit the untracked run folders' repair logs if wanted; `sample_files/` is untracked.

### KEY FINDING (2026-12-18) -- FOLIO load results depend on the tenant's stored MARC-to-instance mapping rules

The sunflower-vs-trillium "regression" (100/110/111 with no `$a`) is NOT a release change. Mapping rules are tenant data
(`GET /mapping-rules/marc-bib`): trillium's stored 100/110/111 name rule has no `requiredSubfield: ["a"]` and uses
`trim_period, trim` (the module defaults from before June 2023); sunflower's equal the current defaults (FOLIO fixed
the default in Dec 2023, MODSOURMAN-1085, which changed only the default file). `loadability_tests/rules_diff.py`
records each tenant's differences from the module defaults in `metadata.json` (defaults are fetched from GitHub for
the installed SRM version; nothing is archived). Documented in the regression README, both reports, the main README
("What loads in FOLIO depends on"), the PDF log intro and docs/REPAIR_CATEGORIES.md. Unknown: why the trillium tenant
has old rules. Do NOT call the restore-default-rules endpoint on the shared bugfest tenants without asking.
### DONE (committed fe840e2, 2026-12-18; VERIFIED on trillium, job 13891: 0 of 350 failed) -- `--remove-1xx-without-name` (default on)

Decided with the user: remove the whole 100/110/111 when it has no usable name (new category `removed_1xx_without_name`,
FIXED/REQUIRES ATTENTION, POSSIBLE DATA LOSS, labelled UNLOADABLE; `remove_1xx_without_name` in patching.py, switch in
`heading-cleanup`; runs BEFORE `strip_unusable_1xx_a`, which now only acts with the switch off). 1453 pass, flake8 clean.
Confirmed: `loadability_tests/runs/2026-12-18_trillium_run1/failing_bundle_repaired_v2.mrc` loaded with 0 errors (the
old repaired bundle had 47). Original question and options, for the record:

#### How should marc_repair handle a 100/110/111 with no usable name? (raised 2026-12-18)

Sunflower drops an empty/absent-`$a` 100/110/111 quietly (record loads, `contributors: []`); trillium rejects the whole
record (`must not be null [contributors[0].name]`). After repair 47 records still fail on trillium (13 x 100, 13 x 110,
21 x 111): absent/empty `$a` plus only `$e/$0/$4/$j/$q`, and the junk-`$a` cases once `strip_unusable_1xx_a` removes the
junk. Options: (a) remove the whole field when no name text and no name-bearing subfield is left (like the 7xx rule;
new registry switch, group, docs, tests, data-loss log entry) -- sunflower was already discarding it; (b) leave
flagged only and document that trillium rejects these. Details: the regression README in the folder above.
Also unchanged in the other direction: a lone `,` in a name `$a` now loads on trillium (6 records).
### DONE 2026-12-18 (original plan, kept for reference; see IN PROGRESS above for what was built) -- `loadability_tests/` suite

Goal: replace the five trial-and-error parts (`sample_files/folio_loadability_test*.mrc`, left behind untouched) with a
repeatable, categorised, version-stamped FOLIO Data Import test suite, re-run after major FOLIO upgrades, on
**bugfest-sunflower AND bugfest-trillium** (highlight differences, especially improvements/regressions). Bibs only for now
(leave room for holdings; the holdings load-test TODO is further down). Start by reading the "DONE (2026-12-18)" section
below and `sample_files/folio_loadability_all_FAILED_report.md` (all findings so far; local, untracked).

**Folder (repo root, NOT git-ignored; add a negation in `.gitignore` if `*.mrc` ignores it):**
`loadability_tests/` = `README.md` (run checklist; the user loves READMEs), builder (move/rework
`loadability_tests/build_parts.py` here so the folder is self-contained), driver, report generator, `records/` (categorised
`.mrc` + manifests, deterministic, committed), `runs/YYYY-MM-DD_<release>_<env>/` (per-run results), `reports/`.

**Test files grouped by what is tested** (move individual records out of the five parts into these, then re-test them):
required fields (245, 008, tags); identifier fields (010/019/020/022/024/028/035/074); 1xx contributors; 7xx contributors;
title and 2xx; the no-`$a` sweep of other tags; structure (indicators, leader, 001/907, duplicates); linked/other fields
(880, 856); blank-character and punctuation edge cases; the oversized record (separate file, aborts the whole batch).

**Workflow per run, fixed order, ONE job at a time** (a single 968-record load stalled twice with a
`"mappingParameters" is null` NPE in mod-source-record-manager; load per category file):
1. load every category file raw; 2. collect the failing records into a `failing_bundle.mrc`; 3. load that bundle raw
(confirms the failures hold in isolation); 4. run it through `marc_repair.py` (`--no-profile --source-system sierra`, as the
earlier repaired loads) and load the output; 5. pull logs, write results, compare with the previous run for the same env,
and compare sunflower vs trillium.

**Loading:** TRY the API again (`/data-import/uploadDefinitions` flow in the old OPEN item below; earlier every job stuck at
NEW/INITIALIZATION). If it works, write a permanent driver script (in `loadability_tests/`) so the suite can be run after
upgrades. If it does not, the USER uploads in the Data Import UI and tells you when each job is done; you read the logs.
Reading works (see "Reading the tenant" below): `FolioClient("https://kong-bugfest-<release>.int.aws.folio.org",
"fs09000000", "folio", "folio")`, `/metadata-provider/jobExecutions` (sortBy `started_date,desc`),
`/metadata-provider/jobSummary/{id}`, `/metadata-provider/jobLogEntries/{id}` (limit/offset pages; `sourceRecordOrder`
is 0-based; error text in `error` or `relatedInstanceInfo.error`). Job IDs seen: 32409 (968 raw), 32412 (part 4), 32415 (part 5).

**Records get a tag** so anyone in bugfest can recognise them (nobody can tell whether others ran similar tests): proposed a
500 note (e.g. "FOLIO loadability test record - marc_repair - <repo URL> - safe to delete"), a title prefix and the `lt-` 001
prefix. Verify the 500 itself loads (control record) before adding it everywhere. Also quick web/GitHub search at the start
for prior art (folio-org repos have MARC fixtures but probably no systematic loadability suite).

**Reports (two, rolled together from all five parts and re-cut by category; stamped with date + FOLIO release + test-env
details, and the versions of the modules controlling Data Import):**
- Technical report (`.md`, clickable ToC): analysis first (what breaks DI and why, rules, sunflower vs trillium, changes since
  last run); appendices = record-by-record detail for ALL categories (failing records in full: field and cause; passing records
  one compact row each), test environment and module versions.
- Plain-language report for Data Import practitioners (`.md` + PDF, ToC; tool-neutral, do NOT feature marc_repair): per field,
  what the requirements are; and a checklist of what to look for when records did not load (error text -> cause).
  Reuse the existing PDF code (`marc_repair_lib/pdf_log.py`) if it fits.

**Versions:** user can paste Settings > Software versions, but try to get the release and per-module versions from the API
(Eureka tenant; try the applications/entitlements endpoints and the module list; modules of interest:
mod-source-record-manager, mod-source-record-storage, mod-inventory, mod-inventory-storage, mod-data-import,
mod-di-converter-storage, mod-source-record-manager's mapping rules, ui-data-import).

**Retention (git bloat):** commit per run only the small stuff: `summary.json`/results table (record id, category, outcome,
short error class, ~100-200 KB), run metadata (versions, job ids), and the reports. Keep the raw job-log JSON out of git
(`runs/*/raw/` ignored, or gzip it); the `.mrc` records are small and deterministic (907 `$a` is a CRC of the record id).

**Pitfalls:** do ALL work in WSL (`wsl.exe -d Ubuntu-24.04 bash ...`; write scripts to files, no inline quoting; the Bash
tool is Git Bash on Windows and has no python). Python files go through `.venv/bin/python`. Never `cd` into the UNC path
with the Bash tool for project commands. Each run creates ~1,000+ instances in the test tenant (note it in the README).

### DONE (2026-12-18) -- FOLIO "blank" / "unusable name" rules narrowed to match live loads

Prompted by a raw 968-record load of `sample_files/folio_loadability_all.mrc` (bugfest-sunflower job 32409:
746 created, 222 discarded) and a 159-record edge-case load of the new `folio_loadability_test_part4.mrc`
(job 32412: 108 created, 51 discarded). Full write-up, with every failing record and the cause:
`sample_files/folio_loadability_all_FAILED_report.md` (+ `folio_loadability_all_FAILED.mrc`); throwaway scripts in
`working/di_report/` (pull the job log with `FolioClient` against `https://kong-bugfest-sunflower.int.aws.folio.org`,
tenant `fs09000000`, `folio`/`folio`; `/metadata-provider/jobLogEntries/{id}`).
- **What fails (all 222 explained, 0 mismatches):** a 7xx with no usable name text (189), a 100/110/111 with a junk
  `$a` and no name subfield (22), a whitespace-only `$a` in 010/019/020/022/024/028/074 (8), no 245, no 008,
  non-numeric tag (1 each; the last fails in SRS, not in mapping). Errors name an array slot
  (`contributors[0].name`, `identifiers[2].value`), not the tag.
- **Part 4 findings:** "blank" = Java trim (<= U+0020: space, tab, newline, controls), NOT Unicode whitespace; no-break,
  ideographic and zero-width space LOAD. Contributor names lose ONE trailing `.` `,` or `\` before the empty check (part 5),
  so a sole `.`/`,`/`\` fails but `..`, `.,`, `-`, `()`, `; : / = +`, digits load. Control chars <= U+0020
  fail, DEL loads. 035 and 245 never fail. An empty
  (zero-length) `$a` loads in every identifier tag. Oddity: 024 `$a`(space) + real `$z` loads (others fail), cause unknown.
- **Code:** `_WHITESPACE_ONLY_RE` is now `[\x00-\x20]+\Z`; new `_folio_name_unusable()` / `_has_folio_name_a()` used by
  `_has_name_text`, `strip_unusable_1xx_a` and `strip_missing_required_a(keep_with_name_text=True)`. The shared
  `_is_punctuation_only` is unchanged (holdings, 852, title-only 7xx recode still use it). Tests:
  `tests/test_folio_blank_rules.py`. Category docs/descriptions (`report.py`, `tools/generate_repair_categories_doc.py`,
  regenerated `docs/REPAIR_CATEGORIES.md`) reworded. `loadability_tests/build_parts.py` gained `build_part4()`.
- **Part 5 (job 32415, 143 records, 58 failed):** settled control chars and the punctuation set; the 024 oddity is
  decided by first indicator and companion subfield (024 ws `$a`+`$z` fails only for ind1 1/2; 020/024/028 with
  `$q/$c/$d/$b` load; see the report addendum). Repair is always safe; the UNLOADABLE label is per category, so
  those loadable cases are over-labelled (left as is). `_FOLIO_NAME_*` now strips one trailing char.
- **Open:** nothing outstanding from these loads. Builder's 907 `$a` is now a CRC of the record id (deterministic).


### DONE (committed on `main`) -- "UNLOADABLE WITHOUT REMEDIATION" header line (2026-12-16)

Per category (never per detail line), an extra isolated header line after the DATA LOSS call, when the
defect keeps the record from loading in FOLIO Data Import as delivered. Set: `_CHECK_UNLOADABLE` in
`report.py`. PDF: own colour, own intro sentence. Basis: the user's live FOLIO import of
`sample_files/folio_loadability_test.mrc` (one defect per record, built by
`loadability_tests/build_parts.py`, manifest beside it; oversized record is a separate file because it
aborts the whole batch).

**Failed to load:** no 245 field, no 008, non-numeric tag, whitespace `$a` in 010/019/020/022/024/028/074,
700/710/711/720 with no `$a`. **Loaded fine:** 245 without `$a` (`$b` only, whitespace, ".", `$c` only), short 008,
010 `$z`-only / `$a`-only / `$a`+`$z`, 035 whitespace `$a`, no `$a` in every other standard 1xx/6xx/7xx/8xx tag (incl. 730/740/75x), duplicate 100/245/008,
`$z`-only 020/022/024/035/074 and `$b`-only 028, 880 no `$6`, 856 no `$u`, empty `$a` (650/020/245),
bad indicator, bad bib level/status, no 001, two 001s, bad 041/008 language (125-record load).
Not yet loaded: the 135-record version (adds empty/whitespace/"." `$a` with `$d/$e/$t/$x` in 600/650/700/710).
`720` added to `required_a_tags.txt` (fails with no `$a`; the tool now removes it) and to `_FAILING_7XX`.
`removed_identifier_whitespace_a` repair leaves `$z`-only fields, which load. `lt-020-ws-a-and-z` raw fails,
so the repair is needed; the `_REPAIRED` file should be loaded to confirm.
907 `$a` (Sierra) can't be tested by plain Data Import; `record_identifier_required` stays labelled on the
user's word.

Categories split by outcome (same switch as the original): `added_default_245` (no 245 field, labelled) /
`added_245_a_to_existing_245` (quality fix, NOT labelled; whitespace-only `$a` counts as missing);
`removed_7xx_missing_a` (labelled) / `field_removed_because_missing_a` (1xx/6xx/holdings);
`removed_identifier_whitespace_a` (labelled; 019/020/022/024/028/074) / `removed_035_whitespace_a`
(035 loads, NOT labelled).
`--no-add-default-245` / `--guarantee-importable` now divert only a record with no 245 FIELD.
Labels removed from: `fixed_008_length`, duplicate non-repeatable categories.

**Missing `$a` handling (2026-12-16, after the 156-record load):** 1xx/6xx (and any other tag in
`required_a_tags.txt`) with no usable `$a` are only FLAGGED (`missing_required_a_flagged`, FLAGGED, NOT
CHANGED, kept; they load). 700/710/711/720 are removed (`removed_7xx_missing_a`, labelled) only when no
name-bearing subfield is left (`NAME_SUBFIELDS` in `patching.py`, measured per valid subfield on the 192-record
load: 700 `bcdfgjklnpqtu`, 710 `bcdfgklnptu`, 711 `cdfgklnptu`, 720 none; fail alone: 700/710 `e m o r s x 0 4`,
711 `e j q s x 0 4`); otherwise kept and flagged. `field_removed_because_missing_a`
is now holdings-only (label unverified there). Fully tested.
**Part 2 load (`folio_loadability_test_part2.mrc`, 384 records, 2026-12-16): no rule changes.** Loaded fine:
100/110/111/130 with an empty `$a` plus any one valid subfield (incl. `$e`/`$0`/`$4`), 240/242/245/246/210/222/247
likewise, and every standard 010-599 tag (except the already-swept ones) with no `$a`. Failed: every pairwise
combination and the all-together field of the subfields that fail alone in 700/710/711, plus `$h $i $1 $2 $3 $5
$6 $7 $8` each alone and all together. So the 7xx rule (keep only with a `NAME_SUBFIELDS` subfield) stands, and
1xx/2xx need no removal or label. `folio_loadability_test_REPAIRED.mrc` (191 records, current code) loaded with NO
errors (2026-12-16): the repairs make every failing record loadable. Still to load: part 3
(`folio_loadability_test_part3.mrc`) results: `$a` ABSENT or EMPTY loads for every 1xx/2xx/7xx-name pattern
EXCEPT 7xx (needs name text); a 100/110/111 with a whitespace- or punctuation-only `$a` and no name subfield
FAILS (100/110 + only e/0/4; 111 + only e/j/q/0/4); 130/24x/245/246/21x/22x/247 never fail. Fix:
`strip_unusable_1xx_a` removes just the junk `$a` (`removed_unusable_1xx_a`, INFORMATIONAL, labelled); whitespace was
already stripped by the general sweep, so the real gap was punctuation-only. 7xx with `$a` absent = empty (rule stands). Punctuation-only 245 `$a` is still left alone.
010 with only `$z` loads, so no check is needed.

### DONE (committed on `main`, not pushed: `36b6b9e`) -- extra 852 `$c` moved to `$z`, `--move-extra-852-c-to-z` (2026-12-16)

Found via a Bucknell holdings record (001 3297290) with two 852 `$c`: `$cJournal Collection$cShelved as: Dun's Review`.
FOLIO's transform used only the first `$c` (location "Journal Collection"); the second was dropped silently.
`$c` is Repeatable in MARC, so `remove-duplicate-852-nr-subfields` correctly ignored it.
- New `move_extra_852_c_to_z` (patching.py): each non-empty `$c` after the first is moved to the end of the
  852 as `$z` (public note), in order; empty `$c` left to `remove-empty-852-subfields`.
- Category `moved_extra_852_c_to_z`, **NEEDS REVIEW** (nothing lost, but the tool guesses the extra `$c` is a
  note; listed in full). Switch `--move-extra-852-c-to-z` / `--no-...`, default on, group `holdings-852`.
  Registry, report.py (description, loss label, 852 ordering, always-full), docs generator row,
  kitchen-sink record and two tests (on/off) added. 1088 pass, 7 skipped, flake8 clean.
- **OPEN:** confirm the FOLIO holdings mapping carries 852 `$z` to a holdings note; otherwise the text is
  still dropped downstream. Not yet run on the real `working/bucknell_marc.mrc`.

### OPEN -- Sirsi 002 copy: is it needed at all, and does the log entry mislead? (2026-12-11, needs real-data testing)

Found while reading a recent log: `added_002_from_001` reported `48,221 record(s)` and `0 record(s) actually changed`.
Meaning: 48,221 = every record with a non-empty 001 (each got a 002, replacing any old one); 0 = none had a
letter stripped or a *different* old 002 replaced, i.e. every 002 equals its 001. The entry's text ("there were
Sierra-like 001s which necessitated switching to the 002 ... use `ilsFlavour: custom` / `customBibIdField: 002`")
is therefore wrong for that file, and it read as if 48K records changed.
- **Unexplained:** that file's `transform_bibs` task has `"ilsFlavour": "tag001"` (NOT `custom`), and the load
  worked anyway. So either the 002 was not needed, or `tag001` copes in that case. Needs more testing before we
  decide anything: does `tag001` really drop the last digit of a b/c/i/o/v + 8-digit 001, and does a file that
  actually contains such 001s load correctly with `tag001` and no 002?
- **Tried and reverted (uncommitted, same day):** suppress the section when `Sirsi002Tally.changed` is empty
  (`if sirsi_002 is not None and sirsi_002.changed:` in cli.py, plus a test). The user wants to test first.
- **Options once tested:** (a) keep as is; (b) only add the 002 / log the section when at least one 001 matches
  `^[bciov]\d{8}$`; (c) reword the entry so it says how many records got a letter stripped and only then gives
  the `custom`/`002` instruction; (d) drop the feature. Related OPEN above in the 2026-11-24 entry: the six
  records the user expected vs. every `o`+8-digit 001 being changed.

### DONE -- "CHECKS PERFORMED WITH NO FINDINGS" block now opt-in (2026-12-09, committed to `main`)

The closing block was on by default (`--log-clean-checks`, `default=True`); the user found it too
verbose. Now `default=False` in `cli.py` and `list_clean_checks=False` in `report.py`
(`write_log` and the CLI helper). Pass `--log-clean-checks` (or profile key `log_clean_checks: true`)
to get it back; `--no-log-clean-checks` just restates the default. The "findings only; ..." run
message, help text and README were updated. Tests: footer tests pass `list_clean_checks=True`;
one new default-off test; `test_cli_nothing_unmapped_gets_no_findings_line` passes
`--log-clean-checks`; a holdings 008 test lost a log assertion that only passed via the footer
(the 008 length assertion remains). 1079 pass, 7 skipped, flake8 clean. A profile that sets
`log_clean_checks: true` will still show the block.

### DONE -- update prompt (2026-12-09, committed to `main`)

`marc_repair_lib/self_update.py`: when the startup check finds a newer commit and stdin+stderr are both terminals, it asks `Update now? [y/N]`; yes behaves as `--self-update` (run installer, restart same argv), anything else/EOF continues. Non-interactive runs only print the notice. The check runs in `cli.main` right after argument parsing and BEFORE profile selection, so the notice/prompt appears first. 5 s timeout; unreachable GitHub prints "update check skipped". Tests in `tests/test_self_update.py` (13). Not tried at a real terminal against GitHub. A test that fakes a terminal must mock `su._interactive` or pass `--no-update-check`.

### DONE -- remove deleted records (2026-12-09, committed to )

Switch `--remove-deleted-records` (default off; asked y/N interactively when not given on the command line or in a profile -- `resolve_remove_deleted_records` in `cli.py`, parser default None). Bib and holdings: LDR/05 = `d` records are copied unchanged to `<out>_deleted.mrc`, left out of the repaired file, logged as `deleted_record` (count line notes "all REMOVED"), counted in the run header (`Deleted-records filename`) and the summary. `<out>_deleted_list.txt` (tab-separated record, 001, 245) is written at the end of the run, not printed. Not in any switch group. Tests that fake a terminal must pass `--no-remove-deleted-records` or the prompt loops forever. Suite: 1075 passed.

### DONE -- standard MARC fields list refreshed to LC Update No. 43 (November 2026) (2026-12-09, committed to `main`)

- LC added 358 NOTATED MOVEMENT CHARACTERISTICS; it is now in `[standard]`.
- `standard_marc_fields.txt` header now records `LC field list last updated: Update No. N (Month Year)` (read from the ECBD page by
  `tools/build_standard_marc_fields.py`) plus the rebuild date.
- The generator now UPDATES an existing file in place: rebuilds `[standard]`, adds new LC obsolete tags, refreshes the date note, and
  leaves `[wms]`, `[sirsi]`, `[hints]`, existing `[obsolete]` entries and comments untouched. (Before, regenerating wiped them.)

### DONE -- kitchen-sink fixtures brought up to date (2026-12-09, committed to `main`)

The kitchen-sink fixtures had not been updated since 2026-11-23. Added to
`tests/fixtures/build_kitchen_sink.py`: bib records for `deleted_record`,
`split_041_language_codes`, `removed_whitespace_only_subfield` +
`punctuation_only_subfield`, `removed_identifier_whitespace_a`,
`recovered_untranscodable_subfield`, `added_002_from_001` and
`removed_existing_002` (the last two fire only with `--source-system sirsi`),
plus a holdings `deleted_record` record (`ks-hol-deleted`). Bib sink is now 65
records; holdings still 50 (the builder pads to a 50-record minimum, so the new
record displaced one padding record). `item_carrier_records`, `recovered_miscoded_subfield`
and `unmapped_marc_fields` already fired. Regenerated the `.mrc` fixtures
(builder), the `kitchen_sink_*.log` files and the `_repaired.mrc` files (default
run, `--no-profile`; the holdings run needs `--repair-holdings`). The logs and
repaired files had last been regenerated 2026-10-29. Suite: 1067 passed.
Not done: no holdings fixture for categories that fire only with a non-default
flag. Reminder: a new check's fixture record belongs in the builder in the same
change as the check.

### DONE -- `deleted_record` check, LDR/05 = `d` (2026-12-09, committed to `main`)

New detect-only INFORMATIONAL category `deleted_record`: counts records whose
leader byte 05 is `d` (deleted) and asks, in the log description, whether they
should be removed before processing. Never changes or removes anything; header +
count only. Switch `--check-deleted-records` / `--no-check-deleted-records`
(default on, group `detect-only`, scope both bib and holdings). Code:
`find_deleted_record` in `qa.py`, wired in `cli.py` (bib loop, holdings loop and
both active-category sets), registered in `switches.py` and `report.py`. Docs
regenerated (`tools/generate_repair_categories_doc.py`) plus a README row.
Tests: `TestCheckDeletedRecords` (bib) and one holdings test. Suite: 1067 passed.
Real-data check: `sample_files/ub_bib_records.mrc` (70,636 records) reports 1
deleted record; `sample_files/ub_holdings_records.mrc` (79,853 records,
`--repair-holdings`) reports 4. Possible follow-up: an option
to drop `d` records (not built; the check only reports).

### OPEN (possible, not approved) -- translate the reports (Spanish first) (2026-12-08, inquiry only; nothing built)

Idea: print the log/PDF reports in other languages, Spanish first. The user may
have access to Lionizer (translation tool) for the Spanish text; check which
file formats it takes (`.po` and XLIFF are the usual ones).

What the code looks like today (skimmed, not studied):
- No i18n at all. `report.py` (1,362 lines) holds ~800 lines of category /
  description prose (around lines 207-820) plus ~47 f-string messages;
  `core.py` has ~28 and `pdf_log.py` ~18.
- **The PDF is built by parsing the finished English text log back in**
  (`pdf_log.py`; relies on the `=== KIND: category ===` header, wrapped
  `=== description` lines and the `=== N record(s) ===` count line). A
  translated log would break that parser. Decide: (1) keep the structural
  markers in English and translate only the prose (cheap, but the text log is
  half-translated), or (2) render the PDF from structured entries instead of
  re-parsing text (cleaner, a real change to `pdf_log.py` and
  `tests/test_pdf_log.py`).
- DejaVu is already used, so Spanish accents and ¿¡ render fine.

Suggested design:
- stdlib `gettext` + `.po` files (fits the pure-Python rule), `_()` around
  user-facing strings.
- **Worthwhile refactor first:** move the category descriptions/labels into a
  catalog keyed by stable message IDs instead of inline English. Then a new
  check or a new language is one catalog entry, not a code hunt.
- `--lang es` switch in the registry (per the new-check-needs-a-switch rule:
  same syntax, group, gating, docs, tests).
- A test that fails when any message ID lacks a translation.
- Never translate record data, MARC tags or subfield codes; only report chrome
  and descriptions.

Estimates (rough; token counts reckoned from line counts, not measured; trust
to about 2x either way). "Fresh" = tokens read + written; "processed" = every
turn re-reading the growing context, mostly from cache.
- **Prototype** (one or two categories, one language, a thin path through the
  PDF; answers whether the parser can cope with a translated log): ~60k-100k
  fresh, ~0.6M-1.2M processed, 15-25 turns, roughly 1-2 hours of session time.
  Do it on a branch.
- **Full job:** ~250k-400k fresh, ~3M-6M processed, 60-120 turns, roughly
  4-8 working days of elapsed calendar effort with review (plumbing 1-2 days,
  string extraction and catalog refactor 2-4 days, Spanish translation and
  review the rest). Breakdown (fresh): reading ~70k, catalog ~15-25k, call
  sites ~20-30k, gettext plumbing + switch + docs ~15k, PDF parser rework and
  tests ~30-50k, new tests ~15k, test/flake8 loops ~60-100k, Spanish
  translation ~35k (drop this row if Lionizer does it).
- Cheaper variant (keep English markers, skip the PDF rework): ~200k fresh.
- Each additional language after the catalog refactor: ~10-20k tokens of
  plumbing checks plus the translation itself.

### DONE -- `recovered_miscoded_subfield` (NEEDS REVIEW), `--recode-miscoded-subfields` (2026-12-04, pushed on `main`: `561343e`)

Guessed recovery instead of removal, one switch for all rules, run BEFORE the removals
(`recover_invalid_subfield_codes` before `strip_invalid_subfield_codes`; `recover_missing_a` before
`strip_missing_required_a`; both in `patching.py`). First rule that fits wins: doubled `$$c`; a
999/949 `$V...` right after its `$a` is joined onto that `$a` (999 is already 949 by then, via
`--move-999-to-949`); an uppercase code whose data does not start with a lowercase letter or with
initials (`.P.`) is lowercased; otherwise the code was lost and is guessed from tag and position
(`_guess_lost_code`). Headings: 130/240 `$t` -> `$a`; 650/651/655 with one text subfield -> `$a`.
Log context after each line is <= 25 characters. On the Nashville State file it recovered 70 of the
76 `removed_invalid_subfield` hits (and the 130 `$t`, one 650). In `conservative.json` it is off.

Still removed on that file (no rule fits): seven 650/651 `$.`, one 655 `$\`, one 500 with two lost
codes (u72325), one 245 `[Clarksville] :` (u545273; not a medium, so not guessed as `$h`).

### DONE -- 041 typed subfield delimiters split (2026-12-04, pushed on `main`: `502d025`)

NSCC record 15543 (`u173356`) had a 041 `$a` holding `eng $a chi $a fin $a fre $a spa $a tha $h eng`
(delimiters typed as text), which the language check reported as a dozen junk 3-character codes. The 008 was
fine. `split_041_language_codes` (patching.py) now also splits on typed `$x` markers into real subfields, only
when every marker is a language subfield and every piece is an approved code; otherwise the field is left for
the invalid-code check. Same switch/category (INFORMATIONAL). It is the only such record in the NSCC file.
Tests: `TestSplit041TypedDelimiters`. Suite 1060 passed, 5 skipped; flake8 clean. NOT yet run on the NSCC file.

### Start here (end of session 2026-12-04)

Everything below marked DONE on 2026-12-04 is pushed on `main` (`561343e`, `8ee6fc9`, `05f8caf`, `d6ea112`).
Suite: 1059 passed, 5 skipped; flake8 clean. The recover-instead-of-delete list is CLOSED (decisions in the
`recovered_untranscodable_subfield` section). Work left, none started: (1) the holdings-only category
review (OPEN section below), (2) the `--check-dangling-880-links` default, (3) the FOLIO required-subfield
rule table, (4) the user's real-data runs on EC2 (incl. the Sirsi 002 question: 918/1,115 records change,
the user expected 6). Local test files: `working/NSCC_bibs_20261202.mrc` (Nashville State, **sirsi**, 26 s;
sierra writes 0 records), `working/GTU_bibs.mrc` (sierra, ~3.5 min). Run everything in WSL.

### DONE -- `item_carrier_records` (INFORMATIONAL) (2026-12-04, `d6ea112`)

Sirsi only: an identifier whose extra records are all item carriers (fields below 900 identical to the
first) is no longer a `duplicate_identifier` entry (it was listed per record under DUPLICATE RECORDS /
POSSIBLE DATA LOSS although nothing changes). It is now one summary entry, count line `N identifier(s) on
M record(s)` plus the first 25 identifiers (`SirsiDuplicateTracker.carrier_summary`, `CARRIER_CATEGORY` in
qa.py; built in cli.py with `count_lines`/`separate_file_notes`). A group with any true duplicate, or a
renamed id (synthetic member), stays a `duplicate_identifier` entry with its carrier lines. Same switch
(`--check-duplicate-identifiers`). NSCC: `u175490`, `u565646` -> 2 identifiers on 5 records, and the
DUPLICATE RECORDS section is gone. pytest 1059 passed, flake8 clean.

### DONE -- `recovered_untranscodable_subfield` (NEEDS REVIEW) (2026-12-04, pushed on `main`: `8ee6fc9`)

A subfield whose last multi-byte (CJK) MARC-8 character is cut off at the field end keeps its
readable text, the character becomes U+FFFD, and the field is kept even if it was `$a`
(`_Marc8Recovered`, `CUT_OFF_MARKER` in marc8.py; `_untranscodable_category` in cli.py routes by
"; dropped " in the detail). Any other decode error still drops the subfield/field
(`removed_untranscodable_subfield`, FIXED/REQUIRES ATTENTION). Same switch (`--transcode-marc8`).
Real logs: WTS 4 hits in 2 records, Nashville State 1, all cut-off characters. Not yet run on real
data (the user will do the real-data runs later). pytest 1058 passed, flake8 clean.

**Decisions (user, 2026-12-04):** skip `incomplete_852` (an 852 with no `$b` among several is dropped
by `split_holdings_multiple_852`; no real hits found; FOLIO takes one 852 per holdings record, hence
the split). Forget the "problem 2" thread (context lost). Place lexicon for 650 `$Fall River.`
(guess is `$x`, really `$z`), joining a 500's two lost-code subfields (u72325), and the two
design-level recoveries (merged 040 dropped ISBN/call number -> 020/090; dropped duplicate
100/240/245 subfields -> note) are parked: "come back to these".

**Recover-instead-of-delete candidates (2026-12-04, user: parked except the first, which is in progress):**
1. `field_removed_because_missing_a` -- DECIDED: LEAVE AS IS (user, 2026-12-04). Counted with the current
   code: GTU (404,956 bibs, sierra) 7 fields, all unrecoverable junk/one-off damage (010s and 700 `$t`-only
   are already handled by other rules); NSCC_bibs_20261202.mrc (48,221 bibs, **sirsi**, 26 s) 2 fields: a
   655 `$2fast $0...` (no text, unrecoverable) and a 650 `$zIreland $zDublin.` (only-`$z` heading; a rule
   promoting the first `$z`/`$x`/`$v` of a 650/651/655 to `$a` would fit, ~1 per 48k records, not built).
   NSCC also showed 1 `recovered_untranscodable_subfield` (record 40063, 880 `$a`). NSCC needs
   `--source-system sirsi` (sierra writes 0 records: no 907 `$a`).
2. COUNTED, LEFT AS IS (2026-12-04): `removed_non_repeatable_duplicate` -- GTU 624 fields in 605 records
   (609 exact duplicates, no loss; the 15 others: 11 junk 003s, 2 blank 008s, 1 older 005, 1 duplicate 240);
   NSCC 60 in 26 (extra 003 `OCoLC` next to `SIRSI`; second 001/005/008 on a few records, the 001 an old
   OCLC number that could go to a 035). Removed copies are junk or stale; no recovery worth building.
   `removed_880_missing_6` -- GTU 0, NSCC 0, a_2026-11-13 (703,688 bibs) 3 fields in 2 records, all 880
   `$g`/`$t` contents lists duplicating a kept 505; re-linking not worth it.
   `merged_duplicate_040_dropped_data` -- GTU 3 records (a dropped 040 holding an ISBN, or a call number:
   `.b13582938`, `.b13733989`, `.b14152538`), NSCC 0; could move to 020/090, too rare so far.
   `moved_duplicate_dropped_subfield` -- GTU 3 records (2x a second 245 -> 740 dropping `$c`; 1x a second
   100 -> 700 dropping a `$6`), NSCC 0; `$c` could go to a 500, not built.
   **LIST CLOSED (user, 2026-12-04):** no work on any 852 (`removed_extra_852_b`,
   `holdings_852_duplicate_nr_subfield`, `incomplete_852`); no recovery for `truncated_oversized_field` /
   `trimmed_oversized_record` (they point to a real problem the library should look at); no place
   lexicon (not cost-effective); no promotion of a 650/651/655's `$z` subfields to `$a`; no join of a
   500's lost-code subfields (NSCC record 46284, `u72325`: a pasted website menu, one in 48,221, with raw
   HTML, so recovering it adds nothing). NSCC = Nashville State CC (`working/NSCC_bibs_20261202.mrc`, the
   newer file; `sample_files/nashvillestate_bibs_202693.mrc` is the Sept one). Remaining invalid-subfield
   leftovers on it have no general fix (seven 650/651 `$.`, a 655 `$\`, a 245 `[Clarksville] :`, an 880
   `$ESC(B(1573-1645)`).
   (Old note, superseded:) PARKED, not counted: `removed_extra_852_b` / `holdings_852_duplicate_nr_subfield` (differing `$b` -> second holdings record
   or note; identical duplicates lose nothing); `merged_duplicate_040_dropped_data`;
   `moved_duplicate_dropped_subfield`; `truncated_oversized_field` / `trimmed_oversized_record`
   (split or move text to a note; field-dependent, harder).
3. Probably leave: `removed_bad_call_number` (punctuation-only 852 `$h`), `truncated_008`
   (trailing bytes are not 008 data; original is in the log).

### Sweep DONE (uncommitted on `main`, 2026-11-25); FOLIO "required subfield" rule table still OPEN (later, separate task)

**1. Sweep -- BUILT.** Switch `--remove-whitespace-only-subfields` (bib, on, in group
`structural-salvage`). `subfield_content_kind` (common.py) classifies empty / whitespace /
punctuation / content; `strip_whitespace_only_subfields` (patching.py) removes whitespace-only
subfields (category `removed_whitespace_only_subfield`, INFORMATIONAL); runs after the
010/identifier checks and before `strip_880_missing_6` (`cli.py`). `find_punctuation_only_subfields`
(qa.py) reports punctuation-only (category `punctuation_only_subfield`, INFORMATIONAL: header
+ count, full list only via `--log-full`), same switch. Tests: `TestWhitespaceOnlySubfieldSweep`; the identifier test that
turns its own switch off now also passes `--no-remove-whitespace-only-subfields`. pytest 1030
passed, flake8 clean. Not yet run on real data. Original plan and decisions (user, 2026-11-25): A general sweep of every
BIB record for subfields with no real content. Whitespace-only: REMOVE. Punctuation-only:
REPORT only (own log category, per the log section taxonomy; FOLIO import is not
affected by it, and removal can change meaning, e.g. a `$c` of `/`). Bib only to start.
No exclusion list: a bare/whitespace `$6` or `$8` carries no linkage, so removing it
loses nothing. Keep the existing specific checks (010, 019/020/022/024/028/035/074,
852, 245, 02x) as they are and run the sweep AFTER them as a mop-up; write one shared
classifier (empty / whitespace / punctuation) so they can adopt it later. Do NOT
refactor them into the sweep now (their docstrings hold live-FOLIO findings; ~150-280k
tokens and easy to lose behavior). One new switch (group, gating, docs, tests, same switch syntax as the others); estimate 30-60k tokens.
Already in place: `strip_null_identifiers` (`remove-null-identifiers`, any tag,
ZERO-length only), `strip_empty_fields`, and `strip_880_missing_6` (treats an empty or
whitespace `$6` as missing and removes the 880; runs after `strip_null_identifiers` at
`cli.py` ~2750/2776). The other `remove_null_identifiers` call site (`cli.py` ~869) is in
the holdings repair function, where the 880 check does not run (bib-only switch), so
that is not a gap. In the bib pipeline, place the new sweep so an 880's `$6` is never
stripped after the 880 check has passed it.

**2. Required-subfield rules (later, separate task).** Nobody has gone line by line
through the rules. `required_a_tags.txt` / `holdings_required_a_tags.txt` are hand-
curated conventions, not the standard (LC marks only R/NR, never "mandatory"), and
`standard_marc_fields.txt` has tags and titles only. The rules that matter are FOLIO's,
not LC's. Ways to find them, best first:
  - FOLIO's mapping rules (`marc_bib_rules.json` in folio-org/mod-source-record-manager;
    `tools/build_instance_mapped_marc_fields.py` already downloads it, but keeps tag
    level only). Extract per tag/subfield the target instance property and any
    conditions; or export the tenant's own rules from the live system.
  - The target schemas (folio-org/mod-inventory-storage instance / holdings
    schemas): a property that is required or `minLength`/non-null is where a
    mapping that yields "" or null rejects the record (the 010 `$a` case:
    "identifiers[0].value must not be null"). Cross-reference these two to derive "this
    subfield must be non-empty or the record is rejected".
  - Empirical test with the live Data Import job profile (how the 010 `$a` rules were
    found). This is the only authoritative check; use it to confirm the derived table.
  Then hand-review and annotate (required / required if X), and consider generating the
  required-`$a` lists from it. Estimate: extraction tool 40-70k tokens; the review is the
  user's.

### DONE (awaiting real-data run on EC2) -- Sirsi 002 copied from the 001 (2026-11-24, pushed on `main`: `f7b44b8`, `abb74c3`)

Why: the transform/load drops the last digit of a b/c/o/i/v + 8-digit id (Sierra-style), so for Sirsi the
002 carries the id instead. Data Engineers must use `"ilsFlavour": "custom"` and `"customBibIdField": "002"`
in the task definition (this wording is the category description, bold lead in the PDF).
- `--source-system sirsi` only; switch `--add-002-from-001` (default on, `--no-add-002-from-001` off).
  Every record loses any existing 002 and gets one copied from its 001; a 001 matching
  `^[bciov]\d{8}$` (case-insensitive) loses its letter. A duplicate-renamed 001 (`-a`, `-b`) is copied as
  renamed. The 001 itself is never changed. Code: `Sirsi002Tally`, `sirsi_002_value` (patching.py), called
  in the bib loop in cli.py right after `SirsiDuplicateTracker.track`.
- Log (user choices): `added_002_from_001` in INFORMATIONAL -- count of ALL records, then how many were
  "actually changed" (letter stripped, or a different old 002 replaced) and the first 25 of their ids
  followed by " and N others" (one summary entry, like `unmapped_marc_fields`, via `count_lines` /
  `separate_file_notes`). `removed_existing_002` in FIXED/REQUIRES ATTENTION, listed per record, only when
  the old 002 differed from the new value (data loss); same switch.
- 002 is a standard field for Sirsi (`[sirsi]` in `standard_marc_fields.txt` and `SIRSI_STANDARD` in the
  builder), so it is not reported as non-standard.
- Tests: `tests/test_sirsi_002.py`; two duplicate-identifier tests in `test_marc_repair_bib.py` now expect
  each id twice (001 + 002 copy). Suite 1013 passed, 5 skipped; flake8 clean.
- OPEN: the user expected only six records to change (o50302675, o03608729, o40839446, o40839447,
  o40839448, o05196819) but the rule as stated changes every `o`+8-digit 001: 918 in
  `working/hacc_combinedRecords.mrc`, 1,115 of 33,286 in `working/HACC_SymphonyData_EverythingbutEResources.mrc`
  (all six are in the latter). Nothing in the records (035, items, 003, collisions) separates the six
  from the rest; the user is running real data on the EC2 to see. If a narrower criterion emerges, change
  `sirsi_002_value` only.

### OPEN -- review the HOLDINGS-only categories against the new section rules (2026-11-23, to do another day)

The 2026-11-23 reorganization (below) was scoped to bib records; categories shared with holdings moved
with it, but the holdings-only ones were not reviewed. Apply the same rules (FIXED/REQUIRES ATTENTION =
data lost; NEEDS REVIEW = the tool guessed or inserted a value; FLAGGED, NOT CHANGED = detect-only
finding that suggests a broken record; INFORMATIONAL = systematic no-loss fix or low-priority
observation) and propose moves for the user's approval before building:
- Currently FIXED/REQUIRES ATTENTION: `removed_bad_call_number`, `removed_extra_852_b`,
  `holdings_852_duplicate_nr_subfield`, `holdings_852_b_suspect_content`, `incomplete_852`. Check each
  really loses data (e.g. `removed_extra_852_b` removes an identical duplicate $b in one case, which
  loses nothing -- a possible split like the three bib ones).
- Currently NEEDS REVIEW: `added_missing_852_location`, `added_missing_852c`, `holdings_856_missing_u`.
- Currently INFORMATIONAL: `recoded_852_b_to_i`, `removed_empty_852_subfield`,
  `split_holdings_multiple_852`, `holdings_multiple_004`, `missing_call_number`.
- Not in any section set (fall back to NOT FIXED, or INFORMATIONAL when fixed), but present in
  `_CHECK_DATA_LOSS`/`_ALWAYS_FULL_CATEGORIES`: `holdings_853_missing_8`, `holdings_escape_sequence`,
  `holdings_missing_004` -- decide where they belong and register them explicitly.
- Then: update `tools/generate_repair_categories_doc.py` (holdings pipeline table), regenerate
  `docs/REPAIR_CATEGORIES.md`, follow the registry in `tests/test_marc_repair_holdings.py`, and update
  the PDF introduction text in `pdf_log.py` only if a section's meaning changes.

### OPEN -- look at `dangling_880_link` / `--check-dangling-880-links` (2026-11-23, user: leave it off for now)

The check is off by default (switches.py `check_dangling_880_links`, default False). The only reason on
record is the `--check-dangling-880-links` help text (cli.py): it is a detect-only, no-fix check. No other
rationale (speed, false positives, noise on real data) is documented anywhere, so it is unknown whether
there is a real reason to keep it off. To look at: run it on real data to see how often it fires and
whether the hits are real; decide whether to turn it on by default; and if it is turned on, move
`dangling_880_link` from INFORMATIONAL (count only) to FLAGGED, NOT CHANGED, since a dangling 880 link
is a detect-only finding that suggests a broken record. Nothing was changed.

### DONE -- section reorganization by what happened to the data (2026-11-23, user approved)

Sections now (report.py `_DEDICATED_SECTIONS`, sort slot in brackets): UNFIXABLE (-1), NOT FIXED (0),
FIXED/REQUIRES ATTENTION (1, data lost only), DUPLICATE RECORDS (2), NEEDS REVIEW (3, the tool guessed
or inserted a value), **FLAGGED, NOT CHANGED (4, new: detect-only findings that suggest a broken
record, always full)**, INFORMATIONAL (5). Update: NEEDS REVIEW now sits ABOVE FLAGGED (it changed
data); `added_001_from_sirsi_035` is back in NEEDS REVIEW (listed per record). The three mixed
categories are split by outcome at the log call (cli.py `_008_length_category`, `_moved_category`,
`_merged_040_category`; detail containing "dropped" / "; truncated to " = loss): new
FIXED/REQUIRES ATTENTION categories `truncated_008`, `merged_duplicate_040_dropped_data`, `moved_duplicate_dropped_subfield`
(the last also covers the 100/240 recodes). They share the original check's switch (switches.py
`cats`). The PDF log opens with an "About this log" introduction (pdf_log.py `INTRO_*`; a test keeps
its section order in line with the registry). The .log text file has no introduction.
(Earlier note, still true apart from the above:) Moves: `unfixed_non_numeric_tag` -> FIXED/REQUIRES ATTENTION;
`moved_duplicate_to_added_entry`, `merged_duplicate_040` -> NEEDS REVIEW; `fixed_008_length`,
`collapsed_oversized_field_escapes`, `holdings_leader_byte_defaulted`, `added_001_from_sirsi_035` ->
INFORMATIONAL (so no per-record list any more); `area_code_in_041`, `invalid_041_language_code`,
`invalid_008_language_code`, `doubled_proxy_url`, `invalid_indicator_value`, `suspect_marc8_escape`,
`suspect_hex_encoded_marc8`, `transcode_marc8_failed` -> FLAGGED, NOT CHANGED. `invalid_bibliographic_level`
and the two 856 categories stay in NEEDS REVIEW. Known gaps: `moved_duplicate_to_added_entry` and
`merged_duplicate_040` can still drop data in rare cases (near-duplicate 245, a 040 holding a call
number); `fixed_008_length` truncation is a real loss now filed as INFORMATIONAL. Splitting them
into loss/no-loss categories is the open follow-up. Tests were updated to follow the registry.

### OPEN (older, partly superseded by the DONE note above) -- move categories out of FIXED/REQUIRES ATTENTION that have no real data loss (2026-11-23, proposed, user has NOT approved the moves yet)

The user's rule: FIXED/REQUIRES ATTENTION should hold only categories with real data loss
(a removed field/subfield/data). 15 of its 31 categories are `NO DATA LOSS` in `_CHECK_DATA_LOSS`
(report.py). Proposal given to the user, awaiting a yes/no:
- **-> INFORMATIONAL, count only (8):** `padded_indicators`, `recoded_852_b_to_i`,
  `removed_empty_852_subfield`, `split_holdings_multiple_852`, `deduped_010_lccn`, `added_field`,
  `recoded_6xx_b_to_a`, `recoded_title_only_7xx_to_730`.
- **-> NEEDS REVIEW, still listed in full (7):** the tool inserted or guessed a value, nothing lost:
  `added_001_from_sirsi_035`, `added_default_245`, `added_missing_852_location`,
  `invalid_bibliographic_level`, `holdings_leader_byte_defaulted`, `reattached_orphaned_field`,
  `fixed_misaligned_008` (only the trailing-shift records are listed; the blanks-at-008/11 ones stay
  count-only).
- **Stay (16):** every DATA LOSS / POSSIBLE DATA LOSS category. `collapsed_oversized_field_escapes`
  is the doubtful one (only collapses redundant escapes, may really be NO DATA LOSS) -- ask the user.
- NEEDS REVIEW is documented as detect-only, so its description in `_SECTION`/docs needs a line saying
  it also holds fixes that insert or guess a value. Alternative if the user wants it detect-only: a new
  section (but they are trying to cut categories).
- How: edit `_FIXED_REQUIRES_ATTENTION` / `_NEEDS_REVIEW` / `_INFORMATIONAL` in
  `marc_repair_lib/report.py`; INFORMATIONAL is never listed in full (remove from
  `_ALWAYS_FULL_CATEGORIES` too); update the section column in `tools/generate_repair_categories_doc.py`
  and regenerate `docs/REPAIR_CATEGORIES.md`; fix tests that assert section names.

### DONE -- duplicate-identifier grouping, 008 fix and category merge, section order (2026-11-23, pushed on `main`: `9e73087`, `5fef763`)

- **One `duplicate_identifier` entry per identifier** (all source systems, bib and holdings): the first record
  is the log line, every record in the group is an indented `position N (length L)` line saying what happened
  (first occurrence / item carrier / true duplicate renamed `-a`). Holdings lines also show `004`. Count line
  reads `N identifier(s) on M record(s)` (computed in `write_log`). `duplicate_identifier_suffixed` and
  `duplicate_identifier_item_carrier` no longer exist. Code: `SirsiDuplicateTracker.entries` and
  `find_duplicate_identifiers` in qa.py.
- **Trailing-shift 008 fix** (inside `--fix-misaligned-008`, no new switch): an 008 with 4 blanks at 15-18 and
  its last 4 bytes cut off (HACC export; 14 records in the 33,286-record file, language read as `1 0` etc.).
  `realign_008_trailing_shift` / `fix_008_trailing_shift` (patching.py) remove the blanks; language = first
  041 `$a` then 040 `$b` code starting with the surviving letter at 39, else `|||`; modified record blank;
  cataloging source `|`. Runs before `fix_misaligned_008` and `fix_008_length`. Record 25015's `ent` is a
  different problem (typo for `eng`), deliberately not fixed.
- **008 log categories merged 8 -> 4:** `added_default_008` (bib, holdings, 773-derived),
  `fixed_008_length` (bib and holdings), `fixed_misaligned_008` (both realignments; now FIXED/REQUIRES
  ATTENTION; blanks-at-008/11 are counted only, trailing-shift records listed -- `_COUNT_UNLESS_DETAIL_STARTS`
  in report.py), `invalid_008_language_code`. Gone: `added_default_holdings_008`, `fixed_holdings_008_length`,
  `derived_008_date_from_773`, `fixed_008_trailing_shift`. The switches are unchanged.
- **Log section order:** UNFIXABLE, NOT FIXED, FIXED/REQUIRES ATTENTION, DUPLICATE RECORDS, NEEDS REVIEW,
  INFORMATIONAL (`_DEDICATED_SECTIONS` numbers in report.py).
- `tests/fixtures/kitchen_sink_*.log` are stale reference logs (old section order, an old "INFORMATION ONLY"
  section); nothing compares against them.
- 984 tests pass, flake8 clean.

### DONE -- `unmapped_marc_fields`: list the tags FOLIO's default MARC-to-instance map does not map (2026-11-23, pushed on `main`: `286a122`, `26bcf3a`, `c437496`, `9d0b808`, `e2a719d`, `f5172dc`)

- Report-only, default-on, bib-only check (`--check-unmapped-fields` / `--no-check-unmapped-fields`, in the
  `detect-only` group). One section in the main log, INFORMATIONAL, category `unmapped_marc_fields`: one line per
  tag, `\tTAG: N instance(s) in M record(s)`, under a description saying the fields stay on the MARC record but will
  not display on a FOLIO instance record and will not be searchable in Locate. Tags 59x, 69x and 79x (local-use
  ranges) get a `*` with a footnote line. Nothing in the record changes.
- Tag level only: a tag counts as mapped if FOLIO's default rules (`marc_bib_rules.json` in
  folio-org/mod-source-record-manager) have any rule for it, even one that depends on indicators/subfields.
  00X and 9XX tags and non-numeric tags are never listed (in code).
- `instance_mapped_marc_fields.txt` (shipped via `install.sh`): `[mapped]` = 115 tags, generated by
  `tools/build_instance_mapped_marc_fields.py` (downloads `master`, or pass a local tenant export; the date and
  source are in the file header). `[ignored]` = tags never listed, `TAG` or `FIRST-LAST` ranges, hand-edited and kept
  when regenerating. Default: `010-199`, `300-399`, `700-729`, `731-739`, `741-789`, `800-889`. 2xx (variant titles), 4xx (440/490
  series, which FOLIO does not map), 730 and 740 (searchable added titles) and the local ranges 59x/69x/79x/89x
  stay listed. `--instance-mapped-fields-file` points at another list.
- Code: `UnmappedFieldTally`, `load_instance_mapped_fields` (returns `(mapped, ignored)`) in `patching.py`; the
  section text comes from `UnmappedFieldTally.summary()` and is written through `write_log`'s new `count_lines`
  parameter plus `separate_file_notes` (one summary `LogEntry` is added after the loop).
- `INFORMATION ONLY` no longer exists as a section: `non_standard_marc_fields` (still in its own
  `_non_standard_fields.txt` report, not the main log) and `unmapped_marc_fields` both use INFORMATIONAL.
- HACC (27,862 records): 22 unmapped tags listed (210, 222, 242, 257, 263, 270, 440, 490, 596-598, 690-699, 890, 891).
- Tests: `TestUnmappedMarcFields` in `tests/test_marc_repair_bib.py`. 976 pass, 5 skipped; flake8 clean.
- Unconfirmed: the list uses `master`, not a pinned FOLIO release; a tenant with customized rules should regenerate
  from its own export. The EC2 install needs the installer run to get the new file.

### DONE -- `--source-system sirsi`: 001 from a Sirsi 035, Symphony duplicate handling (2026-11-23, pushed on `main`)

- New source system `sirsi` (prompt order: 1 sierra, 2 wms, 3 sirsi, 4 other -- `other` stays last).
  A record with no/blank 001 gets one from the first `035 $a` containing "sirsi" (any casing), label and
  spaces removed; logged `added_001_from_sirsi_035` (FIXED/REQUIRES ATTENTION). No usable 035 -> still
  `record_identifier_required` (UNFIXABLE). Code: `sirsi_id_from_035` (qa.py), `add_001_from_sirsi_035` (patching.py).
- Symphony repeats a record to carry item data (999) too big for one record. `SirsiDuplicateTracker` (qa.py)
  compares fields below 900 strictly (order-insensitive, 001 excluded): identical -> carrier
  (item carrier, 001 untouched); different -> true duplicate, 001 gets `-a`, `-b`, ...
  `-z`, `-aa`, ... (renamed). The first record keeps its 001. The log has ONE `duplicate_identifier` entry per identifier (sirsi only), one indented line per record.
  Only with `--source-system sirsi` and `--check-duplicate-identifiers`; other systems still use `find_duplicate_identifiers`.
- Duplicate-identifier detail text changed for every source: `... identifier used on N records total. This
  record length LLLLL. Also at position(s) P = length LLLLL; ...` (positions are file positions, not record
  numbers). Description says Symphony, not Voyager.
- `--source-system sirsi` also treats 596 (library ownership) as a standard field, so it is not listed by
  `non_standard_marc_fields`: a `[sirsi]` section in `standard_marc_fields.txt` (and in
  `tools/build_standard_marc_fields.py`, `SIRSI_STANDARD`), loaded like `[wms]`. Other systems still list 596.
- A renamed duplicate 001 (`X-a`) is registered as seen: an existing `X-a` is skipped (`X-b` is used) and a
  real `X-a` arriving later is compared with the renamed record and renamed in turn.
- With `--source-system sirsi` the 999 -> 949 move (`--move-999-to-949`, on by default for other sources) is NOT
  done: the user said moving Sirsi's 999 would cause problems. The skip is in `cli.py` (loop and
  `active_categories`); the source-system banner says so, and `moved_999_to_949` never appears in a sirsi log.
- Unconfirmed: the user thinks Horizon may behave like Symphony (carrier records); not implemented for it.
- HACC file (`working/hacc_combinedRecords.mrc`, 27,862 records): 73 records with no 001 (all have a Sirsi 035);
  5 duplicate pairs, all true duplicates (none are carriers). The 73 are in `working/missing_hacc_001.mrc`.

### DONE -- progress %, 856 recode, n/a -> und, flake8 clean (2026-11-16, pushed on `main`: `7a04b5c`, `932bcc1`, `6c22988`)

- **Progress % / ETA** (`ProgressReporter`, `report.py`) now follow bytes of records
  actually processed (`progress.bytes_consumed`, set in the bib loop and via the
  holdings estimate hook), not the reader's 16-32 MB read-ahead, so the % moves with
  the record count. The `--split-bib-holdings` split step still uses read-ahead.
  Size is `len(rec_text)` (chars), slightly low for non-ASCII. Not run on real data.
- **856 without `$u`**: `recode_856_missing_u` also restores a URL whose first letter
  became the subfield code (`$https://x` = code `h` + `ttps://x`; `$www.x` = `w` +
  `ww.x`), bib and holdings. `bib_856_missing_u` / `holdings_856_missing_u` now report
  fixed records as one count line (`N record(s) recoded to $u -- NO DATA LOSS (not
  listed)`), only unfixed ones listed (`_SUMMARIZE_FIXED_ENTRIES`, `report.py`). The
  header count still adds both; category descriptions / `docs/REPAIR_CATEGORIES.md`
  not updated for this.
- **`n/a` / `N/A` -> `und`** in 008/35-37 and 041 language subfields, inside
  `fix_language_code_case` (same switch, still count only). `pog` and `grk` are
  deliberately NOT guessed (user's decision).
- **flake8**: `.flake8` (120 columns, excludes venvs/`working`/`.claude`, per-file
  ignores for the `tools/context_probe/polyglot_detector_marc.py` sample text); the
  remaining warnings were fixed, `flake8` now reports nothing. A stray git-ignored
  `venv2/` in the repo root is what made unconfigured flake8 report ~30k warnings.
- **PSU file** `working/psu_a_2026-11-13.mrc` (703,688 bibs, same count as the
  a_2026-11-13 run): 15,462 have no 001 (24 have two); 001s are a mix (`KSUC########`,
  `ocm`/`ocn`, `Gutenberg-n`, `JOA...`, `MIU-...`, none `.b`); every record has a 907
  `$a`, all plain digits (e.g. `1000297`: no `b`, no check digit, no `x`). Item records
  carry `b` + number; the user will fix that at the item level and thinks it is OK.
  A missing 001 is not flagged on a Sierra run (by design: `record_identifier_required`
  needs 907 `$a` for `sierra`, 001 for `wms`/`other`).

### DONE -- PDF copy of every log; `removed_invalid_subfield` log text truncated (2026-11-16)

Each bib/holdings log is also written as `<same name>.pdf` (on by default,
`--no-pdf-log` skips). `marc_repair_lib/pdf_log.py` parses the finished `.log`
(contract with `report.write_log` checked by `tests/test_pdf_log.py`) and lays
it out with reportlab: run summary, clickable table of contents (kind ->
category, page numbers), headings, PDF bookmarks, "Page X of Y" footers. A
703,688-record run's 30k-line log -> 589 pages in ~2.4 s. A failure or missing
reportlab only warns. Fonts are BUNDLED in `marc_repair_lib/fonts/` (searched
first, then system dirs, then Courier/Helvetica) and embedded in the PDF, so
EC2 hosts need nothing installed: DejaVu Sans/Bold/Mono/Mono-Bold (primary) plus
GNU Unifont 16.0.04 `Unifont.ttf` + `Unifont-SMP.ttf` (OFL; official TTF builds
from github.com/multitheftauto/unifont releases -- GNU's own site only ships
CFF .otf, which reportlab can't embed). Unifont is a per-character fallback for
anything DejaVu lacks (CJK etc.), lazily loaded; its glyphs are 1 or 2 cells
wide so `_wrap_cells`/`_Fonts.cells` wrap by display width. Still `?`:
characters in no font (e.g. U+10FFFD); the page-1 note counts them and lists
the first few code points (`missing_summary`). No Arabic/Hebrew shaping or bidi
(reportlab limit). Fonts add ~28 MB to the repo and to each install.sh run
(it re-fetches all files). `install.sh` fetches `pdf_log.py` and every font file
(test_profiles checks the list); reportlab is in `requirements.txt`/
`pyproject.toml`. `--sample-log` has no PDF.
Also: `strip_invalid_subfield_codes` now quotes removed text via `_log_preview`
(40 chars) -- it had put a 3,284-char subfield in the log. Full suite: 891
passed, 4 skipped.

### OPEN (DEFERRED by the user until they have researched FOLIO's behavior) -- label "doesn't block loading" checks, and make them easy to strip (2026-11-16)

The URL checks (`doubled_proxy_url`, `bib_856_missing_u`,
`holdings_856_missing_u`) never say in the log whether the record still loads;
only `unfixable` mentions loading. The code leaves these records in the main
output unchanged, but nothing here confirms how FOLIO Data Import treats an 856
with no `$u` -- confirm before writing it into the descriptions. Proposal: a new
log section (e.g. "DOES NOT BLOCK LOADING") plus a sentence in each
description, and a `--no-group-link-checks` switch for just the URL ones.
`--no-group-detect-only` already exists but covers only `check-*` switches; the
856 ones are fix-plus-flag (`fix-856-missing-u`), so turning those off also
stops the `$u` recode. Other NEEDS REVIEW checks that are detect-only and still
write the record: `area_code_in_041`, `invalid_041_language_code`,
`invalid_008_language_code`, `invalid_indicator_value`. NOT the same:
`suspect_marc8_escape`, `suspect_hex_encoded_marc8`, `transcode_marc8_failed`,
`unfixed_non_numeric_tag` (possible damaged text/tags). Need the user to say
which categories belong in the new section.

### DONE -- Sierra log record id comes from 907 `$a`; source system in the log header (2026-11-16)

`record_identifier` (`marc_repair_lib/qa.py`) now follows the source system:
`sierra` -> 907 `$a` whatever its shape (001 only if 907 `$a` is missing/blank),
`wms`/`other` -> 001. With no source system set the old guess stays (907 `$a`
only if it looks like `b...`/`.b...`). It reads a module-level setting
(`set_source_system`), set by `resolve_source_system` in `cli.py`, so the ~50
call sites are unchanged. Every log header now has `Source system: ...` (or
`NOT SET`) above `Switches:` (`describe_switches`, `switches.py`). 4 new tests;
full suite 895 passed, 4 skipped.
Not confirmed: the a_2026-11-13 log (ids like `ocn317711891`) didn't record the
source system and the source `.mrc` isn't on this machine, so it is unknown
whether that run was Sierra. Re-run with `--source-system sierra` to check.

### DONE -- misaligned 008 realignment + language-code checks for 008 and 041 (2026-11-05, committed and pushed on `main`)

Triggered by Carolina (`CUMARCExport110226.mrc`), where 146 bib 008s had their
fixed fields after date1 shifted (blank run at 008/11 too long/short), so
008/35-37 read as junk. Based on the customer's `fix008.py`, generalised.
New data file `approved_language_codes.txt` (516 codes from the LC page; a
leading `-` = obsolete but still known; shipped by `install.sh`). ISO 639-2
was compared and adds nothing (MARC uses the bibliographic forms).

| Category | Switch (default on) | Section |
|---|---|---|
| `fixed_misaligned_008` | `--fix-misaligned-008` (in `--group-normalization`) | INFORMATIONAL, count only |
| `fixed_language_code_case` | `--fix-language-code-case` (in `--group-normalization`) | INFORMATIONAL, count only |
| `split_041_language_codes` | `--split-041-language-codes` (in `--group-normalization`) | INFORMATIONAL, count only |
| `invalid_008_language_code` | `--check-008-language` | NEEDS REVIEW, full |
| `invalid_041_language_code` | `--check-041-language` | NEEDS REVIEW, full |
| `area_code_in_041` | `--check-041-area-code` | NEEDS REVIEW, full |

- `realign_008` (`patching.py`) runs BEFORE `fix_008_length` (which would cut
  the `g` off `eng` on a 41-byte 008). It finds exactly ONE approved code
  preceded by the "index, blank, lit form, biography" tail; none/several, or
  a non-blank char that would be lost, leaves the field alone. `n.d.` date1 ->
  type `n`, `uuuu`/`uuuu`; a trailing `en` is restored to `eng`. All 146
  Carolina records fixed (136 len 40 + 10 len 41), no info lost.
- 041: `$a $b $d $e $f $g $h $j $k $m $n`, checked in 3-char pieces (run-together
  codes); skipped when ind2 = 7 or a `$2` is present. Geographic area codes
  (`n-us`, `s-cl---`) go to `area_code_in_041` instead (they belong in 043).
- Suggestions (`suggest_language_codes`, max 3): alias (`jap`->`jpn`),
  "no language" text (`n/a` -> `zxx`, `und`), two-letter ISO 639-1 -> MARC,
  blank/`|` wildcards (`ng ` -> `eng`), two-of-three letters / swap; ties broken
  by how often each code occurs in THIS file (counted during the run, hints
  appended at the end like the 852 `$c` suggestions), then a common-language
  list. Detail messages never include the whole 008.
- `split_041_language_codes`: `fre eng` -> `$a fre $a eng` (repeated subfield),
  only when every piece is an approved code (case ignored; a piece may be
  run-together codes). Runs before the case repair.
- Results with the case fix (before the space split): Carolina 008: 1 bad
  (`pog`); GTU 008: 18 (`n/a`, `ng `, `er `, `|en`); WTS 008: 26 (24 `N/A`).
  041 invalid: Carolina 1; GTU 344 -> 210 subfields (199 records), 106 case
  fixes, 27 area-code records; WTS 179 -> 65 (63 records), 57 case fixes, 1
  area-code record.
- OPEN: 041 leftovers seen: `grk` (gre or grc? not aliased), truncated
  `engfr`/`engga`, call-number-like text in one GTU 041 (record 30227);
  `n/a` / `N/A` -> `und` is DONE (2026-11-16); `pog` / `grk` are left alone on
  purpose (user: don't guess); 043 content itself is not checked;
  no 008-vs-041 consistency check (would be noisy for translations).

### DONE -- holdings 856 recode + learned 852 `$c` suggestions (2026-11-02, committed and pushed on `main`: `410767e`, `83a798d`)

**`holdings_856_missing_u` now recodes, like bib.** A holdings 856 with no `$u`
gets the same `recode_856_missing_u` as bib (lost `u` code, or one subfield
that is only an http(s)/`www.` URL, any code); the rest is still flagged. The
switch was renamed `check_holdings_856_missing_u` -> `fix_holdings_856_missing_u`
(`--fix-holdings-856-missing-u`; old `--check-`/`--no-check-` spellings kept as
aliases; it left the `detect-only` group). A saved profile using the old dest
name would need updating. Category now POSSIBLE DATA LOSS with the blank line
between loss groups, same as bib. Docs regenerated; one holdings test added.

**`added_missing_852c` log lines now carry a learned suggestion.** The
placeholder is still `Migration` (decided: leave it; the suggestion is
log-only, nothing extra is written). `Location852cSuggester`
(`patching.py`) counts the real `$c` of every holdings record in the same file,
keyed by (852 `$b`, first 2 chars of 007, has 853/863/866, has non-empty `$h`).
At the end of the run each placeholder line gets
` (perhaps should be 'X': 96% of 2,301 similar records with a $c)`, only when
the context has >= 30 examples and one location wins >= 90%
(`MIN_RECORDS`/`MIN_SHARE`). Exact-context match only, no fallback to a looser
one. Nothing is hardcoded per client (an earlier Bucknell-hardcoded version was
replaced). Single pass: the log entries are patched after the loop in
`repair_holdings_records`. `Migration` is never learned. Tests: 2 new.

**Verified on the real, unfixed Bucknell holdings (379 records, EC2):** nearly
all get Journal Collection (98% of 896 or 100% of 1,299 similar records);
184743 -> Closed Stacks, 766802 -> DVD Collection, 16946 and 767954 -> Stacks
(91% of 20,533, weakest). About a seventh get no suggestion. Earlier analysis
of the (already-repaired) file: none of the 379 has a location miscoded in
another subfield; 1 of 379 has an 856, so they are print serials/microform, not
electronic-only.

**Open / not done:** no option to apply the suggestions (log only); a list of
record ids grouped by suggested location for Bucknell to approve was offered,
not built. Full suite: 841 passed, 4 skipped.

### DONE -- mojibake fixer hardened, pure Python, no ftfy (2026-10-30, committed `dd1d112`)

`_fix_mojibake` (`marc_repair_lib/patching.py`) no longer round-trips the
whole subfield through cp1252. It now finds each UTF-8 lead byte + continuation
bytes shown as cp1252 characters (regex `_MOJIBAKE_SEQUENCE`), maps them back
to bytes and replaces the run only if it is strictly valid UTF-8. Fixes four
gaps in the old version: (1) the five bytes cp1252 leaves undefined
(0x81/0x8D/0x8F/0x90/0x9D -> `A`-acute, `I`-acute etc.) now round-trip via a
"sloppy" fallback; (2) any lead byte, not just `Ã`/`Â`/`â€` (Polish, Czech,
Cyrillic, Greek, Arabic, CJK); (3) correct non-cp1252 text in the same
subfield no longer blocks the repair; (4) up to 3 layers of double-encoding.
Same switch (`--fix-mojibake`), same category (`fixed_mojibake`), still only
runs on records declaring UTF-8 (after MARC-8 transcoding). ftfy was evaluated
and rejected (extra dependency, normalizes quotes/NFC, does nothing for MARC-8).
README row updated; `docs/REPAIR_CATEGORIES.md` needed no change.

**Guard against junk runs (added after the first GTU run):** a run that
decodes to a non-Latin letter/combining mark is left alone when the same
subfield already holds non-Latin letters outside any run (already-correct
Arabic/Hebrew/Cyrillic...), and a run that decodes to an unassigned code point
is never repaired. Runs decoding to punctuation, symbols or Latin letters are
always repaired. Known trade-off: Cyrillic/Arabic mojibake inside a field that
also holds genuine non-Latin text is skipped (conservative).
Tests: 8 new in `TestFindAndFixMojibake` (incl. the guard cases); full suite
838 passed, 4 skipped.

**GTU run (404,956 bibs, `--no-profile`, 155s):** old logic fixed 0
subfields; new logic with the guard fixes 1 subfield in 1 record. All 404,956
GTU records declare MARC-8 on input, so almost nothing reaches this step as
mojibake. The one fix is real: "â€œNations" -> curly open quote (the
neighbouring `â€s` apostrophe lost its last byte and can't be repaired). The
other hit from the unguarded run -- a garbled Arabic field where "Thaana"
junk and `Ø·` were rewritten -- is now left alone.

### DONE -- run profiles, verified on real EC2 data (2026-10-29, merged to `main` and pushed; branch `feature/profiles` deleted 2026-10-29, fully merged)

**Verified on EC2 against a real mixed file:** `--profile mark-wms` run
against `working/bucknell_marc.mrc` (large real Sierra export, now on this
machine too) split and repaired both halves correctly -- bib half honoured
the profile's switches, both `_repaired` files and logs appeared as
expected. First run (before the parsing-overhead fix below) took 776.36s
start to finish; second run (after) took 722.49s. Still unproven: the
`mark-bib` / `mark-holdings` profiles (no switches beyond the mode flag).

**Next step (if wanted): try `--list-profiles` and `--profile mark-bib` /
`mark-holdings`** on already-split files, and a `nohup ... &` run with
`--profile NAME` to confirm that path end-to-end. Decided: with several
profiles and no TTY the run errors (kept deliberately; no fallback
profile).

**First EC2 run (bucknell, 1.47M records) found two things, both fixed:**
`install.sh` never shipped `holdings_required_a_tags.txt` (holdings repair
crashed with FileNotFoundError; a test now checks every data file the code
loads is in `FILES`), and the source-system question came late and silently
skipped without a TTY. `resolve_source_system()` now asks up front (before a
split too), always prints `Source system: ...` (or `NOT SET`), and the bib half
inherits the answer. A missing input path also gets a clean error/prompt.

**Status: built, 655 tests pass (39 in `tests/test_profiles.py`), flake8
(`--max-line-length=100`) clean on the new files; `marc_repair.py` still has its
51 pre-existing warnings, none new. Not yet tried on EC2 / real data.** Code:
`# Run profiles` section + `build_parser()` in `marc_repair.py`;
`marc_repair_profile.py`; samples in `profiles/examples/` (deliberately NOT in
`profiles/` itself -- shipped there they would trigger the multi-profile menu,
or the non-TTY error, for every existing user and test run); README section
"Using profiles"; `install.sh` now fetches the tool and the 3 samples.
Notes: `profiles/*.json` are user data (consider gitignoring if personal);
the wizard asks every option (q ends early).

**Split + profiles (fixed 2026-10-29):** `--split-bib-holdings` used to
recurse via `main([bib_path, "-o", ...])`, which only forwarded `-o` and would
have re-selected a profile and re-split forever under a profile that sets
`split_bib_holdings`. `main()` is now parse + profile selection, then
`run(parser, args)`; the bib half calls `run()` with a copy of the resolved
args (`split_bib_holdings` off, `log` reset, bare `--mrk`/`--sample-problems`).
Holdings half still forwards only its curated few switches -- extending it is
open if wanted.

Original goal: let users keep named sets of switches ("profiles") so the ~60 options do
not have to be retyped, since people use the tool with different philosophies.

Decisions (agreed with the user):
- JSON profiles; keys are long option names without dashes, using the positive
  meaning (`--no-fix-mojibake` -> `"fix_mojibake": false`). Input/output paths
  are never in a profile.
- Search `--profile-dir` if given and usable, else only `profiles/` next to the
  script. 0 profiles: behave as before. 1: print `Using profile: <name>` and
  continue. N: numbered interactive menu. Not a TTY: error unless `--profile`.
- Precedence: defaults < profile < explicit switches (`parser.set_defaults`).
  Unknown keys / wrong types are hard errors.
- Loading and selection live in `marc_repair.py` (argparse setup is pulled
  out of `main()` into `build_parser()`). Creating profiles (`init` wizard and
  `save` from switches) is a separate script, `marc_repair_profile.py`, that
  reuses `build_parser()`. Sample profiles ship in `profiles/`.

### DONE -- skip the exact oversized-record byte check for records that obviously fit (2026-10-29, on `main`: `49bbcc3`)

**Status: built, 656 tests pass, flake8 unchanged (51 pre-existing warnings,
none new), output confirmed byte-identical before/after. Small real-world
win (see profiling below), not the large one hoped for.**

Prompted by "script run time has increased" -- traced to
`record_exceeds_max_length()` (added by the trim-oversized-record work,
2026-10-29) re-encoding every field of every record to bytes just to check
a 99999-byte limit almost no record is near, duplicating work
`assemble_marc()` does right after. Fixed with a cheap char-count upper
bound computed straight from field structure (no `delimited()` string
build, no `encode()`) -- `len(f.content)` for control fields,
`len(indicators) + sum(2 + len(data) for subfields)` otherwise (2 =
subfield delimiter + code byte). 1 char is at most 4 UTF-8 bytes (latin-1:
exactly 1), so if that pessimistic bound already fits under
`MAX_RECORD_BYTES`, the real encoded total can only be smaller and the
exact per-field encode pass is skipped entirely. Only records that could
plausibly exceed the limit fall through to it. Code:
`record_exceeds_max_length` in `marc_repair.py` (~line 1847).

**Profiled against a real 20k-record sample of `working/bucknell_marc.mrc`
through `--profile mark-wms`** to see why the EC2 before/after times (776s
-> 722s, ~7%) were far short of expectations: the size check was only ever
~1% of total runtime. Core MARC parsing (`_read_intact_at` +
`parse_directory`, `marc_repair.py` ~line 818/447) is ~56% of total time
(38.6% self-time alone) -- the dominant cost by far, and it long predates
this session's work (corruption-recovery parsing: finds real `0x1E`
terminators rather than trusting the directory). All the repair passes
combined (mojibake fix, smart-character normalization, duplicate-field
handling, 010 dedupe, non-standard-field tally, assembly, etc.) are the
remaining ~43%. **Decided (2026-10-29): leave parsing alone for now** --
`_read_intact_at`/`parse_directory` are the most correctness-sensitive code
in the tool (handle corrupted directories, wrapped lengths) and a bigger
win there would need much more careful, higher-risk work than this fix.
Not investigated further: whether the "everything else" 43% has more
redundant-work patterns like the one just fixed.

### DONE -- split `marc_repair.py` into modules + `marc_repair_lib/` package (2026-10-29/30; merged to `main` at `69d6a5d`)

Merged by fast-forward and the branch `refactor/split-marc-repair` deleted
(local and remote). Verified on real EC2 data by the user after the final
commit. The log-header `Script version:` line was added at the end as one
non-move commit. Nothing here is pending except the optional items under
"Follow-ups". Pure moves only (no logic edits) except that last commit.

**Status (update this block as each phase finishes):**

| Phase | What | Status |
|---|---|---|
| 0 Recon | dependency map, split plan | DONE 2026-10-29 (findings below) |
| 1 Constants / shared types | header constants + record types (+ `LogEntry`) -> `marc_repair_common.py` | DONE 2026-10-29 |
| (added) core module | detection/reconstruct/streaming/assembly/QA -> `marc_repair_core.py` (needed for an acyclic import graph, see Design) | DONE 2026-10-29 |
| 3 Bib patching rules | -> `marc_repair_patching.py` | DONE 2026-10-29 |
| 4+5+6 Holdings, reporting/log, `run`/`build_parser`/`main` | -> `marc_repair_cli.py` (+ `check_holdings_records` moved up) | DONE 2026-10-29 |
| 7 Closeout | tests, flake8, installer, docs, before/after output comparison, commit, push | DONE 2026-10-29 (results below); real EC2 data check still TODO |
| QA split | QA checks + identifier helpers + duplicate-identifier check out of core -> `marc_repair_qa.py` (sits BELOW core: core's MARC-8 code uses `_record_lccn`/`_record_oclc`) | DONE 2026-10-29: core 3,721 -> 3,272, qa 464; 659 tests, flake8, 244-file output comparison identical |
| 2 Pure helpers | MARC-8 fixers/transcoder out of core -> `marc_repair_marc8.py` | DONE 2026-10-29: core 3,272 -> 1,635, marc8 1,648; same checks identical |
| 5 Reporting/log | log tables, `write_log`, `ProgressReporter` out of cli -> `marc_repair_report.py` | DONE 2026-10-29: cli 3,909 -> 2,873, report 1,063; same checks identical |
| 8 Package folder | modules moved into `marc_repair_lib/` (user approved 2026-10-29, 4th commit) | DONE 2026-10-29 (see Final layout) |

The split was generated in one mechanical pass, so phases 1/core/3/4-6 landed
together; each was marked DONE only after the full suite and the before/after
comparison passed.

**Result (2026-10-29):** `marc_repair.py` 10,774 -> 188 lines (docstring + facade).
New modules: common 249, core 3,721, patching 3,020, cli 3,905 lines. 659/659
tests pass; `flake8 --select=F,E9` clean (style count unchanged apart from a
few E501 in the new module docstrings). Before/after comparison: all `.mrc`,
`.mrk`, logs and stdout byte-identical across 21 runs once timestamps/timings
are normalised, with one expected difference: a fixture that crashes with an
uncaught `RepairError` both before and after now shows new module paths in the
traceback and `marc_repair_common.RepairError` instead of `RepairError`.
Tests retargeted (setup only): `conftest.py` and `test_profiles.py` patch
`marc_repair_cli` (`DEFAULT_PROFILE_DIR`, `run`); two bib tests patch
`detect_encoding` in both `marc_repair_core` and `marc_repair_cli`.
`install.sh` `FILES`, README file table and `docs/EC2_UPDATE.md` list the new
modules.

**Final layout (2026-10-29, after the four follow-up commits)** -- `marc_repair.py`
(188-line facade/entry point) + package `marc_repair_lib/`, layered low to high,
each module importing only earlier ones (relative imports, `from .qa import ...`):

| Module | Lines | Holds |
|---|---|---|
| `common` | 249 | constants, `RepairError`, record types, `LogEntry` |
| `qa` | 464 | QA checks, LCCN/OCLC identifier helpers, duplicate-identifier check |
| `core` | 1,635 | record detection, Mode 1/2 reconstruction, dispatcher, streaming, assembly |
| `marc8` | 1,648 | MARC-8 (ANSEL) fixers, suspect-escape finders, MARC-8 -> UTF-8 transcoder |
| `patching` | 3,024 | content patching rules, non-standard-field tally |
| `report` | 1,063 | log category tables, `write_log`, `ProgressReporter` |
| `cli` | 2,873 | holdings repair, profiles, `run`, `build_parser`, `main` |

`qa` sits below `core` because the MARC-8 code (now `marc8`) uses
`_record_lccn`/`_record_oclc`. Data files (`profiles/`, tag lists,
`working/b2_lexicon.json`) are still found relative to the repo root: the six
`__file__`-based paths gained one extra `dirname`. Tests: `conftest.py`,
`test_profiles.py`, `test_marc_repair_bib.py` import `marc_repair_lib.cli` /
`.core` under their old alias names so the patch targets are unchanged.
`install.sh` `FILES` lists `marc_repair_lib/*.py`; an existing install keeps
the old flat module files (harmless, deletable; noted in `docs/EC2_UPDATE.md`).
Each commit was verified by 659 tests, `flake8 --select=F,E9`, and a 244-file
byte comparison (17 tracked fixtures x plain/`--split-bib-holdings`/
`--repair-holdings`; `/tmp/cmp.sh DIR`, baseline `/tmp/base`) -- the only
difference is `marc_repair_lib.common.RepairError` in the one crashing
fixture's traceback. The harness is in `/tmp` (lost on WSL restart); it runs
each tracked fixture copied into DIR with `--no-profile --source-system other`
and normalises timestamps, durations and paths. An early harness run wrote
~370 generated files into `tests/fixtures/` (git-ignored); they were moved
aside, the suite re-run (659 pass), and deleted (2026-10-29). The older
`ub_holdings_*` files there are not from this work and were left alone.

**Real-data check done locally (2026-10-29):** `working/WTS_bibs_2026-10-01.out`
(402 MB, 263,595 bibs) with `--profile mark-bib --source-system sierra`:
all records written in 100.6 s, 0 not fixed. The same command on the
pre-refactor code (commit `45ed37b`, in a temporary worktree) produced a
byte-identical `.mrc` and non-standard-fields file; the logs differ only in
the output filename and one check (`fixed_marc8_b2_umlaut`) listed under "no
findings", most likely because the temporary worktree lacked the untracked
`working/b2_lexicon.json` (not tested directly). Outputs kept in `working/`:
`WTS_bibs_2026-10-01_libsplit.mrc`, `..._libsplit_log_20261030T001759Z.log`,
`..._non_standard_fields.txt`, `..._libsplit.run.stdout`.

**Closeout (2026-10-30):** the user updated the EC2 box with the installer from
the branch (including the version-line commit), ran a real file, and confirmed
all good; the branch was then fast-forwarded into `main` and deleted. Both
things the earlier checks could not cover -- `install.sh` fetching the
`marc_repair_lib/` files and writing `.marc_repair_install_info` -- are now
verified on EC2.

**Housekeeping still open (optional):**
- EC2 install dir may still hold the old flat `marc_repair_*.py` files (harmless,
  nothing imports them; see `docs/EC2_UPDATE.md`) -- delete when convenient.
- `/tmp/cmp.sh` + `/tmp/base` (before/after comparison harness) are lost when
  WSL restarts; the recipe is described under "Final layout" above if a future
  refactor needs it again.

**Recon findings (Phase 0)**
- File was 10,774 lines, ~196 top-level defs, ~134 module constants scattered
  through every section (only 7 in the header). No `global` statements. The
  `# ----` section banners mislead: the "Run profiles" banner is really
  `run()` (1,010 lines) + `build_parser()` (680 lines) + `main`; the "CLI"
  banner holds `repair_holdings_records`, `write_log`, `ProgressReporter`;
  "Content patching" is the 78-def bib-rules block.
- Layering is clean: common <- core <- patching <- cli. Only two real
  back-edges: `LogEntry` (a dataclass in the CLI section) is used by core and
  patching -> moved DOWN into common; `check_holdings_records` (core/streaming
  section) calls `write_log` -> moved UP into cli. Other reported back-edges
  were a local variable named `run`.
- Module-level code that must travel with its block: the for-loops/`del _cat`
  that fill `_DEDICATED_SECTIONS` (with the log code, cli).
- Data files are located via `__file__`; every new module is a sibling of
  them, so those paths are unchanged.

**Design**
- Why `core` is its own module: with only patching and cli extracted, they
  would have to `import marc_repair` while `marc_repair.py` re-exports them (a
  cycle), and running `python marc_repair.py` loads it as `__main__`, so the
  import would load a *second copy* (duplicate classes). So `marc_repair.py`
  is now a thin entry point/facade and all code is in sibling modules that
  never import it.
- `marc_repair.py` keeps the module docstring (HOW TO USE), imports `main`,
  re-exports every public and private name of the four modules (a loop over
  `vars()`), and keeps the `__main__` guard. `import marc_repair as m`,
  `python marc_repair.py`, the venv wrapper and the EC2 install all still work.
- Test consequence: `monkeypatch.setattr(m, "X", ...)` on the facade no longer
  reaches code in another module. Three tests patch names (`m.detect_encoding`
  x2, `m.run`); retarget them to the module that uses the name (`main` and
  `run` live in `marc_repair_cli`). Test-setup change only.
- `install.sh` `FILES` and the file lists in README / `docs/EC2_UPDATE.md` /
  this file must gain the four new modules, or an installed copy breaks.

**Safety net**
- Baseline before the refactor: 659 tests pass; `flake8 --select=F,E9` clean
  (the ~655 style warnings are pre-existing).
- Before/after output comparison: `/tmp/cmp.sh DIR` (WSL) runs the tool over 7
  fixtures x {plain, `--split-bib-holdings`, `--repair-holdings`} with
  `--no-profile --source-system other`, normalising timestamps; baseline output
  of the original code is in `/tmp/base` (regenerate from `main` if /tmp was
  cleared). Compare `out.mrc`, `out.mrk`, `stdout.txt`, logs byte for byte.
- Generation scripts (recon, dependency, split) were throwaway; the split is
  reproducible from the rules above (AST statement chunks, per-block import
  lists derived from pyflakes undefined-name reports).

**Estimates:** the full split was ~500-750k tokens over 7 phases; this "cheap
option" ~250-400k. Doing the rest later costs ~10-15% more than one pass.

**Follow-ups done (2026-10-29):** Phase 2 (MARC-8 helpers out of core), Phase 5
(reporting/log out of cli), the QA split, and the `marc_repair_lib/` folder --
four more pure-move commits on this branch. Possible further work: `cli` is
still 2,873 lines (`run` ~1,000, `build_parser` ~680, holdings repair ~600,
profiles ~180) and `patching` 3,024; both could be cut further the same way.

### DONE -- trim records over 99999 bytes instead of diverting them (2026-10-29, on `main`)

**Status: built, 616 tests pass, committed and pushed. Not yet run against a real corpus.** Code: `record_exceeds_max_length`,
`trim_oversized_record` (before `assemble_marc` in `marc_repair.py`), wired into
bib `main()` and `repair_holdings_records(trim_oversized_record_enabled=)`,
switch `--trim-oversized-record` / `--no-trim-oversized-record` (BooleanOptionalAction, default on), log category `trimmed_oversized_record`
(DATA LOSS). Fixtures `ks-toobig-trim` (mid-file, after `ks-oversized-ok`) and
`ks-toobig-notrimmable`; tests in `tests/test_oversized_record.py`; fixture
outputs and `docs/REPAIR_CATEGORIES.md` regenerated. The text below is the
original plan (kept for reference).

**Today:** a bib/holdings record whose assembled size is over 99999 bytes is
diverted to `_error.mrc` (log category `unfixable`) unless
`--allow-oversized-sentinel` keeps it with the leader sentinel `99999`
(`oversized_sentinel_fixed`). Both pipelines do this: bib in `main()`
(~line 10081) and holdings in `repair_holdings_records()` (~line 8600).
`assemble_marc()` (~line 1837) only *builds* the record; it never shrinks.
The existing fixture `ks-oversized-ok` (12 x 9000-byte 5xx) exercises the
divert path; its test must keep passing under `--no-trim-oversized-record`.

**Goal:** shrink such a record under the limit by removing whole fields,
log every removal, so it can go to the main output.

**1. Fixture** (`tests/fixtures/build_kitchen_sink.py`, `build_bib_records()`)
- New record `ks-toobig-trim`, inserted in the *middle* of the list (right
  after `ks-oversized-ok`, ~line 616), not appended.
- Contents: 001, 008, 245, a `999 ff $a` (must survive), a 590 (the run's
  `--ensure-field` target, same reason as `ks-oversized-ok`), and ~12 5xx
  fields of *different* sizes (e.g. 520 = 9500, 505 = 9000, 500 = 8000,
  504 = 3000, 586 = 200, ...), total ~110k, so removing the largest few is
  enough and the *removal order* is observable.
- Second small record `ks-toobig-notrimmable` (999 ff + non-5xx bulk only,
  e.g. many 650/700) to exercise the "5xx isn't enough" branch.
- Regenerate `kitchen_sink_bib.mrc`, `.log`, `_repaired.mrc`; update the
  id lists in `test_marc_repair_core.py` (`_GUARANTEE_IMPORTABLE_CASES`,
  ~line 907) and any record-count assertions.

**2. Detection** (test + log, independent of the fix)
- New helper `record_exceeds_max_length(parsed) -> int | None` (assembled
  size when over 99999, else None), used by both pipelines in place of the
  inline `len(assembled) > 99999` checks.
- `tests/test_oversized_record.py` (new): builds records in memory and
  asserts the helper flags exactly the over-limit ones (99999 ok, 100000 not).
- Fixture-level test: the default pipeline run on the kitchen sink logs
  `ks-toobig-trim` under the new category.

**3. Fix** -- new `trim_oversized_record(parsed, max_bytes=99999)` in
`marc_repair.py`, called just before assembly in both pipelines (after the
9999-byte per-field collapse/truncate and after `--ensure-field` and other
additions, so the measured size is what would actually be written):
1. Measure the assembled size; if <= 99999 do nothing.
2. Protected, never removed: leader, 001/003/005/008, 245, and any `999`
   with indicators `ff` (FOLIO's SRS/instance link; removing it breaks the
   record). A 999 with other indicators is NOT protected.
3. Pass A: remove 5xx fields largest first (encoded bytes incl. terminator),
   ties broken later-in-record first, re-measure after each removal, stop as
   soon as it fits. A linked 880 (`$6` pointing at the removed 5xx) goes
   with it so no orphan is left.
4. Pass B (only if all removable 5xx are gone and it still doesn't fit):
   remove the largest remaining non-protected fields, same rule.
5. If still too big (protected fields alone > 99999): leave untouched and
   fall back to today's behavior (divert to `_error`, `unfixable`).
6. Log category `trimmed_oversized_record` (DATA LOSS, FIXED/REQUIRES
   ATTENTION): one entry per record listing each removed field as
   `=TAG (N bytes) "first 40 chars..."` plus size before -> after. Add a
   `ParsedRecord.trimmed_oversized_record` list (like
   `truncated_oversized_fields`) and register the category in
   `docs/REPAIR_CATEGORIES.md` via `tools/generate_repair_categories_doc.py`
   (bib and holdings tables).
7. New flag `--no-trim-oversized-record` restores the divert/sentinel
   behavior; default is to trim. `--allow-oversized-sentinel` then only
   matters for records trimming couldn't fix.

**4. Tests** (`tests/test_oversized_record.py`)
- removes largest 5xx first, in order, stops once under limit (assert exact
  removed tags and final size <= 99999);
- `999 ff` survives even when it is the largest field; other 999 can go;
- Pass B only after 5xx are exhausted; unfixable fallback when protected
  fields alone are too big;
- log lists every removed field; nothing logged for a record that fits;
- holdings pipeline path; `--no-trim-oversized-record` restores diversion;
- update `TestGuaranteeImportable` expectations for `ks-oversized-ok` (now
  trimmed into the main output, not `error`) and add the new fixture ids.

**5. Verify:** full pytest, flake8 `--max-line-length=100`, regenerate the
kitchen-sink outputs, confirm `ks-toobig-trim` repaired size <= 99999 and its
999 ff is intact.

**As built (user's answers changed the plan):** protected set = 001/003/005/008/245
(only 9xx/5xx/6xx are ever candidates), linked 880 goes with its 5xx and 6xx,
default on, `ks-oversized-ok` kept as the divert witness (its tests pass
`--no-trim-oversized-record`). Removal order is **9xx (not 999 ff) -> 5xx
(+880) -> 6xx(+880)**, largest first in each group, tie -> later in record
first; there is no "Pass B" over other tags (7xx etc. never touched). If even
removing every candidate won't fit, the record is left unchanged and diverted
as `unfixable`. Note `assemble_marc` also refuses a record whose last field
*starts* past offset 99999, so the fixtures must keep the last field's start
below that.

### DONE -- `dedupe_010_fields` moves different LCCNs to `$z`; valid LCCN always wins `$a` (2026-10-26, uncommitted on `main`)

**Status: built and tested (607 pass), `docs/REPAIR_CATEGORIES.md` regenerated;
not yet committed.** `deduped_010_lccn` used to merge several 010s by keeping one
`$a` and discarding the others (the log still said "merged"). Now:

- Every non-surviving `$a` is moved to `$z` (after existing `$z/$b`, de-duplicated
  against them), so nothing is lost. Category label is NO DATA LOSS; entries
  read "kept $a..., moved $a... to $z (different LCCN, status unverified) -- all
  values retained". Whitespace-only merges are still collapsed into a count line;
  moved-value records are still listed in full. The category header carries a
  caveat: treating the other LCCNs as canceled/invalid (`$z`) is a guess and
  should be verified.
- Which value keeps `$a` (`_010_a_sort_key`): a **valid LCCN always beats
  anything else**, however new or big the other looks; among valid ones the
  newest year, then the highest serial. Validity (`_lccn_year_serial`,
  `is_valid_lccn`) follows https://www.loc.gov/marc/lccn_structure.html:
  - pre-2001: 0-3 letter prefix (lowercase, from the page's bibliographic +
    authority/classification list), 2-digit year, 6-digit serial, optional
    `/SUFFIX` (any uppercase letters accepted -- only a partial identifier list
    was available) and `//r74`-style revision. 2-digit year's century comes from
    the page's serial-number table (98/99/00).
  - 2001+: prefix of at most 2 letters, only authority/classification
    (`n nb nr no sh sj sp cf ct`) -- the page lists bibliographic prefixes for
    the old structure only; 4-digit year >= 2001, 6-digit serial, no suffix.
  - Strict: uppercase prefix and a stored hyphen are invalid. Stored values are
    never rewritten by the check (a `//r96` suffix is kept).
- Tests: `Test010ASortKey` (new) plus updated `TestDedupe010Fields`.
- GTU (`working/GTU_bibs.mrc`, 404,956 recs; 207,301 with a 010): only 9 records
  have more than one 010/`$a`. The four the user checked (b10542450, b12348879,
  b13132258, b13133056) merge as: 31022135 (z 02002135); 09002724 (z 02003919);
  27021481 (z AFX34000080 -- the only one where the choice depends on validity);
  29021407 (z 14003305).

### DROPPED (user, 2026-11-16: not doing the work) -- flag invalid 010 `$a` values on any record (2026-10-26)

The repair above only touches records with more than one `$a`. Under the strict
LC rules, **1,379 GTU records (0.67% of those with a 010)** carry at least one
010 `$a` that is not a valid LCCN, and nothing flags them. Breakdown:

| Count | Why invalid | Examples |
|---|---|---|
| 1,351 | right shape, prefix/suffix not allowed | `gb` 734, `cn` 403, `ce` 12, `miu` 8; bad revision suffix (`//r` with no year, `/rev`) ~140 |
| 11 | uppercase letters in prefix | `A54009040`, `Rc00000850` |
| 10 | wrong digit count | `525159`, `7978670` |
| 7 | not LCCN-shaped | `w231`, `5029559rev`, `ic`, `.40010711` |

About 1,140 of these are `gb` (British Library) and `cn` (Canadian) control
numbers that look like real national-library numbers but are not on LC's prefix
list. **Open question for the user:** treat those as invalid, or exempt them?
Idea if picked up: a new log category (INFORMATIONAL or FIXED/REQUIRES ATTENTION)
listing records with an invalid 010 `$a`, reusing `is_valid_lccn`; no data would
be changed. Not started.

### DONE -- move duplicate 100 -> 700 and clean duplicate 245 -> 246 (2026-10-26, uncommitted on `main`)

**Status: built, tested (567 pass), flake8 clean on the touched files; not yet
committed.** A second+ 100/245 used to be deleted by
`strip_duplicate_non_repeatable_fields`; now `move_duplicate_100_to_700` and
`move_duplicate_245_to_246` run just before it (default on; opt-out
`--no-move-duplicate-100-to-700` / `--no-move-duplicate-245-to-246`). Anything
that doesn't qualify still falls through to the old removal. One log category,
`moved_duplicate_to_added_entry` (FIXED/REQUIRES ATTENTION, always listed in
full, category label POSSIBLE DATA LOSS; each entry says NO/POSSIBLE).

- 100 -> 700: any extra 100 with a real `$a` that isn't an exact copy. `$6`
  dropped (flagged), trailing "(editor)"-style role moved to `$e`, indicator 1
  kept if 0/1/3 else guessed from a comma, indicator 2 blank; already-present
  700 -> just dropped.
- 245 -> 246 (`3 `): only when the extra has a real `$a`, no `$c` (a statement
  of responsibility means a separate title/volume), no `$6`, isn't an edition
  statement ("Abridged ed" -> 250), doesn't start with a stray "0 ", AND the
  first 245 has no `$l/$v/$t/$6` (first is itself a mistagged uniform title or
  series). Keeps `$a $b $f $g $h $i $n $p $5 $6 $8`; drops the rest, flagged.
- GTU (`working/GTU_bibs.mrc`, 404,956 recs): 24 instances in 20 records moved
  (14 x 100, 10 x 245); 12 extra 245s left for removal, 0 100s. Matches the
  pre-build estimate exactly.
- Tests: `TestMoveDuplicate100To700`, `TestMoveDuplicate245To246`,
  `TestMoveDuplicatePipeline`. Docs: README table row and
  `docs/REPAIR_CATEGORIES.md` (regenerated via the tool).

### DONE -- phase 2: the other duplicate 245s, duplicate 240s, duplicate 040s (2026-10-26, uncommitted on `main`)

**Status: built and tested (new test classes `TestMergeDuplicate040`,
`TestMoveDuplicate240To730`, `TestRecodeMisfiledDuplicate245`,
`TestMisfiledDuplicatePipeline`), docs regenerated; not yet committed.** All
default on; same flag style as above.

- `recode_misfiled_duplicate_245` (`--no-recode-misfiled-duplicate-245`), runs
  after the clean 245 -> 246 move. Per extra 245, first match wins:
  near-duplicate of the kept 245 (same non-empty `$b`+`$c`, or 40-char common
  prefix, or >= 0.8 similarity on ASCII letters/digits; a leaked leading "0 " is
  ignored) -> dropped, NO DATA LOSS; first 245 is a mistagged uniform title
  (`$l`) or series (`$v`) with no `$c` and the extra has `$a`+`$c` -> extra
  takes the first 245's place, first becomes 240 (730 if the record has a
  130/240) or 490 `0 ` (dropped if that series is already on the record);
  publication statement (`$a` ends ":", `$b`, year-only `$c`) -> 260; edition
  statement -> 250 (only if none, else dropped when identical); `$n/$p`-only or
  `$a`+own `$c` -> 740 `x2` (analytical; `$c` dropped and flagged unless it
  equals the first's).
- `move_duplicate_240_to_730` (`--no-move-duplicate-240-to-730`): extra 240 ->
  730 (indicator 1 = the 240's nonfiling count, only if it ends at a word
  boundary), or 246 `30` when its text is a part of the 245 title. Frequency
  statements ("two no. a year") are left for the generic removal.
- `merge_duplicate_040` (`--no-merge-duplicate-040`, category
  `merged_duplicate_040`): 040 IS Not Repeatable in MARC21, but the later ones
  were mostly a modifying agency's `$d` or the `$c` the first lacked, so they are
  merged (`$a $b $c $d $e` order; conflicting `$a`/`$c` -> `$d`; `$d` equal to
  `$a`/`$c` skipped). Mistagged 041s (`$h`, or `$a` of lowercase 3-letter language
  codes) become a 041 if the record has none; 040s holding a call number/ISBN
  are dropped (flagged). Exact copies still go through the generic removal.
- GTU (`working/GTU_bibs.mrc`): all 28 duplicate 040s merged (5 flagged POSSIBLE
  DATA LOSS: 3 non-agency drops, 2 demotions of `$a` to `$d`), every duplicate
  245/240 handled except `b11571408`.

### DONE -- 003 resolver for duplicate 003s (2026-10-26, on `main`: `e259f80`)

**Status: built, tested (599 pass), flake8 clean, committed and pushed.**
`_choose_kept_003` (in `_DUPLICATE_FIELD_RESOLVERS`) keeps the 003 that looks like
an organization code (letters/digits/hyphens, starts with a letter, a capital
preferred) over junk; falls back to the first. GTU: 11 records had a junk 003
(an OCLC-style number, `gsto`, a stray note) ahead of the real `OCoLC`, so the old
first-wins rule kept the junk. The removal count is unchanged (the junk is still the
one removed, logged POSSIBLE DATA LOSS although the OCLC number is already in each
record's 035); only which 003 survives changed. Tests: `TestChooseKept003`.
GTU non-exact duplicate-field removals are now 15 (was 83): 11 x 003, 2 x 008,
1 x 005, 1 x 240 (`b11571408`).

### OPEN (minor) -- leftovers after phase 2 (2026-10-26)
- `b11571408`: both 240s are really frequency statements ("three no. a year", "two no.
  a year from 1998") -> should be a 310/321 and the 240s dropped. Only one record in GTU; the
  second 240 is still removed by the generic pass.
- `b13582938` (ISBN in `$a`), `b13733989` and `b14152538` (call numbers in `$a`/`$b`)
  have their junk 040 dropped; the call number probably belongs in a 050 and the ISBN in a
  020. Not recoded.
- 740 `x2` for a further volume drops that title's own `$c` when it differs from the first
  245's (`b16436428`, `b13947904` vol. 2): flagged POSSIBLE DATA LOSS in the log.

### DONE -- trimmed log, `--log-zero` to restore zero-count headers (2026-10-26)

**Status: built, tested (545 pass), flake8 clean, committed and pushed (`d4bf4ed`).**
`write_log(include_zero=False)` drops header blocks with no findings and
lists them once at the end under `=== CHECKS PERFORMED WITH NO FINDINGS (N) ===`
(section: category -- first sentence of its description; only checks that
actually ran). `--log-zero` / `include_zero=True` restores the old output;
`--sample-log` always passes True. Existing tests that assert on zero-count
headers now pass `--log-zero`; `TestWriteLogTrimmed` covers the new default.
GTU (`working/GTU_bibs.mrc`): 41 categories = 19 in body + 22 in footer,
identical to the `--log-zero` set. The saving on GTU is small (3,701 -> 3,553
lines) because per-record entries, not empty headers, dominate it.

### DONE -- supplemental file listing every non-standard MARC field (2026-10-26, on `main`: `1fb4f6a`)

**Status: built, tested (540 pass), committed and pushed.** The log's
`non_standard_marc_fields` section still lists only the first 5 per tag
("and N more"); `<log name>_non_standard_fields.txt` (next to the log) lists
every occurrence in the same layout, grouped by tag, with no cut-off. Not
written when nothing is non-standard; its path is printed to stderr.

- `NonStandardFieldTally.check(parsed, record_idx, rec_id)` streams each
  occurrence to a `tempfile.TemporaryFile` (one line each, per-tag line
  offsets in `array("Q")`), so memory stays small on big files;
  `write_non_standard_supplement(path, tally)` builds the file from it and
  `tally.close()` releases the spool. Only the bib `main` path uses it.
- Tests: `TestNonStandardMarcFields` (supplement lists all 8 of 8; no file
  when nothing non-standard).

### DONE -- recode unambiguous 856-without-`$u` URLs in bibs (2026-10-26, on `main`)

**Status: built, tested (538 pass), committed and pushed.** Run against
`working/GTU_bibs.mrc` (the 0928 source file isn't on this machine): 14 of the
21 `bib_856_missing_u` records are recoded, 7 stay flagged.

- `recode_856_missing_u` (bib pipeline only, always on, no switch) runs just
  before `find_856_missing_u` in `main()`. Recodes to `$u`: (1) a lost `u` code
  -- `$a`/`$i` data `u http://...` or `$u http://...`, or `$a` "u" + `$h`
  "ttps://..." (shifted code); (2) exactly one `$a`/`$z` that is only an
  http(s) URL; (3) the same for a bare `www.` address, with `https://` added.
- Logged under `bib_856_missing_u` (fixed=True, same NEEDS REVIEW section) with
  the action in parens, e.g. `($a recoded to $u, https:// scheme added)`.
  Unfixed entries now end `(has no $u subfield)` and quote at most 40 chars.
- Left flagged: URL embedded in text (`.b13720995`, `.b14343034`) and no URL
  at all (`.b11054049`, `.b12232397`, `.b14101257`, `.b14898032`,
  `.b19606175`). Holdings `holdings_856_missing_u` is unchanged (detect-only).
- Not done: the section header still counts recoded + unfixed together
  ("21 record(s)"); no `--no-...` opt-out switch.
- Docs: row in `tools/generate_repair_categories_doc.py` (regenerated
  `docs/REPAIR_CATEGORIES.md`). Tests: `TestBib856MissingU` recode cases in
  `tests/test_marc_repair_bib.py`. flake8 still reports the pre-existing E501s.


### DONE -- recode title-only 7xx to 730 / 650 `$b` to `$a`; 40-char log previews (2026-10-26, on `main`)

**Status: built, tested (533 pass), committed and pushed.** Re-run against
the full GTU 2026-09-28 file: `field_removed_because_missing_a` fell from 122
to 8 instances.

- `recode_title_only_7xx_to_730`: a 700/710/711 with exactly one `$t` and no
  real `$a` (missing, empty or punctuation-only) becomes a 730: `$t` -> `$a`,
  other subfields kept if a 730 carries them (`_730_CODES`; no `$6`, `$b`,
  `$e`, `$q`...), ind1 = nonfiling count (leading The/An/A, only when 008/35-37
  is `eng`), ind2 = `2`. New 730s go after existing 730s, before the next
  higher tag. GTU: 113 instances in 20 records. Category
  `recoded_title_only_7xx_to_730` (NO DATA LOSS, FIXED/REQUIRES ATTENTION,
  header + count by default). Opt-out `--no-recode-title-only-7xx`.
- `recode_6xx_b_to_a`: 650/651/655 with no real `$a` whose first subfield is
  the only `$b` -> `$b` becomes `$a` (obsolete `$b` there). Not done for
  600/610/611 (`$b` is a real name part). GTU: 1 record. Category
  `recoded_6xx_b_to_a`, opt-out `--no-recode-6xx-b-to-a`.
- Both run in `main()` after `strip_null_identifiers`, before
  `strip_missing_required_a`. Bib pipeline only.
- Log previews: `_log_preview` / `_subfield_preview` cap quoted field text at
  40 characters + `...`; used by `strip_missing_required_a` (all tags, so also
  holdings) and the new recodes.
- Deliberately NOT done: 6xx `$t`-only -> 630 (the one GTU case, `.b14081994`,
  is three paper titles joined by `--`, not a subject). The 8 remaining GTU
  removals are junk or unrecoverable (`.b11178942`, `.b11568173` holdings
  statement in a 600, `.b14081994`, `$s93.00`, `$a***`, `650 $fMDP`, the
  `710 $b/$c/$k Thesis`, blank-`$a` 100) -- fix by hand in the source if wanted.
- Tests: `TestLogPreviewLength`, `TestRecodeTitleOnly7xxTo730`,
  `TestRecode6xxBToA`, `TestRecodePipeline` in `tests/test_marc_repair_bib.py`.
  Kitchen sink fixtures were not extended.

### DONE -- oversized fields are collapsed, then truncated, instead of dropped (2026-10-26, on `main`)

**Status: built, tested (513 pass), committed and pushed.** Not yet re-run
against the full GTU corpus -- only the isolated record
(`working/single_1456853630.mrc`, 001 `1456853630` / `.b1929265x`).

Supersedes the old `dropped_oversized_field` behavior (see
`docs/HANDOFF_HISTORY.md`): a field whose real, delimiter-bounded content is
over 9999 bytes (recovered by `parse_directory` from a wrapped directory
length) is now shrunk to fit in `_read_intact_at` via
`_shrink_oversized_content`, stopping as soon as it fits:
1. merge redundant `ESC(B` + same-set re-designations (lossless);
2. strip spurious `ESC b|p <digit> ESC s` pairs (drops a subscript/superscript
   digit -- a producer artifact), then merge again;
3. truncate (`_truncate_to_fit`) at the last ` --`, else last subfield
   delimiter, else a hard cut; never splits a multibyte char or ESC sequence,
   appends `ESC(B` if the kept text ends in a non-ASCII escape state.

Log categories: `collapsed_oversized_field_escapes` (new, POSSIBLE DATA LOSS,
FIXED/REQUIRES ATTENTION) and `truncated_oversized_field` (the renamed
`dropped_oversized_field`, DATA LOSS). `ParsedRecord` carries
`collapsed_oversized_fields` / `truncated_oversized_fields`.

b1929265x's 505: 10,033 -> 3,672 bytes by collapse alone (947 pairs removed),
record keeps all 42 fields. Tests: `tests/test_oversized_field.py`; kitchen
sink gained `ks-oversized-collapse` and `ks-oversized-truncate`
(`_wrapped_length_record` in `build_kitchen_sink.py` builds the wrapped
directory length). `kitchen_sink_bib.log` / `_repaired.mrc` were regenerated
from a plain default run, which also refreshed content that had gone stale.
Both categories are in `docs/REPAIR_CATEGORIES.md` (bib and holdings tables).
Open: run a full GTU re-run to confirm nothing else changes.

### DONE -- flake8 config (2026-11-16, see the top entry; text below is the old note)

No flake8 config exists, so default `flake8` (79 cols) reports ~487 E501 in
`marc_repair.py`; earlier sessions used `--max-line-length=100`. Ignoring E501,
`marc_repair.py`, `tests/` and `tools/generate_repair_categories_doc.py` are
clean; `tools/context_probe/` has 13 pre-existing issues (blank lines,
trailing whitespace). Optional: add a flake8 config (e.g. `max-line-length =
120`, exclude `venv*`/`.venv`/`working`) and clean up `context_probe`.

### DONE -- log detail text condensed / `=TAG` labels (2026-10-23, on `main`: `68bf938`, `04d91c0`, `f9993f0`)

**Status: built, tested (509 pass), committed and pushed.**

Goal: log details use the standard `=TAG` field label (as in
`=856  42$3... has no $u subfield`) and stop repeating boilerplate per line.
- `suspect_marc8_escape`: bullets are `=500: '<window>'` (merged tags:
  `=245, =830: '...'`), not `tag 500: ...`. The "(e.g. o, e, n, u)" hint is
  gone from each record line (now only in the category description), so the
  header reads `likely a miskeyed accented letter; verify against another
  source. LCCN: ... OCLC: ...`.
- `suspect_hex_encoded_marc8`: recoverable -> `=880 $a: recovered '<text>' (23
  groups, 2 layers); verify against source`; not recoverable -> `=880 $a:
  POSSIBLE DATA LOSS, doesn't decode: '<text>' (5 groups, 1 layer); context:
  ...`. The caveats (byte alignment, truncated/boundary-shifted) moved into the
  category description.
- `unfixed_non_numeric_tag`: `=ABC: not 3 numeric digits`.
- `non_standard_marc_fields`: entries start `=<tag> $a ...`.
  `_write_non_standard_blocks` groups by `detail[1:4]` to skip the `=`; any
  other code that slices these details by position must do the same.

Open (not done, only noticed): `added_field` still says `added missing 040
field` and the 880 linking detail says `880 linked to 245` (no `=`); a
whole-field `=856  42$3...` style (indicators + subfields) is not used by the
snippet-based escape/hex categories, which have no indicators to show. Other
categories keep their `=tag: ...` / `=tag  ind$...` forms. Not checked:
`tools/` report scripts that might parse these two detail strings.

### DONE (needs real-data confirmation) -- required record identifier check (`--source-system`), branch `guarantee-importable` (2026-10-23)

**Status: built, tested (509 pass), committed and pushed. Not yet seen to
reject a real record -- see "Open".**

What it is: a bib-only check, UNFIXABLE section but its own category
`record_identifier_required` (not the generic `unfixable`; log header
`=== UNFIXABLE: record_identifier_required ===`, DATA LOSS; `=UNFIXABLE` in
`.mrk`). `--source-system sierra` requires a 907 $a on every record with **no
fallback to 001**; `--source-system other` requires a 001. A failing record is
removed from the main output and written unchanged to `_error.mrc`. If
`--source-system` is not given it is asked for at a prompt; with stdin not a
tty the check is skipped with a stderr warning (so scripts/tests don't hang).

Code: `marc_repair.py` -- `SOURCE_SYSTEMS`, `missing_identifier_reason()`, an
`elif` after the `parsed.unresolved` branch in `main()`, prompt just before the
main loop. `record_identifier()` (log labels, duplicate detection) is unchanged
and still falls back 907 $a -> 001. Tests: `TestSourceSystemIdentifierCheck`
in `tests/test_marc_repair_bib.py`; about 50 existing synthetic records gained
a 001 so they are not diverted.

Not done: holdings pipeline (holdings link by 004, so left alone).

**Open:** the expected failure (loader error "907 $a is missing, although it is
required for Sierra/iii migrations", record 001 `1456853630`) was NOT
reproduced. `GTU_bibs.mrc` / `Downloads/Graduate_Theological_Union_instancesUnsuppressed_2026-09-28.mrc`
(same 527,497,619-byte file) has a 907 $a on all 404,956 records, and that
record has `907 $a .b1929265x` there. The pasted record (shorter leader,
garbled 505, no 907) comes from a different file/version -- need the
`..._repaired.mrc` or its source, to check whether 907 was lost in a run.

### DONE -- non-standard MARC field check (`non_standard_marc_fields`), branch `guarantee-importable` (2026-10-22)

**Status: built, tested (504 pass), committed (`6263d4b` list, `29c2ef7`
check). Nothing outstanding except what's under "Possible follow-ups".**

What it is: a report-only, on-by-default, bib-only check. Every field whose tag
is not in `standard_marc_fields.txt` is counted; the first **5 per tag** are
logged (`record N (.bNNN)<TAB>=<tag> $a first-20-chars...`, no indicators, no
byte offset), then `and N more <tag>`. Each tag gets its own block in numeric
order with its own counts, `[OBSOLETE]` if listed obsolete. 9XX and non-numeric
tags are never reported. Section `INFORMATIONAL`, category
`non_standard_marc_fields`.

Where things are:
- `standard_marc_fields.txt` (repo root, hand-editable, `[standard]` /
  `[obsolete]`, `TAG | TITLE`; unlisted = non-standard). Generated from
  https://www.loc.gov/marc/bibliographic/ecbdlist.html by
  `tools/build_standard_marc_fields.py [saved.html]` (WebFetch truncates the
  page -- download the HTML). Hand-added accepted tags live in that script's
  `LOCAL_STANDARD`, so regenerating keeps them (editing only the .txt will be
  overwritten on regeneration).
- Accepted local: 019 029 049 069 090 092 096 099 590 599 690 799; accepted
  though obsolete in MARC: 265 440. 009 is obsolete (008 is standard).
- Code: `marc_repair.py` -- `load_standard_marc_fields`, `field_preview`,
  `NonStandardFieldTally`, `_write_non_standard_blocks`, `write_log(...,
  non_standard_tally=)`; CLI `--no-check-non-standard-fields`,
  `--standard-marc-fields-file`. Excluded from `--sample-problems`.
- Tests: `tests/test_standard_marc_fields.py`,
  `tests/test_marc_repair_bib.py::TestNonStandardMarcFields`.
- Docs: README file table, `docs/REPAIR_CATEGORIES.md` (regenerate with
  `tools/generate_repair_categories_doc.py`), `install.sh` ships the list.

Still reported in sample data (user left them non-standard on purpose): 004,
691/696/697, 539, 012, 079, 350*, 859, 890, 002, 092-style oddities etc.
(`*` = obsolete). Counts before accepting 440/265/069/599: GTU 1,839
instances/50 tags, Bucknell 5,021/4 tags, WTS 18,853/19 tags, UBahamas
6,915/12 tags.

Possible follow-ups (none requested): a third `[ignore]`-style section for tags
counted but never listed; holdings-record equivalent (the list is bib-only).

### DONE -- import-safety defaults + `--guarantee-importable` (2026-10-19, merged to `main`: `4f41993`..`919747c`; branch deleted 2026-10-29)

**Status: implemented, tested, and empirically verified end-to-end against
live FOLIO Data Import. Already merged to `main` (confirmed 2026-10-29 --
the branch no longer existed locally or on origin; the `pre-guarantee-importable`
tag marks the point before this work landed, and all 6 commits are reachable
from `main`). This entry was previously stale, marking it OPEN after the
merge had already happened.**

**Background:** testing a FOLIO Data Import run of
`tests/fixtures/kitchen_sink_bib.mrc` through the UI (bisecting record-by-
record after the full file died with no job log at all) found the
culprit: `ks-oversized-ok`, a record over 99999 bytes using MARC21's
documented oversized-length leader sentinel (category
`oversized_sentinel_fixed`) -- spec-valid MARC21, but FOLIO Data Import
aborts the **entire batch** with no job log at all on a record like this,
rather than rejecting just that one record.

**What shipped (3 commits on this branch, in order):**
1. **`--guarantee-importable`** (initially opt-in): diverts the
   oversized-sentinel record to `_error.mrc` (logged as `unfixable`)
   instead of the main output. Also implies `--no-add-default-245`:
   diverts a missing-245 record to `_needs_review.mrc` (category
   `diverted_for_review`) instead of guessing a placeholder title.
   Threaded through both the bib pipeline (`main()`) and holdings
   (`repair_holdings_records()`). Along the way, fixed a real bug this
   exposed: a record that was BOTH missing 245 AND genuinely unfixable
   (e.g. a field over 9999 bytes -- `ks-oversized-bad`) was being
   misclassified into `_needs_review` instead of `_error`, because the
   missing-245 diversion ran before the real UNFIXABLE check and
   short-circuited past it. Fixed by trying `assemble_marc` before
   diverting for review, falling through to UNFIXABLE when it raises.
2. **Made the oversized-sentinel diversion the unconditional default**,
   no flag required. Root cause: a *plain default run* (no flags at all)
   of `kitchen_sink_bib_repaired.mrc` was imported into FOLIO and failed
   with no job log -- the exact same silent batch-kill as the original
   raw-file test, just from the "repaired" output this time. A file named
   `_repaired.mrc` has no business containing something that kills the
   whole import. Added `--allow-oversized-sentinel` (off by default) to
   opt back into the old behavior for an import target confirmed to
   handle the sentinel correctly. `--guarantee-importable`'s only
   remaining job is the missing-245 implication.
3. **Documented exactly what `--guarantee-importable` diverts**, in a new
   "Import-safety" section at the top of `docs/REPAIR_CATEGORIES.md`
   (generated from `tools/generate_repair_categories_doc.py`, not
   hand-edited).

**Empirically confirmed against live FOLIO** (bugfest, correct bib job
profile -- "Default - Create instance and SRS MARC Bib"), not inferred
from this tool's own "data loss" labels:
- The default-settings repaired output of `kitchen_sink_bib.mrc` (48
  records, oversized record already diverted) imported **100% cleanly --
  48/48 created, 0 errors, 0 no-action.**
- This includes every 010 (LCCN dedup/whitespace-strip) and 6xx/7xx
  (missing-`$a` field removal) record -- confirmed these do NOT need
  diverting once repaired; an earlier worry that they might was
  unfounded. `diverted_for_review` (missing 245) remains the only
  category `--guarantee-importable` diverts to `_needs_review.mrc`.
- Earlier raw-file (pre-repair) testing separately confirmed FOLIO also
  rejects (without killing the batch) a record missing 008, or carrying
  a non-numeric tag -- both already fixed unconditionally by
  marc_repair's own defaults (`added_default_008`, `fix_invalid_tags`),
  so neither needed any new handling.

Full suite (492 tests) and flake8 (`--max-line-length=100`) both clean
as of the last commit of this work.

**Where to pick this up:**
1. If a future FOLIO test ever turns up another category that genuinely
   needs diverting (same rigor as above: verify against a real job log,
   not by reading this tool's own DATA LOSS labels), add it where
   `diverted_for_review` is raised in `marc_repair.py`, extend
   `TestGuaranteeImportable._GUARANTEE_IMPORTABLE_CASES` in
   `tests/test_marc_repair_core.py` (one line), and update the
   "Import-safety" section in `tools/generate_repair_categories_doc.py`.

### OPEN -- API-driven FOLIO Data Import never completes a job (script unproven, don't move it to `tools/` yet) (2026-10-16)

**Status: unresolved, separate from the 010 fix recorded in docs/HANDOFF_HISTORY.md. Scripts live in
`working/folio_import_test/` (NOT yet moved to `tools/` -- that move is
blocked on this). Session being cleared; picking this back up fresh.**

**Goal:** a reusable script to drive a real FOLIO Data Import run from
the command line (upload a `.mrc` file, kick off the default "Create
instance and SRS MARC Bib" job profile, poll to completion, pull back
the per-record job log) -- so 010/880/etc. $a edge cases (and future
ones) can be verified against live FOLIO without a human clicking
through the UI each time.

**What actually works, confirmed:**
- Login against the Kong API gateway: `POST /authn/login` with
  `X-Okapi-Tenant: fs09000000`, body `{"username":"folio","password":"folio"}`
  -- returns 201 with an `okapiToken`/`x-okapi-token` header. The UI host
  (e.g. `https://bugfest-sunflower.int.aws.folio.org/`) is just the
  Stripes frontend (serves `index.html` for every path, including API
  paths -- a trap, see below); the actual API gateway is a separate
  `kong-` subdomain: `https://kong-bugfest-sunflower.int.aws.folio.org`
  and `https://kong-bugfest-trillium.int.aws.folio.org` (same tenant
  `fs09000000`, same `folio`/`folio` creds). This is a Eureka-platform
  tenant, not classic Okapi -- that's WHY the UI host silently returns
  200/HTML for every API call instead of a real 404, which burned a lot
  of time before the user supplied the Kong URL directly.
- `POST /data-import/uploadDefinitions` (create) and
  `POST /data-import/uploadDefinitions/{udId}/files/{fdId}` (upload the
  raw bytes, `Content-Type: application/octet-stream` -- must NOT also
  send FolioClient's default `application/json` header, or the upload
  endpoint 400s) -- both work, file status ends up `UPLOADED`.
- `POST /data-import/uploadDefinitions/{udId}/processFiles` with
  `{"uploadDefinition": <the uploaded definition>, "jobProfileInfo":
  {"id": "e34d7b92-9b83-11eb-a8b3-0242ac130003", "name": "Default -
  Create instance and SRS MARC Bib", "dataType": "MARC"}}` returns
  **204** (accepted) and a `jobExecutionId` does get created.

**What's actually broken:** every job execution created this way sits
at `status: NEW` / `uiStatus: INITIALIZATION`, `progress: {current: 0,
total: 100}` (sometimes `{current: 0, total: 0}` for the composite
parent) **forever** -- confirmed polling for 3+ minutes across many
separate attempts, on BOTH bugfest-sunflower and bugfest-trillium
(`fs09000000` on each). It never advances, never errors out, just
hangs.

**The key clue, not yet followed up on:** when the user instead
uploaded the same file (`all_variants_1.mrc`) through the actual Data
Import **UI** on trillium, it worked -- hrId 12417
(`f7789947-da97-48c3-b3de-76d9df002b86`) actually completed (status
`ERROR` only because one of the 6 test records was expected to fail;
the other 5 show `CREATED`/instance IDs in the job log). That happened
on the SAME tenant, SAME day, using the SAME job profile ID, after
every one of this script's own attempts had already stalled. So:

- This is NOT simply "the environment's Data Import pipeline is down" --
  the UI path demonstrably works. (The earlier write-up in this file
  speculated about a tenant-wide Kafka/pipeline outage based on the
  tenant's own same-day `QuickInstanceExport` jobs also being stuck at
  `NEW` -- that may be true for THAT export feature, but it's no longer
  good evidence of a general outage once the UI-driven Data Import job
  is known to have worked fine.)
- Something the UI does differently from this script's `processFiles`
  call is the likely cause -- not an environment-wide stall.

**Where to pick this up:**
1. Use a browser's network tab (or FOLIO's own request logging) to
   capture the EXACT sequence of requests the Data Import UI makes for
   upload -> process, on the same trillium tenant, and diff it against
   `working/folio_import_test/run_import.py`'s `processFiles` call.
   Candidates for what's missing/different: an extra field in the
   `uploadDefinition` payload, a different/additional header, a required
   follow-up call this script never makes (e.g. something that actually
   triggers the Kafka producer rather than just flipping a status row),
   or a timing issue (UI might poll/retry `processFiles` or wait on a
   websocket/SSE signal before considering the upload "ready").
2. Re-test the script's exact same `processFiles` payload against
   trillium now that a known-good UI job (12417) has run there --
   confirms whether the API path is simply always broken on these
   tenants regardless of payload, or genuinely payload/sequence
   dependent.
3. Scripts to resume from, all in `working/folio_import_test/`:
   `make_records.py` (builds the 6 test `.mrc` variants), `run_import.py`
   (upload + process + poll + job-log dump -- the one that stalls),
   `check_jobs.py` / `job_12417_detail.py` (list/inspect job executions
   and per-record job-log entries by hrId or jobExecutionId -- both
   confirmed working against `/metadata-provider/jobExecutions` and
   `/metadata-provider/jobLogEntries/{jobId}`), `fix_locale.py` (unrelated
   one-off: changed the shared `folio` test user's UI locale on trillium
   from `de-DE` to `en-US` via `PUT /settings/entries/{id}` on the
   `stripes-core.prefs.manage`/`localeSettings` entry -- done, not part
   of this issue).
4. Once `processFiles` is fixed (or its real constraint understood), THEN
   move the whole `folio_import_test/` directory into `tools/` (e.g.
   `tools/folio_data_import_test/`), dropping the throwaway `.venv`,
   generated `.mrc` files, and `.log`/`.json`/`.run.stdout` output -- per
   the user's original ask to keep this as a reusable tool, not scratch.

No commit yet for this HANDOFF entry itself (the 010 fix's own entry, now
in docs/HANDOFF_HISTORY.md, was already committed as part of `812c76a`;
this new section was added after that push).

**2026-10-16 follow-up, abandoned for now:** Re-ran `run_import.py`
against bugfest-trillium (tenant `fs09000000`) with the 6 test variant
files combined -- upload succeeded (`UPLOADED`), `processFiles` returned
204 with `jobExecutionId: 5d409200-53ba-48fe-a615-b3c5a25217e4`, but it
sat at `status: NEW`, `progress: {current: 0, total: 100}` for the full
3-minute/60-poll window, never advancing. A sunflower attempt was killed
by its own timeout before logging anything (stdout buffering), so it's
inconclusive on its own, but the user separately reported that the Data
Import **UI** itself wasn't visibly processing any records on sunflower,
and then also not on trillium. Unlike the original write-up above (where
a UI-driven job on trillium completed on the same day the script
stalled), this time neither tenant's UI appeared to be processing either
-- suggesting today's stall may be a genuine environment-side outage
rather than (or in addition to) the API-vs-UI payload discrepancy
originally suspected. Also confirmed: phpFolioClient (all copies under
`/home/marnold`, including the composer cache) has no data-import class
at all -- only `dataExport()`/`dataExportAll()` (mod-data-export, a
different API) and generic `putFile()`/`postFile()` upload helpers in
`FolioFileHandler.php` -- so there's no reference implementation there to
diff `run_import.py` against beyond the generic octet-stream upload
pattern, which already matches. Abandoning this thread for now; pick back
up with the network-tab capture plan in "Where to pick this up" above,
and/or re-check whether the environment's Data Import pipeline has
recovered before assuming the script itself is at fault.

## On/off switch registry (Oct 2026)
- `marc_repair_lib/switches.py` is the single registry: one `Switch` per repair/check (58), `--NAME` / `--no-NAME`
  sharing one dest/profile key, legacy `--no-*` spellings kept as aliases, and 10 `--group-NAME` / `--no-group-NAME`
  switches (precedence: default < profile < group < individual switch, any order).
- Existing dests were kept (e.g. `strip_empty_fields` is now `--remove-empty-fields`) so profiles still load.
- Gating: bib loop in `cli.py` uses `args.<dest>`; `repair_holdings_records` takes `switches=` and uses `on("<dest>")`.
  A switched-off check gets no log header (`inactive_categories`).
- Oversized-field collapse/truncate are parse-time (`core._shrink_oversized_content`); with both off the record is
  diverted as unfixable. `remove_incomplete_852` was folded into `split-multiple-852` (it only happens during a split).
- `--fix-852-b-suspect-content` (not `check-`) because it replaces content. Switch table in docs/REPAIR_CATEGORIES.md is
  generated from the registry. NEW CHECKS MUST GET A SWITCH (see the docstring in switches.py).
- Not exercised by a behavioural test (only parser-level): holdings leader/collapse/truncate/split-004, empty-field removal
  (unlogged), marc8 diacritic/corpus lookup, hex-encoded check.

## 880 missing $6 is now detect-only; holdings need a load test (2026-12-16)

- The 880-with-no-`$6` repair loaded fine WITHOUT removal in the FOLIO test, so it no longer removes. It is now
  `flagged_880_missing_6` (FLAGGED, NOT CHANGED, NO DATA LOSS, no unloadable label); `flag_880_missing_6` in
  `patching.py`; switch renamed `--remove-880-missing-6` -> `--check-880-missing-6` (default on). Older HANDOFF lines
  above that mention `removed_880_missing_6` / `strip_880_missing_6` describe the retired behavior.
- TODO: do MORE COMPREHENSIVE LOAD TESTING OF HOLDINGS RECORDS. Nothing in the holdings pipeline has been load
  tested: `field_removed_because_missing_a` (holdings caption fields, label unverified and deliberately left
  unlabeled for now), the 852/866-868 repairs, split/group holdings repairs, and whether the bib-side "unloadable"
  findings (missing `$a`, whitespace identifiers, etc.) have holdings equivalents. Build a one-defect-per-record
  holdings test file the way `loadability_tests/build_parts.py` does for bibs, load it in FOLIO, and set labels from
  the results.

## Repaired load-test files all load clean (2026-12-16)

- Loaded on bugfest (tenant fs09000000), default "Create instance and SRS MARC Bib" profile, from the tool's
  output (`--no-profile --source-system sierra`): part 1 repaired 191/191 created, part 2 repaired 384/384,
  part 3 repaired 392/392 -- 967 records, 0 errors, 0 discarded (jobs 32376, 32383, 32382). The one record the
  tool cannot repair (missing 907 $a, Sierra) is left out of part 1 on purpose and is untestable via plain Data Import.
- Files: `sample_files/folio_load_part{1,2,3}_repaired.mrc` (+ PDF logs); raw sources
  `folio_loadability_test.mrc`, `_part2.mrc`, `_part3.mrc`; `folio_loadability_all*.mrc` is the concatenation.
  All `*.mrc` are git-ignored; rebuild with `loadability_tests/build_parts.py`.
- A single 967-record load stalled twice at 22% / 12 records with `NullPointerException ... "mappingParameters" is
  null` (mod-source-record-manager) -- a bugfest server fault, not the data; the same 191-record file loaded clean
  at other times. Load in the three parts, one job at a time.
- Net: the `_CHECK_UNLOADABLE` labels, the `NAME_SUBFIELDS` rule, `removed_unusable_1xx_a` and the detect-only
  `flagged_880_missing_6` are all confirmed by load results. Nothing outstanding on bibs except the Sierra 907 $a
  check; next is the holdings load-test (see the TODO above).
- Reading the tenant: `FolioClient` is now in `.venv` (`pip install folioclient`);
  `/metadata-provider/jobExecutions` (sortBy `started_date,desc`) and `/metadata-provider/jobSummary/{id}` give
  per-job created/error counts, `/metadata-provider/jobLogEntries/{id}?errorsOnly=true` the error text.


## Hex-garbled / cut-off 880 log entries merged and made readable (2026-12-17)

- Prompted by the WTS_bibs_2026-12-15 log: `recovered_untranscodable_subfield` and `suspect_hex_encoded_marc8`
  reported the same damaged 880 subfields twice (115316 `.b11165406`, 120652 `.b11227394`).
- `suspect_hex_encoded_marc8` is now ONE entry per damaged subfield, named `=880 $a (paired with 246-02) in "Title"`
  (`field_label`/`_record_title` in `marc8.py`). Group/layer counts moved out of the log (`verbose=True` on
  `find_suspect_hex_encoded_marc8`, no CLI flag). Wording is plain: "stored in a garbled form; recovered '...';
  compare against an authoritative source (e.g. LoC)" -- replaces every "verify against source".
- A cut-off character inside a hex-flagged subfield no longer gets U+FFFD and no longer has its own entry
  (`HEX_DAMAGED_CUT_OFF`, category `cut_off_in_hex_field`, handled in `cli.py`): the converted text is kept as
  received and a note is appended to the hex entry (`HEX_CUT_OFF_NOTE`). If the hex check is off it falls back to
  `recovered_untranscodable_subfield`. Cut-offs with no hex runs are unchanged except the readable-tail/LoC wording.
- Follow-up fixes: every decoded hex run starts with a stray 0xA8 (was shown as `·`) -- stripped in
  `_clean_decoded_run`, which also drops trailing NULs/dangling escapes and restores the active `ESC $1` when a run
  starts inside CJK text (so `!Ct!5.!=u` now reads `杜古德 (Ian M. Duguid)`). `_hex_brace_decode_looks_recoverable`
  now requires the bytes to convert cleanly (no converter warning, no ESC/control/brace left) instead of accepting any
  decode containing an escape, so 505-09 of `.b11165406` is now POSSIBLE DATA LOSS. Known blemish: the raw preview of a
  non-recoverable run can show an added leading `ESC $1`. 1092 tests pass, flake8 clean (used `venv/`, no `.venv`).

## suspect_marc8_escape log entries reshaped like the hex ones (2026-12-17)

- One entry per damaged subfield, named `=245 $a in "Title"` (`field_label`), excerpt with every lost character as
  `[?]`, "text was lost at N places", plain hint ("an accented letter (e.g. ö, é, ñ) [and the letter right after it]
  were lost" / likely word / miskeyed apostrophe), then "compare against an authoritative source (e.g. LoC)". LCCN/OCLC
  end the line. Replaces the merged header+bullets layout and "verify against another source".
- Kept as a separate category from `suspect_hex_encoded_marc8` (different cause and data-loss label); not merged.
