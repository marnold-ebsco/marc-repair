"""Write runs/<dir>/metadata.json: FOLIO module versions of one environment.

Usage: .venv/bin/python loadability_tests/collect_meta.py <release> <run_dir>
"""

import json
import os
import re
import sys
from datetime import date

from folioclient import FolioClient

release, run_dir = sys.argv[1], sys.argv[2]
fc = FolioClient(f"https://kong-bugfest-{release}.int.aws.folio.org", "fs09000000", "folio", "folio")
txt = str(fc.folio_get("/entitlements/fs09000000/applications", query_params={"limit": 500}))
names = ("mod-source-record-manager", "mod-source-record-storage", "mod-inventory-storage", "mod-inventory",
         "mod-data-import", "mod-di-converter-storage")
mods = {}
for n in names:
    m = re.findall(re.escape(n) + r"-(\d+\.\d+\.\d+)", txt)
    mods[n] = sorted(set(m))
meta = {"release": release, "tenant": "fs09000000", "collected": str(date.today()), "modules": mods}
os.makedirs(run_dir, exist_ok=True)
json.dump(meta, open(os.path.join(run_dir, "metadata.json"), "w"), indent=2)
print(release, mods)
