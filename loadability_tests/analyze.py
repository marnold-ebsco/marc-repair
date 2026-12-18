"""Turn pulled job-log JSON into a results table, one row per test record.

Usage: .venv/bin/python loadability_tests/analyze.py <run_dir> <log_dir> [old_failed.mrc]

Expects <log_dir>/log_<n>b.json for files 1..5 (the child job's jobLogEntries).
Writes <run_dir>/results.tsv (record_001, file, category defect, outcome, error class).
With old_failed.mrc, lists ids that differ from that earlier set of failures.
"""

from __future__ import annotations

import glob
import json
import os
import re
import sys
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
run_dir, log_dir = sys.argv[1], sys.argv[2]
old = sys.argv[3] if len(sys.argv) > 3 else None
os.makedirs(run_dir, exist_ok=True)


def err_text(e: dict) -> str:
    return e.get("error") or (e.get("relatedInstanceInfo") or {}).get("error") or ""


def err_class(t: str) -> str:
    if not t:
        return ""
    m = re.search(r'"message":"([^"]*)"', t)
    if m:
        msg = m.group(1)
        p = re.search(r'"parameters":\[\{"key":"([^"]*)"', t)
        return msg + (f" [{p.group(1)}]" if p else "")
    return t.split(":", 1)[-1].strip()[:80]


rows, failed = [], set()
for path in sorted(glob.glob(os.path.join(HERE, "records", "[1-5]_*.manifest.tsv"))):
    base = os.path.basename(path)[: -len(".manifest.tsv")]
    n = base.split("_")[0]
    manifest = [ln.rstrip("\n").split("\t") for ln in open(path, encoding="utf-8")][1:]
    ents = sorted(json.load(open(os.path.join(log_dir, f"log_{n}b.json"))),
                  key=lambda e: int(e["sourceRecordOrder"]))
    if len(ents) != len(manifest):
        print(f"WARNING file {n}: {len(ents)} log entries vs {len(manifest)} records")
    for (rid, why), e in zip(manifest, ents):
        t = err_text(e)
        rows.append((rid, base, why, "FAILED" if t else "loaded", err_class(t)))
        if t:
            failed.add(rid)

with open(os.path.join(run_dir, "results.tsv"), "w", encoding="utf-8") as fh:
    fh.write("record_001\tfile\tdefect\toutcome\terror_class\n")
    for r in rows:
        fh.write("\t".join(r) + "\n")
print(len(rows), "records;", len(failed), "failed")
print(Counter(r[4] for r in rows if r[3] == "FAILED").most_common(8))

if old:
    data = open(old, "rb").read().split(b"\x1d")
    old_ids = {m.group(0).decode() for rec in data if (m := re.search(rb"lt[\w]*-[\w-]+", rec))}
    in_scope = {r[0] for r in rows if not r[0].startswith(("lt4-", "lt5-"))}
    print("old failures:", len(old_ids), "| failed now (parts 1-3 ids):", len(failed & in_scope))
    print("newly failing:", sorted((failed & in_scope) - old_ids)[:15])
    print("no longer failing:", sorted(old_ids - failed)[:15])
