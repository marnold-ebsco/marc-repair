"""Generate the loadability reports for a pair of runs (sunflower vs trillium).

Usage: .venv/bin/python loadability_tests/report.py <date> <sunflower_run_dir> <trillium_run_dir>
Writes reports/technical_report_<date>.md and reports/plain_language_report_<date>.md.
Input per run dir: results.tsv, metadata.json, raw/log_bundle_{raw,repaired}.json.
"""

from __future__ import annotations

import csv
import json
import os
import re
import sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DATE, RUN_A, RUN_B = sys.argv[1], sys.argv[2], sys.argv[3]
ENVS = (("sunflower", RUN_A), ("trillium", RUN_B))
OUT = os.path.join(HERE, "reports")
os.makedirs(OUT, exist_ok=True)

FILE_TITLES = {
    "1_core_fields_and_structure": "Core fields, identifiers and record structure",
    "2_contributors_1xx": "Main-entry contributors (100, 110, 111, 130)",
    "3_contributors_7xx": "Added-entry contributors (700, 710, 711, 720)",
    "4_titles_and_other_tags_no_a": "Titles (2xx) and every other tag without $a",
    "5_blank_and_punctuation_edge_cases": "Blank-character and punctuation edge cases",
}
# Jobs seen in the 2026-12-18 runs (parent job hrId).
JOBS = {
    "sunflower": {"1": 32446, "2": 32437, "3": 32440, "4": 32443, "5": 32449, "bundle": 32452, "repaired": 32455},
    "trillium": {"1": 13867, "2": 13870, "3": 13873, "4": 13876, "5": 13879, "bundle": 13882,
                 "repaired": 13885, "repaired_v2": 13891},
}


def load(run: str) -> dict[str, dict]:
    base = run if os.path.isabs(run) else os.path.join(HERE, run)
    path = os.path.join(base, "results.tsv")
    with open(path, encoding="utf-8") as fh:
        return {r["record_001"]: r for r in csv.DictReader(fh, delimiter="\t")}


RES = {env: load(run) for env, run in ENVS}
META = {env: json.load(open(os.path.join(HERE, run, "metadata.json"))) for env, run in ENVS}
IDS = list(RES["sunflower"])
BASE = RES["sunflower"]
FILES = sorted({r["file"] for r in BASE.values()})


def bundle_failures(env: str, kind: str) -> list[str]:
    """Record ids that failed in the bundle load (raw or repaired), in bundle order."""
    res = RES[env]
    ids = [r["record_001"] for r in sorted((r for r in res.values() if r["outcome"] == "FAILED"),
                                           key=lambda r: r["file"])]
    path = os.path.join(HERE, dict(ENVS)[env], "raw", f"log_bundle_{kind}.json")
    ents = sorted(json.load(open(path)), key=lambda e: int(e["sourceRecordOrder"]))
    bad = []
    for rid, e in zip(ids, ents):
        if e.get("error") or (e.get("relatedInstanceInfo") or {}).get("error"):
            bad.append(rid)
    return bad


def norm(c: str) -> str:
    c = re.sub(r"\[(contributors|identifiers)\[\d+\]", r"[\1[n]", c)
    return re.sub(r"(Failed to create MARC record in SRS).*", r"\1", c)


def tag_of(rid: str) -> str:
    m = re.match(r"lt\d?-(\d{3})", rid)
    return m.group(1) if m else "-"


def cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def table(head: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(head) + " |", "|" + "|".join("---" for _ in head) + "|"]
    out += ["| " + " | ".join(cell(str(c)) for c in r) + " |" for r in rows]
    return "\n".join(out) + "\n"


def n_failed(env: str, ids=None) -> int:
    return sum(1 for rid, r in RES[env].items() if r["outcome"] == "FAILED" and (ids is None or rid in ids))


NOLOG = [rid for rid in IDS if "NO LOG" in (RES["sunflower"][rid]["outcome"], RES["trillium"][rid]["outcome"])]
DIFF = [rid for rid in IDS if rid not in set(NOLOG)
        and RES["sunflower"][rid]["outcome"] != RES["trillium"][rid]["outcome"]]
SURPRISE_WORDS = re.compile(r"no \$a|empty|whitespace|blank|only|absent|missing|punct|tab|newline|null|dup|bad|short|"
                            r"zero|nbsp|ideographic|control|ws\b", re.I)
meta_s, meta_b = META["sunflower"], META["trillium"]


def versions_table() -> str:
    names = sorted(meta_s["modules"])
    return table(["module", "sunflower", "trillium"],
                 [[n, ", ".join(meta_s["modules"][n]), ", ".join(meta_b["modules"][n])] for n in names]
                 + [["data-import-processing-core (library in mod-source-record-manager)", "4.4.9", "5.0.0"]])


# ---------------------------------------------------------------- technical report
ENC = (
    'Encoding problems are the main suspects. In three loads of seven encoding test records, the record '
    'with a NUL character (0x00) inside a field was missing from the log every time. A record with an ESC'
    ' character (0x1b), one with invalid UTF-8 bytes, and one whose leader byte 9 disagrees with its '
    'actual bytes were each missing in two of three loads. Valid UTF-8 (an emoji, a combining accent) '
    'went missing in only one load each. Remove NUL and ESC characters, make sure the text is valid UTF-8'
    ' and make leader byte 9 match the encoding before loading.'
)

WARN = (
    'Some kinds of structurally damaged record can cause Data Import to lose its place and "eat" the '
    'import: the whole file may be rejected (job in `ERROR` with `FILE_PROCESSING_ERROR`, 0 records '
    'processed, no job log), or the job may finish but with a log that is missing entries for records '
    'that were not damaged. We have not traced which kinds of damage are responsible.'
)


def technical() -> str:
    L: list[str] = []
    a = L.append
    a(f"# FOLIO Data Import loadability test report - {DATE}\n")
    a(f"Environments: **bugfest-sunflower** and **bugfest-trillium** (tenant `fs09000000`). "
      f"Records tested: {len(IDS)} MARC bibliographic records, one defect each, loaded with the job profile "
      f"*Default - Create instance and SRS MARC Bib*, one job at a time. Run folders: "
      f"`{RUN_A}`, `{RUN_B}`.\n")
    a("## Contents\n")
    toc = ["1. [Summary](#1-summary)", "2. [What breaks Data Import, and why](#2-what-breaks-data-import-and-why)",
           "3. [Sunflower versus trillium](#3-sunflower-versus-trillium)",
           "4. [Defects that look fatal but load](#4-defects-that-look-fatal-but-load)",
           "5. [Changes since the last run](#5-changes-since-the-last-run)",
           "6. [Repair check: failing records re-loaded as delivered and repaired](#6-repair-check)",
           "7. [Environment and module versions](#7-environment-and-module-versions)",
           "8. [Appendices: every record, by file](#8-appendices-every-record-by-file)"]
    for i, f in enumerate(FILES):
        toc.append(f"    - [Appendix {chr(65 + i)}: {FILE_TITLES.get(f, f)}](#appendix-{chr(97 + i)})")
    L += [t for t in toc]
    a("")
    # 1
    a("## 1. Summary\n")
    rows = []
    for f in FILES:
        ids = [r for r, v in BASE.items() if v["file"] == f]
        rows.append([f, len(ids), n_failed("sunflower", set(ids)), n_failed("trillium", set(ids))])
    rows.append(["**total**", len(IDS), n_failed("sunflower"), n_failed("trillium")])
    a(table(["file", "records", "failed on sunflower", "failed on trillium"], rows))
    a(f"{len(DIFF)} records behave differently on the two tenants (section 3). "
      f"Every ordinary failure is an all-or-nothing failure of the single record: the rest of the file loads. "
      "**Exception:** " + WARN + " " + ENC + "\n")
    # 2
    a("## 2. What breaks Data Import, and why\n")
    a("Failure classes seen in the job logs (the error names an array slot, such as `contributors[0].name`, "
      "never the MARC tag):\n")
    cnt = {env: Counter(norm(r["error_class"]) for r in RES[env].values() if r["outcome"] == "FAILED") for env in RES}
    classes = sorted(set(cnt["sunflower"]) | set(cnt["trillium"]), key=lambda c: -cnt["sunflower"][c])
    a(table(["error", "sunflower", "trillium"], [[c, cnt["sunflower"][c], cnt["trillium"][c]] for c in classes]))
    a("What each class means for the MARC record:\n")
    a("- **`must not be null [contributors[0].name]`** - a contributor was mapped with no name. Caused by a 7xx "
      "(700/710/711/720) with no name text in any name-bearing subfield, or a 100/110/111 whose `$a` is whitespace "
      "or punctuation only with no name-bearing subfield. Blank means any character at or below U+0020 (space, "
      "tab, newline, control characters); no-break space, ideographic space and zero-width space are not blank. "
      "One trailing `.`, `,` or `\\` is stripped from a name before the empty check, so a sole `.`, `,` or `\\` "
      "fails (on trillium a sole `,` loads), while `..`, `.,`, `-`, `()`, digits and similar load.")
    a("- **`must not be null [identifiers[n].value]`** - an identifier whose `$a` is blank. Seen in 010, 019, 020, "
      "022, 024, 028 and 074 (not 035). A zero-length `$a` loads; a field with only `$z` loads; 020/024/028 "
      "carrying `$q/$c/$d/$b` alongside a blank `$a` load.")
    a("- **`Field 'title' is a required field`** - the record has no 245 field (a 245 with no `$a` loads).")
    a("- **`Field 'instanceTypeId' is a required field`** - the record has no 008.")
    a("- **`Failed to create MARC record in SRS`** - a non-numeric tag; this one fails in "
      "mod-source-record-storage, not in the instance mapping.\n")
    # 3
    a("## 3. Sunflower versus trillium\n")
    a("Everything else in the suite behaves the same on both releases. The differences:\n")
    a(table(["record", "defect", "sunflower", "trillium"],
            [[rid, BASE[rid]["defect"], BASE[rid]["outcome"], RES["trillium"][rid]["outcome"]] for rid in DIFF]))
    worse = [r for r in DIFF if RES["trillium"][r]["outcome"] == "FAILED"]
    better = [r for r in DIFF if RES["sunflower"][r]["outcome"] == "FAILED"]
    a(f"- **Worse on trillium ({len(worse)} records):** 100/110/111 with an absent or empty `$a` and only non-name "
      "subfields load on sunflower (the empty field is skipped, the instance has no contributor) and are discarded "
      "on trillium.")
    a(f"- **Better on trillium ({len(better)} records):** a name `$a` that is only a comma now loads.")
    a("- **Cause:** not the FOLIO release. The two tenants store different MARC-to-instance mapping rules: "
      "trillium's rules for 100/110/111 have no required `$a` and normalise names with `trim_period, trim`, which "
      "are the module defaults from before June 2023; sunflower's match the current defaults (section 7). "
      "FOLIO fixed this default in December 2023 (MODSOURMAN-1085). Write-up, evidence and a 10-record repro "
      "file: `loadability_tests/regressions/2026-12-18_contributor_name_mapping_rules/`.\n")    # 4
    a("## 4. Defects that look fatal but load\n")
    a("Records whose defect description suggests they should fail, but that loaded on both releases. "
      "Practitioners often assume these are the cause of a failed record; they are not.\n")
    by_file = defaultdict(list)
    for rid in IDS:
        r = BASE[rid]
        if (r["outcome"] == "loaded" and RES["trillium"][rid]["outcome"] == "loaded"
                and SURPRISE_WORDS.search(r["defect"]) and "control" not in rid):
            by_file[r["file"]].append(rid)
    for f in FILES:
        if by_file[f]:
            a(f"- **{FILE_TITLES.get(f, f)}**: {len(by_file[f])} records (listed in the appendix). Examples: "
              + "; ".join(f"`{x}` ({BASE[x]['defect']})" for x in by_file[f][:4]))
    a("")
    # 5
    a("## 5. Changes since the last run\n")
    a("This is the first run of the categorised suite, so there is no earlier suite run to compare with. Against "
      "the earlier single-file loads on sunflower (the 968-record load, part 4 and part 5, 2026-12-17/18) the "
      "results are identical: the same 222 records fail from the first three parts, and 51 + 58 from parts 4 and 5 "
      "(109 here, from a complete log). Future runs: compare `results.tsv` with the previous run for the same "
      "environment.\n")
    # 6
    a("## 6. Repair check\n")
    rows = []
    for env, _ in ENVS:
        raw_bad, rep_bad = bundle_failures(env, "raw"), bundle_failures(env, "repaired")
        n = n_failed(env)
        rows.append([env, n, f"job {JOBS[env]['bundle']}: {len(raw_bad)} fail",
                     f"job {JOBS[env]['repaired']}: {len(rep_bad)} fail"])
    a(table(["environment", "records that failed", "loaded as delivered", "loaded after repair"], rows))
    left = bundle_failures("trillium", "repaired")
    cc = Counter(tag_of(r) for r in left)
    a(f"After the first repair every failing record loads on sunflower. On trillium {len(left)} still failed "
      f"({', '.join(f'{v} x {k}' for k, v in sorted(cc.items()))}): the 100/110/111 difference above, plus "
      "junk-`$a` fields that become a field with no `$a` once the junk is removed.\n")
    v2 = bundle_failures("trillium", "repaired_v2")
    a("`marc_repair` then gained `--remove-1xx-without-name` (on by default), which removes a 100/110/111 with "
      "no usable name. The same trillium bundle repaired with it:\n")
    a(table(["environment", "loaded after repair (with the new rule)"],
            [["trillium", f"job {JOBS['trillium']['repaired_v2']}: {len(v2)} fail of {n_failed('trillium')}"]]))
    a("Every record that failed on either release now loads after repair on both. See "
      "`regressions/2026-12-18_contributor_name_mapping_rules/`.\n")
    # 7
    a("## 7. Environment and module versions\n")
    a(f"Collected {meta_s['collected']} from the tenant entitlements API.\n")
    a(versions_table())
    a("### Mapping rules versus the module defaults\n")
    a("The MARC-to-instance mapping rules are tenant data, not code: a tenant keeps the rules it was created or "
      "last refreshed with, so results depend on them. Compared with the default rules of the installed "
      "mod-source-record-manager version (`rules_diff.py`):\n")
    rrows = []
    for env, _ in ENVS:
        mv = META[env].get("mapping_rules_vs_default", {})
        diffs = mv.get("differences", [])
        name = [c for c in diffs if c["tag"] == "100" and c["target"] == "contributors.name"]
        if name:
            d0, t0 = name[0]["default"][0], name[0]["tenant"][0]
            rule = (f"requiredSubfield {d0['requiredSubfield']} -> {t0['requiredSubfield']}; "
                    f"normalisation {', '.join(d0['conditions'])} -> {', '.join(t0['conditions'])}")
        else:
            rule = "same as the default"
        rrows.append([env, mv.get("default_source", "?"), len(diffs),
                      ", ".join(sorted({c["tag"] for c in diffs})), rule])
    a(table(["tenant", "defaults compared", "differences", "tags that differ", "100 contributor-name rule"], rrows))
    a("Sunflower's differences are local additions (856, 907, 998); trillium's contributor, call-number "
      "(050/060/082/090) and 7xx rules are older than the current defaults.\n")
    a("Job ids (parent job hrId), in load order:\n")
    a(table(["step", "sunflower", "trillium"],
            [[k, JOBS["sunflower"][k], JOBS["trillium"][k]] for k in ("1", "2", "3", "4", "5", "bundle", "repaired")]))
    # 8
    a("## 8. Appendices: every record, by file\n")
    a("Failing records are shown in full. Records that loaded are one compact line each.\n")
    for i, f in enumerate(FILES):
        ids = [r for r, v in BASE.items() if v["file"] == f]
        a(f'<a id="appendix-{chr(97 + i)}"></a>\n')
        a(f"### Appendix {chr(65 + i)}: {FILE_TITLES.get(f, f)}\n")
        a(f"File `records/{f}.mrc`: {len(ids)} records, sunflower job {JOBS['sunflower'][f[0]]}, "
          f"trillium job {JOBS['trillium'][f[0]]}.\n")
        bad = [r for r in ids if "FAILED" in (BASE[r]["outcome"], RES["trillium"][r]["outcome"])]
        a(f"**Failing on at least one release ({len(bad)}):**\n")
        a(table(["record", "defect", "sunflower", "trillium"],
                [[r, BASE[r]["defect"], BASE[r]["error_class"] or "loaded",
                  RES["trillium"][r]["error_class"] or "loaded"] for r in bad]))
        ok = [r for r in ids if r not in set(bad)]
        a(f"**Loaded on both releases ({len(ok)}):**\n")
        for r in ok:
            a(f"- `{r}` - {BASE[r]['defect']}")
        a("")
    return "\n".join(L)


# ---------------------------------------------------------------- plain-language report
def plain() -> str:
    def slug(t: str) -> str:
        return re.sub(r"[^\w\s-]", "", t.lower()).replace(" ", "-")

    def quote(lines: list[str]) -> list[str]:
        out = []
        for ln in "\n".join(lines).split("\n"):
            out.append("> " + ln if ln.strip() else ">")
        return out

    def items(prefix: str, texts: list[str]) -> list[str]:
        return [f"- **{prefix}.{i}** {t}" for i, t in enumerate(texts, 1)]

    n_s, n_t = n_failed("sunflower"), n_failed("trillium")
    # (label, title, [(subsection title, body lines)]); numbered sections get lettered subsections (2C),
    # appendices get numbered ones (A3)
    secs: list[tuple[str, str, list[tuple[str, list[str]]]]] = []

    secs.append(("1", "How a record is rejected", [
        ("Where the failure shows", [
            "Data Import maps each MARC record to a FOLIO instance and then stores it. A record is rejected on its "
            "own; the other records in the file still load. The job log shows the failure on the record, and the "
            "message names a position in the instance (for example `contributors[0].name` or "
            "`identifiers[2].value`), **not the MARC tag**. Work back from the position to the field "
            "(section 3)."]),
        ("How common failures are", [
            f"Of the {len(IDS)} test records, {n_s} failed on Sunflower and {n_t} on Trillium. Almost everything "
            "that looks wrong in a MARC record loads anyway; the causes of failure are few."]),
        ("Damaged records can stop a whole import", [
            "**Warning.** " + WARN + " If a load shows far fewer log entries than records, or no log at all, "
            "look for damaged records (A5) before trusting the log. Load a file you suspect on its own.",
            "", "**Suspected causes.** " + ENC]),
    ]))

    secs.append(("2", "Field by field: what is required and what is safe", [
        ("Required for the record to load", [
            table(["field", "requirement", "if it is missing"], [
                ["245", "the field must exist", "rejected: `Field 'title' is a required field`"],
                ["008", "the field must exist", "rejected: `Field 'instanceTypeId' is a required field`"],
                ["every tag", "the tag must be three digits", "rejected: `Failed to create MARC record in SRS`"],
            ]),
            "These all load fine:", ""] + items("2A", [
                "A 245 with **no `$a`**: the field has only `$b`, or only `$c`.",
                "A 245 whose `$a` is **present but blank** (only spaces; see A1) or contains **only a period** "
                "(`.`).",
                "A 008 **shorter** than 40 characters (tested at 30 and 39), an empty or all-blank 008, and a "
                "008 **longer** than 40 characters (tested at 41 and 60).",
                "No 001, or two 001s.",
                "Duplicate 100, 245 or 008 fields.",
                "Wrong indicators.",
                "An invalid bibliographic level or record status in the leader.",
                "An invalid language code in 008 or 041."])),
        ("Identifier fields: 010, 019, 020, 022, 024, 028, 074", items("2B", [
            "**Fails:** a `$a` that is present but blank (A1). The log says `identifiers[n].value`.",
            "**Loads:** a `$a` that is present but zero-length (nothing in it at all).",
            "**Loads:** a `$a` that is missing altogether: the field has only `$z` (or, for 028, only `$b`).",
            "**Loads:** a blank `$a` in 020, 024 or 028 when the field also has `$q`, `$c`, `$d` or `$b`.",
            "**Loads:** a blank `$a` in **035** (035 never fails).",
            "Oddity: a 024 with a blank `$a` plus `$z` fails only when the first indicator is 1 or 2."])),
        ("Main entries: 100, 110, 111", items("2C", [
            "**Loads:** a real name in `$a`.",
            "**Loads:** a `$a` that is blank, empty or missing, **if** the field has another subfield that "
            "carries a name (see A4).",
            "**Fails:** a `$a` that contains only blank or punctuation (A1, A3) and the field has no "
            "name-bearing subfield.",
            "**Depends on the tenant:** a `$a` that is empty or missing altogether, and the field has only "
            "subfields that carry no name (A4). Sunflower loads the record (the empty field is dropped, so the "
            "instance simply has no contributor); **Trillium rejects the whole record**. The cause is the "
            "tenant's mapping rules (4B).",
            "130 (and 240, 242, 245, 246, 210, 222, 247) never fail, with or without `$a`."])),
        ("Added entries: 700, 710, 711, 720", items("2D", [
            "**Loads:** a real name in `$a`, or no usable `$a` but at least one name-bearing subfield (A4).",
            "**Fails:** no usable name text anywhere: the field has no `$a`, or a blank one, and only "
            "subfields that carry no name (A4). 720 has no name-bearing subfield other than `$a`. The log says "
            "`contributors[n].name`."])),
        ("Everything else", [
            "A missing, empty or blank `$a` loads in every other standard tag from 010 to 899 that was tested "
            "(including 6xx, 730/740/75x, 8xx), and an 880 with no `$6` or an 856 with no `$u` also loads."]),
    ]))

    secs.append(("3", "Checklist: a record did not load", [
        ("Match the log message to the cause", [
            table(["ref", "the log says", "what to look for in the record"], [
                ["3A.1", "`must not be null [contributors[n].name]`",
                 "a 7xx with no usable name text (see 2D); a 100/110/111 with a blank or punctuation-only `$a` "
                 "and no name-bearing subfield (A4); on Trillium also a 100/110/111 with no or an empty `$a` "
                 "and no name-bearing subfield. `n` is the position among the mapped contributors, not the "
                 "field order in the record."],
                ["3A.2", "`must not be null [identifiers[n].value]`",
                 "an identifier field (010, 019, 020, 022, 024, 028, 074) with a blank `$a` (A1). `n` counts "
                 "mapped identifiers (including the 001 and 035)."],
                ["3A.3", "`Field 'title' is a required field`", "no 245 field."],
                ["3A.4", "`Field 'instanceTypeId' is a required field`", "no 008 field."],
                ["3A.5", "`Failed to create MARC record in SRS`", "a field tag that is not three digits."],
                ["3A.6", "job stalls at NEW / INITIALIZATION, or the file has a record over 99,999 bytes",
                 "an oversized or otherwise damaged record (A5) can abort the whole batch; remove it and reload. "
                 "Several imports running at once can also stall; load one job at a time."],
            ])]),
        ("What does not cause a record to fail", [
            "Wrong indicators, short 008, bad leader values, language codes, duplicate 245/100/008, missing 001, "
            "and the other cases listed as loading fine in section 2."]),
    ]))

    secs.append(("4", "Differences between Sunflower and Trillium", [
        ("What differs", [
            f"{len(DIFF)} of the {len(IDS)} test records behave differently on the two test tenants:",
            ""] + items("4A", [
                f"**Worse on Trillium ({sum(1 for r in DIFF if RES['trillium'][r]['outcome'] == 'FAILED')} "
                "records):** a 100/110/111 with a missing or empty `$a` and only "
                "subfields that carry no name (A4). Sunflower loaded the record without a contributor; Trillium "
                "rejects the whole record.",
                f"**Better on Trillium ({sum(1 for r in DIFF if RES['sunflower'][r]['outcome'] == 'FAILED')} "
                "records):** a name `$a` that is only a comma loads.",
                "Everything else tested behaves the same, except that "
                f"{len(NOLOG)} encoding records have no job-log entry on at least one tenant (1C) and are left "
                "out of this comparison."])),
        ("Why", [
            "**The cause is the tenant's mapping rules, not the FOLIO release.** The rules that turn a MARC "
            "record into an instance are stored in each tenant, so a tenant created or last refreshed under an "
            "older release keeps the older rules after an upgrade. Trillium's test tenant stores rules from "
            "before June 2023, in which the 100/110/111 name has no required `$a` and trailing punctuation is "
            "trimmed differently; Sunflower's match the current defaults, which skip a name field with no `$a`. "
            "FOLIO changed the default in December 2023 (MODSOURMAN-1085). To check your own tenant, read "
            "`GET /mapping-rules/marc-bib`, tag 100, the entity whose target is `contributors.name`: "
            "`requiredSubfield` should be `[\"a\"]`."]),
    ]))

    secs.append(("Appendix A", "Definitions", [
        ("Blank", [
            "\"Blank\" means there are no readable characters: only spaces, tabs, line breaks, or invisible "
            "formatting marks (in any number)."]),
        ("Looks blank but is not", [
            "These are treated as real text, so a field containing only them loads: a no-break space, a wide "
            "(ideographic) space as used in Chinese, Japanese and Korean text, a zero-width space, and the "
            "delete (DEL) control character."]),
        ("Punctuation in names", [
            "In a **name**, one final period, comma or backslash is ignored before the check. A name that is only "
            "a period, comma or backslash therefore fails (a lone comma loads on Trillium). A name made of "
            "several punctuation marks or symbols loads (for example `..`, `.,`, `-`, `()`, `; : / = +`), as "
            "does a name made only of digits."]),
        ("Name-bearing subfields", [
            "A subfield is **name-bearing** if FOLIO treats its text as part of a name. A field with a blank, "
            "empty or missing `$a` still loads if it has at least one name-bearing subfield.",
            "",
            table(["field", "name-bearing subfields (besides `$a`)", "subfields that carry no name"], [
                ["100, 110", "any other subfield", "`$e` `$0` `$4`"],
                ["111", "any other subfield", "`$e` `$j` `$q` `$0` `$4`"],
                ["700", "`$b` `$c` `$d` `$f` `$g` `$j` `$k` `$l` `$n` `$p` `$q` `$t` `$u`",
                 "`$e` `$m` `$o` `$r` `$s` `$x` `$0` `$4`, and `$h` `$i` `$1` `$2` `$3` `$5` `$6` `$7` `$8`"],
                ["710", "`$b` `$c` `$d` `$f` `$g` `$k` `$l` `$n` `$p` `$t` `$u`",
                 "`$e` `$m` `$o` `$r` `$s` `$x` `$0` `$4`, and `$h` `$i` `$1` `$2` `$3` `$5` `$6` `$7` `$8`"],
                ["711", "`$c` `$d` `$f` `$g` `$k` `$l` `$n` `$p` `$t` `$u`",
                 "`$e` `$j` `$q` `$s` `$x` `$0` `$4`, and `$h` `$i` `$1` `$2` `$3` `$5` `$6` `$7` `$8`"],
                ["720", "none", "everything except `$a`"],
            ])]),
        ("Malformed record", [
            "A record is **malformed** when its internal structure is damaged so that it cannot be read as MARC at "
            "all: for example, a length in the leader that does not match the record, a directory that does not "
            "match the fields, or a missing record terminator. Damage of this kind can make Data Import reject the "
            "whole file or lose log entries for other records (see 1C)."]),
    ]))

    secs.append(("Appendix B", "Limits of this testing", [
        ("Scope", items("B1", [
            "Bibliographic records only; holdings and items were not tested.",
            "The default Create instance and SRS MARC Bib profile; custom field mapping profiles can change what "
            "is required.",
            "Results depend on the tenant's MARC-to-instance mapping rules (4B), which differ between the two "
            "test tenants. Check your own tenant's rules before relying on a single result.",
            "Two test releases on one shared test system. Results can change with a FOLIO upgrade; the suite is "
            "re-run after major releases.",
            "A 008 longer than 40 characters was tested only at 41 and 60 characters."])),
        ("Malformed records", [
            "Malformed records (A5) will not import, and certain kinds can cause Data Import to reject the whole "
            "file or to drop log entries for good records around them. We did not have the time to trace which "
            "kinds of damage are responsible, so treat any damaged record as able to take its file down with it: "
            "fix or remove it before loading."]),
    ]))

    def sublabel(lab: str, j: int) -> str:
        return f"{lab}{chr(65 + j)}" if lab.isdigit() else f"{lab[-1]}{j + 1}"

    out: list[str] = []
    a = out.append
    a("# Why MARC records fail FOLIO Data Import: a practical guide\n")
    a(f"Based on {len(IDS)} test records loaded into FOLIO bugfest tenants on {DATE}: "
      f"**Sunflower** (mod-source-record-manager {meta_s['modules']['mod-source-record-manager'][0]}) and "
      f"**Trillium** (mod-source-record-manager {meta_b['modules']['mod-source-record-manager'][0]}). "
      "Each test record was valid except for one defect, so every result points at exactly one cause. "
      "The job profile was *Default - Create instance and SRS MARC Bib*.\n")
    a("Every section is numbered and every subsection lettered, so any point can be cited by reference: "
      "\"see 2C\" means section 2, subsection C; \"2C.3\" means the third point in it. Terms such as \"blank\" "
      "and \"name-bearing subfield\" are defined in Appendix A (A1, A4) and referred to from the text.\n")
    a("## Contents\n")
    for lab, title, subs in secs:
        head = f"{lab}. {title}"
        a(f"- [{head}](#{slug(head)})")
        for j, (st, _) in enumerate(subs):
            sh = f"{sublabel(lab, j)}. {st}"
            a(f"    - [{sh}](#{slug(sh)})")
    a("")
    for lab, title, subs in secs:
        a(f"## {lab}. {title}\n")
        for j, (st, body) in enumerate(subs):
            a(f"### {sublabel(lab, j)}. {st}\n")
            out.extend(quote(body))
            a("")
    return "\n".join(out)


for name, fn in (("technical_report", technical), ("plain_language_report", plain)):
    try:
        text = fn()
    except FileNotFoundError as exc:  # e.g. no repair-bundle logs for this run: keep the existing report
        print(f"skipped {name}: {exc.filename} not found (existing report kept)")
        continue
    path = os.path.join(OUT, f"{name}_{DATE}.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(path, len(text.splitlines()), "lines")
    if name == "plain_language_report":
        import md_to_pdf
        md_to_pdf.convert(path, path[:-3] + ".pdf")
        print(path[:-3] + ".pdf")
