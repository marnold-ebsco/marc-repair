"""Collect the failing records of a run into failing_bundle.mrc.

Usage: .venv/bin/python loadability_tests/bundle.py <run_dir>
Reads <run_dir>/results.tsv and records/<file>.mrc; writes <run_dir>/failing_bundle.mrc.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
run = sys.argv[1]
failed = {}
for ln in list(open(os.path.join(run, "results.tsv"), encoding="utf-8"))[1:]:
    rid, f, _why, outcome, _e = ln.rstrip("\n").split("\t")
    if outcome == "FAILED":
        failed.setdefault(f, set()).add(rid)
n = 0
with open(os.path.join(run, "failing_bundle.mrc"), "wb") as out:
    for f in sorted(failed):
        man = os.path.join(HERE, "records", f + ".manifest.tsv")
        ids = [ln.split("\t")[0] for ln in list(open(man, encoding="utf-8"))[1:]]
        recs = open(os.path.join(HERE, "records", f + ".mrc"), "rb").read().split(b"\x1d")[:-1]
        assert len(ids) == len(recs), f
        for rid, rec in zip(ids, recs):
            if rid in failed[f]:
                out.write(rec + b"\x1d")
                n += 1
print("bundle records:", n)
