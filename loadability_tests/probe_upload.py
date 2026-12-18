"""Probe: can a MARC file be loaded through the Data Import API?

Loads ONE record (the control) with the default bib job profile and polls the
job. Usage: .venv/bin/python loadability_tests/probe_upload.py <release> [file.mrc]
"""

from __future__ import annotations

import os
import sys
import time

import httpx as requests
from folioclient import FolioClient

HERE = os.path.dirname(os.path.abspath(__file__))
release = sys.argv[1] if len(sys.argv) > 1 else "sunflower"
path = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "records", "control.mrc")

fc = FolioClient(f"https://kong-bugfest-{release}.int.aws.folio.org", "fs09000000", "folio", "folio")
base = fc.gateway_url
hdr = dict(fc.okapi_headers)
name = os.path.basename(path)


def show(label, r):
    print(label, r.status_code, r.text[:300].replace("\n", " "))
    return r


r = show("create def", requests.post(f"{base}/data-import/uploadDefinitions", headers=hdr,
                                     json={"fileDefinitions": [{"name": name}]}))
ud = r.json()
ud_id, file_id = ud["id"], ud["fileDefinitions"][0]["id"]
with open(path, "rb") as fh:
    data = fh.read()
h2 = {k: v for k, v in hdr.items() if k.lower() != "content-type"}
h2["Content-Type"] = "application/octet-stream"
show("upload", requests.post(f"{base}/data-import/uploadDefinitions/{ud_id}/files/{file_id}",
                             headers=h2, data=data))
ud = show("get def", requests.get(f"{base}/data-import/uploadDefinitions/{ud_id}", headers=hdr)).json()
jp = fc.folio_get("/data-import-profiles/jobProfiles",
                  query_params={"query": 'name=="Default - Create instance and SRS MARC Bib"'})
prof = jp["jobProfiles"][0]
body = {"uploadDefinition": ud,
        "jobProfileInfo": {"id": prof["id"], "name": prof["name"], "dataType": "MARC"}}
show("process", requests.post(f"{base}/data-import/uploadDefinitions/{ud_id}/processFiles",
                              headers=hdr, json=body))
for _ in range(12):
    time.sleep(5)
    je = fc.folio_get("/metadata-provider/jobExecutions",
                      query_params={"sortBy": "started_date,desc", "limit": 1})
    j = je["jobExecutions"][0]
    print(j.get("hrId"), j.get("status"), j.get("uiStatus"), j.get("progress"))
    if j.get("status") in ("COMMITTED", "ERROR", "DISCARDED"):
        break
