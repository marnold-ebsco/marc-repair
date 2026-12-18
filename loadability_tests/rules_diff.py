"""Compare a tenant's stored MARC-bib -> instance mapping rules with the module defaults.

The rules are tenant data (stored by mod-source-record-manager), so a tenant created or
last refreshed under an older release keeps older rules and loads records differently.
We do NOT archive default rule sets: the default for the installed module version is
fetched from GitHub on demand (`gh`), and only the differences are kept.

Usage: .venv/bin/python loadability_tests/rules_diff.py <release> <run_dir>
Adds `mapping_rules_vs_default` to <run_dir>/metadata.json (run collect_meta.py first).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from folioclient import FolioClient

RULES_PATH = "mod-source-record-manager-server/src/main/resources/rules/marc_bib_rules.json"


def default_rules(srm_version: str) -> dict:
    raw = subprocess.run(
        ["gh", "api", f"repos/folio-org/mod-source-record-manager/contents/{RULES_PATH}?ref=v{srm_version}",
         "-H", "Accept: application/vnd.github.raw"], capture_output=True, text=True, check=True).stdout
    return json.loads(raw)


def _entities(rule):
    """Every dict that has a mapping `target`, whether wrapped in `entity` or not."""
    if isinstance(rule, dict):
        if "entity" in rule:
            for e in rule["entity"]:
                yield from _entities(e)
        elif "target" in rule:
            yield rule


def _summary(e: dict) -> str:
    conds = [c.get("type") for r in e.get("rules", []) for c in r.get("conditions", [])]
    return json.dumps({"requiredSubfield": e.get("requiredSubfield"), "conditions": conds,
                       "subfield": "".join(e.get("subfield", []))}, sort_keys=True)


def settings(rules: dict) -> dict[str, dict[str, list[str]]]:
    out: dict[str, dict[str, list[str]]] = {}
    for tag, rule_list in rules.items():
        by_target: dict[str, list[str]] = {}
        for rule in rule_list if isinstance(rule_list, list) else [rule_list]:
            for e in _entities(rule):
                by_target.setdefault(e["target"], []).append(_summary(e))
        out[tag] = {t: sorted(v) for t, v in by_target.items()}
    return out


def diff(default: dict, tenant: dict) -> dict:
    d, t = settings(default), settings(tenant)
    changes = []
    for tag in sorted(set(d) | set(t)):
        if tag not in t or tag not in d:
            changes.append({"tag": tag, "target": "*", "default": "present" if tag in d else "absent",
                            "tenant": "present" if tag in t else "absent"})
            continue
        for target in sorted(set(d[tag]) | set(t[tag])):
            if d[tag].get(target) != t[tag].get(target):
                changes.append({"tag": tag, "target": target,
                                "default": [json.loads(x) for x in d[tag].get(target, [])],
                                "tenant": [json.loads(x) for x in t[tag].get(target, [])]})
    return {"tags_compared": len(set(d) | set(t)), "differences": changes}


if __name__ == "__main__":
    release, run_dir = sys.argv[1], sys.argv[2]
    meta_path = os.path.join(run_dir, "metadata.json")
    meta = json.load(open(meta_path))
    srm = meta["modules"]["mod-source-record-manager"][0]
    fc = FolioClient(f"https://kong-bugfest-{release}.int.aws.folio.org", "fs09000000", "folio", "folio")
    result = diff(default_rules(srm), fc.folio_get("/mapping-rules/marc-bib"))
    result["default_source"] = f"folio-org/mod-source-record-manager@v{srm}"
    meta["mapping_rules_vs_default"] = result
    json.dump(meta, open(meta_path, "w"), indent=2)
    print(release, "differences from the module default:", len(result["differences"]),
          sorted({c["tag"] for c in result["differences"]}))
