#!/usr/bin/env python3
"""Split Sierra "merged" check-in records into holdings and bib records.

Some Sierra check-in exports put the bibliographic record and the holdings
(check-in, "c") record into ONE MARC record: the leader says holdings (06 = y),
yet the record carries the whole bib description (245, 5xx, 650, ...) and
repeats 001, 003, 004, 005 and 008 -- one of each for the bib and one for the
holdings. marc_repair's own --split-bib-holdings splits on the leader and
cannot handle that, so this separate tool does.

    split_merged_checkins.py INPUT.mrc [--existing-bibs BIBS.mrc ...] [-o DIR]

From a terminal it asks for the bib file(s) already loaded and for the output folder (default:
the folder the input is in) unless they were given; --no-prompt turns that off. marc_repair
notices merged records itself and offers to run this tool, then repair both outputs.

Writes next to the input (or into DIR):
    INPUT_holdings.mrc       every check-in as a holdings record
    INPUT_bibs.mrc           the rebuilt bib records (one per distinct bib; with
                             --existing-bibs only the bibs NOT already in those
                             files)
    INPUT_split_report.txt   counts, notes and the list of missing bibs

How each field is routed:
    LDR   bib: 06 -> a, 07 -> s;  holdings: unchanged (y)
    001   bib: the one that is not .c########;  holdings: the .c######## one
          (the numeric id right after it is dropped)
    003   bib: the non-blank one;  holdings: none (the blank one is dropped)
    004   holdings only, rewritten to the bib's bare 907 $a number
          (.b18462133 -> 1846213: no .b, no check digit); a second, numeric 004
          is dropped; bib: none
    005   bib: the one with a fraction (.0);  holdings: the one without
    007   holdings; also bib when the bib's 008/23 is a or o (non-print bib)
    008   holdings: the one with a holdings layout (008/06 receipt status,
          008/07 method);  bib: the other
    852-855, 863-868   holdings;  856   both
    everything else (descriptive fields, 907, 998, 9xx)   bib; the bib's
          907 $a is rewritten to the same bare number
The record bytes are never re-encoded: text is read and written as Latin-1,
one character per byte, so MARC-8 stays MARC-8. Run the two outputs through
marc_repair afterwards (--profile mark-bib / mark-holdings).
"""
from __future__ import annotations

import argparse
import os
import re
import sys

RT = "\x1d"
FT = "\x1e"
SF = "\x1f"

HOLDINGS_ONLY_TAGS = frozenset(
    {"852", "853", "854", "855", "863", "864", "865", "866", "867", "868"}
)
BOTH_TAGS = frozenset({"856"})
#: 008/06 and 008/07 of a holdings 008 (receipt status, acquisition method)
HOLDINGS_008_STATUS = frozenset("012345u|")
HOLDINGS_008_METHOD = frozenset("cdefghmnpquz|")
#: 008/23 (form of item) values that make the BIB itself non-print
NON_PRINT_FORMS = frozenset("ao")

_SIERRA_B_RE = re.compile(r"^\.b(\d{7})[\dxX]$")
_HOLDINGS_001_RE = re.compile(r"^\.c\d+")
_FRACTION_005_RE = re.compile(r"\.\d$")


def iter_raw_records(path: str):
    """Yield each record of an ISO 2709 file as a Latin-1 string (no terminator)."""
    with open(path, "rb") as fh:
        buf = b""
        while True:
            chunk = fh.read(1 << 24)
            if not chunk:
                break
            buf += chunk
            *records, buf = buf.split(b"\x1d")
            for rec in records:
                if rec.strip(b"\r\n \x00"):
                    yield rec.decode("latin-1")
        if buf.strip(b"\r\n \x00"):
            yield buf.decode("latin-1")


def parse_record(text: str):
    """(leader, [(tag, value)]) or None when the directory can't be read."""
    try:
        base = int(text[12:17])
        directory = text[24:base - 1]
        fields = []
        for i in range(0, len(directory), 12):
            entry = directory[i:i + 12]
            tag, length, start = entry[:3], int(entry[3:7]), int(entry[7:12])
            fields.append((tag, text[base + start:base + start + length - 1]))
        return text[:24], fields
    except (ValueError, IndexError):
        return None


def build_record(leader: str, fields: list[tuple[str, str]]) -> bytes:
    """Assemble an ISO 2709 record (fields ordered by tag, original order kept per tag)."""
    ordered = sorted(fields, key=lambda f: f[0])
    directory = ""
    body = ""
    for tag, value in ordered:
        data = value + FT
        directory += f"{tag}{len(data):04d}{len(body):05d}"
        body += data
    base = 24 + len(directory) + 1
    total = base + len(body) + 1
    if total > 99999:
        raise ValueError(f"record would be {total} bytes, over the 99999 limit")
    new_leader = f"{total:05d}{leader[5:12]}{base:05d}{leader[17:24]}"
    return (new_leader + directory + FT + body + RT).encode("latin-1")


def looks_merged(leader: str, tags: list[str]) -> bool:
    """A holdings-type record (leader/06 u v x y) that also carries a bib description (245)
    and more than one 008 -- the signature of a bib and a check-in record merged into one."""
    return (len(leader) > 6 and leader[6] in "uvxy" and "245" in tags and "852" in tags
            and tags.count("008") >= 2)


def scan_file(path: str, limit: int = 500) -> tuple[int, int]:
    """(holdings-type records looked at, how many of them look merged) in the first `limit`
    records of `path`."""
    looked = merged = 0
    for n, text in enumerate(iter_raw_records(path)):
        if n >= limit:
            break
        parsed = parse_record(text)
        if not parsed or parsed[0][6:7] not in ("u", "v", "x", "y"):
            continue
        looked += 1
        if looks_merged(parsed[0], [t for t, _ in parsed[1]]):
            merged += 1
    return looked, merged


def is_control(tag: str) -> bool:
    return tag < "010"


def looks_like_holdings_008(value: str) -> bool:
    return len(value) >= 8 and value[6] in HOLDINGS_008_STATUS and value[7] in HOLDINGS_008_METHOD


def bare_number(value: str) -> str | None:
    """'.b18462133' -> '1846213' (no .b, no check digit), else None."""
    m = _SIERRA_B_RE.match(value.strip())
    return m.group(1) if m else None


def subfield_a(value: str) -> str:
    """First $a of a data field's value (indicators + subfields), or ''."""
    for part in value.split(SF)[1:]:
        if part[:1] == "a":
            return part[1:]
    return ""


class Split:
    """The two halves of one merged record, plus anything worth reporting."""

    def __init__(self):
        self.key: str | None = None
        self.holdings_leader = ""
        self.bib_leader = ""
        self.holdings: list[tuple[str, str]] = []
        self.bib: list[tuple[str, str]] = []
        self.notes: list[str] = []


def split_record(leader: str, fields: list[tuple[str, str]]) -> Split:
    out = Split()
    out.holdings_leader = leader
    out.bib_leader = leader[:6] + "a" + "s" + leader[8:]
    vals = lambda tag: [v for t, v in fields if t == tag]  # noqa: E731

    # --- 004: the link to the bib, and the bare number everything keys on
    f004 = vals("004")
    keyed = [(v, bare_number(v)) for v in f004 if bare_number(v)]
    if keyed:
        out.key = keyed[0][1]
        out.holdings.append(("004", out.key))
    else:
        out.notes.append("no 004 of the form .b#######c; the first 004 was kept as is")
        if f004:
            out.holdings.append(("004", f004[0]))

    # --- 001: .c######## (and the numeric id right after it) are holdings
    f001 = vals("001")
    bib_001: list[str] = []
    i = 0
    while i < len(f001):
        v = f001[i]
        if _HOLDINGS_001_RE.match(v):
            out.holdings.append(("001", v))
            if i + 1 < len(f001) and f001[i + 1].strip().isdigit():
                i += 1      # the holdings' numeric id: dropped
        else:
            bib_001.append(v)
        i += 1
    if not any(t == "001" for t, _ in out.holdings):
        out.notes.append("no .c######## 001 for the holdings")
    if bib_001:
        out.bib.append(("001", bib_001[0]))
    else:
        out.notes.append("no bib 001 found")

    # --- 003 / 005 / 008
    for v in vals("003"):
        if v.strip():
            out.bib.append(("003", v))
            break
    for v in vals("005"):
        target = out.bib if _FRACTION_005_RE.search(v) else out.holdings
        if not any(t == "005" for t, _ in target):
            target.append(("005", v))
    f008 = vals("008")
    h008 = [v for v in f008 if looks_like_holdings_008(v)]
    b008 = [v for v in f008 if not looks_like_holdings_008(v)]
    if len(h008) == 1:
        out.holdings.append(("008", h008[0]))
    else:
        out.notes.append(f"{len(h008)} holdings-layout 008(s); none written to the holdings")
    if b008:
        out.bib.append(("008", b008[0]))
    else:
        out.notes.append("no bib 008")

    # --- 007: holdings; the bib too when the bib itself is non-print
    bib_form = (b008[0][23:24] if b008 else "")
    for v in vals("007"):
        out.holdings.append(("007", v))
        if bib_form in NON_PRINT_FORMS:
            out.bib.append(("007", v))

    # --- everything else
    handled = {"001", "003", "004", "005", "007", "008"}
    for tag, value in fields:
        if tag in handled:
            continue
        if tag in HOLDINGS_ONLY_TAGS:
            out.holdings.append((tag, value))
        elif tag in BOTH_TAGS:
            out.holdings.append((tag, value))
            out.bib.append((tag, value))
        elif tag == "907" and out.key:
            out.bib.append((tag, _bare_907(value, out.key)))
        else:
            out.bib.append((tag, value))
    return out


def _bare_907(value: str, key: str) -> str:
    """Rewrite the first 907 $a (.b#######c) to the bare 7-digit number."""
    parts = value.split(SF)
    for n, part in enumerate(parts[1:], start=1):
        if part[:1] == "a":
            if bare_number(part[1:]):
                parts[n] = "a" + key
            break
    return SF.join(parts)


def read_existing_keys(paths: list[str]) -> set[str]:
    keys: set[str] = set()
    for path in paths:
        for text in iter_raw_records(path):
            parsed = parse_record(text)
            if not parsed:
                continue
            for tag, value in parsed[1]:
                if tag == "907":
                    a = subfield_a(value).strip()
                    if a:
                        keys.add(a)
    return keys


def run(input_path: str, existing: list[str], out_dir: str | None, log=print) -> dict:
    stem = os.path.splitext(os.path.basename(input_path))[0]
    out_dir = out_dir or os.path.dirname(os.path.abspath(input_path))
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "holdings": os.path.join(out_dir, f"{stem}_holdings.mrc"),
        "bibs": os.path.join(out_dir, f"{stem}_bibs.mrc"),
        "report": os.path.join(out_dir, f"{stem}_split_report.txt"),
    }
    existing_keys = read_existing_keys(existing) if existing else None
    if existing_keys is not None:
        log(f"read {len(existing_keys)} bib 907 $a number(s) from {len(existing)} file(s)")

    n_read = n_bad = n_holdings = n_nokey = n_too_big = 0
    notes: dict[str, int] = {}
    bibs: dict[str, tuple[Split, int]] = {}
    bib_diffs = 0
    missing_holdings: list[str] = []
    with open(paths["holdings"], "wb") as hfh:
        for text in iter_raw_records(input_path):
            n_read += 1
            parsed = parse_record(text)
            if not parsed:
                n_bad += 1
                continue
            sp = split_record(*parsed)
            for note in sp.notes:
                notes[note] = notes.get(note, 0) + 1
            if sp.key is None:
                n_nokey += 1
            try:
                hfh.write(build_record(sp.holdings_leader, sp.holdings))
                n_holdings += 1
            except ValueError as exc:
                n_too_big += 1
                notes[f"holdings not written: {exc}"] = notes.get(f"holdings not written: {exc}", 0) + 1
                continue
            if sp.key is None:
                continue
            if existing_keys is not None and sp.key not in existing_keys:
                missing_holdings.append(sp.key)
            if sp.key in bibs:
                first = bibs[sp.key][0]
                strip = lambda b: [x for x in b if x[0] != "007"]  # noqa: E731
                if strip(first.bib) != strip(sp.bib):
                    bib_diffs += 1
            else:
                bibs[sp.key] = (sp, n_read)

    missing = [k for k in bibs if existing_keys is not None and k not in existing_keys]
    to_write = missing if existing_keys is not None else list(bibs)
    n_bibs = 0
    with open(paths["bibs"], "wb") as bfh:
        for key in to_write:
            sp = bibs[key][0]
            try:
                bfh.write(build_record(sp.bib_leader, sp.bib))
                n_bibs += 1
            except ValueError as exc:
                notes[f"bib {key} not written: {exc}"] = 1

    lines = [
        f"input: {input_path}",
        f"records read: {n_read}  (unreadable directory: {n_bad})",
        f"holdings records written: {n_holdings}  -> {paths['holdings']}",
        f"distinct bibs (by 004 .b number): {len(bibs)}",
    ]
    if existing_keys is not None:
        lines += [
            f"  already in the existing bib file(s): {len(bibs) - len(missing)}",
            f"  MISSING from them: {len(missing)}  (holdings on them: {len(missing_holdings)})",
        ]
    lines.append(f"bib records written: {n_bibs}  -> {paths['bibs']}")
    if bib_diffs:
        lines.append(f"records whose bib half differs from an earlier record of the same bib "
                     f"(ignoring 007): {bib_diffs} -- the first one was used")
    for note, count in sorted(notes.items()):
        lines.append(f"note: {note}: {count}")
    if existing_keys is not None and missing:
        lines.append("")
        lines.append("missing bibs (907 $a number, 001, 245 $a):")
        for key in missing:
            sp = bibs[key][0]
            f001 = next((v for t, v in sp.bib if t == "001"), "")
            f245 = next((subfield_a(v) for t, v in sp.bib if t == "245"), "")
            lines.append(f"  {key}\t{f001.strip()}\t{f245.strip()[:60]}")
    lines += [
        "",
        "next:",
        f"  marc_repair {paths['holdings']} --profile mark-holdings",
        f"  marc_repair {paths['bibs']} --profile mark-bib",
    ]
    with open(paths["report"], "w", encoding="utf-8") as rfh:
        rfh.write("\n".join(lines) + "\n")
    log("\n".join(lines))
    return {"read": n_read, "holdings": n_holdings, "bibs": n_bibs, "distinct": len(bibs),
            "missing": len(missing), "paths": paths, "notes": notes}


def prompt_for_options(input_path: str, existing: list[str], out_dir: str | None,
                       ask=None) -> tuple[list[str], str]:
    """Ask for what was not given: the bib file(s) already loaded and the output folder
    (default: the folder the input file is in). `ask` is input() (a test can replace it)."""
    ask = ask or input     # looked up now, so a replaced input() is honoured
    default_dir = os.path.dirname(os.path.abspath(input_path))
    if not existing:
        while True:
            answer = ask("Bib file(s) already loaded (paths separated by commas; just Enter = "
                         "none, write every bib): ").strip()
            paths = [p.strip().strip('"') for p in answer.split(",") if p.strip()]
            bad = [p for p in paths if not os.path.isfile(p)]
            if not bad:
                existing = paths
                break
            print(f"not a file: {', '.join(bad)} -- try again", file=sys.stderr)
    if out_dir is None:
        answer = ask(f"Output folder [{default_dir}]: ").strip().strip('"')
        out_dir = answer or default_dir
    return existing, out_dir


def split_interactively(input_path: str, ask=None, log=print) -> dict:
    """Prompt for the options, then split. Used by marc_repair's hand-off."""
    existing, out_dir = prompt_for_options(input_path, [], None, ask=ask)
    return run(input_path, existing, out_dir, log=log)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Split merged Sierra check-in records (bib + holdings in one record) "
        "into a holdings file and a bib file.")
    ap.add_argument("input", help="merged check-in .mrc file")
    ap.add_argument("--existing-bibs", action="append", default=[], metavar="BIBS.mrc",
                    help="bib file(s) already loaded; only bibs whose 907 $a is NOT in them "
                    "are written to the bib output (repeatable)")
    ap.add_argument("-o", "--out-dir", help="output directory (default: the input file's folder)")
    ap.add_argument("--no-prompt", action="store_true",
                    help="never ask for the bib files or the output folder (the default when "
                    "not run from a terminal)")
    args = ap.parse_args(argv)
    if not os.path.isfile(args.input):
        print(f"{args.input}: no such file", file=sys.stderr)
        return 2
    for path in args.existing_bibs:
        if not os.path.isfile(path):
            print(f"{path}: no such file", file=sys.stderr)
            return 2
    existing, out_dir = args.existing_bibs, args.out_dir
    if sys.stdin.isatty() and not args.no_prompt and (not existing or out_dir is None):
        existing, out_dir = prompt_for_options(args.input, existing, out_dir)
    run(args.input, existing, out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
