"""Freeze the NVIDIA Form 4s the insider tests and the demo read (ADR-0079).

Downloads each pinned Form 4's XML (not the XSL rendering EDGAR lists as its primary document),
gzips it into `backend/tests/fixtures/nvda/`, and adds it to `filings_manifest.json` with its
EDGAR metadata, listed the way live EDGAR lists it. Pinned to cover each case the code handles:
planned and unplanned open-market sales, a grant, tax withholding, a planned gift held through a
trust, and a 4/A amendment (skipped, and counted). A one-time generator kept for
reproducibility: tests read the frozen files, never the network.

Respects SEC fair access (LGL-002): a descriptive User-Agent and ~3 requests per second.

Usage:  cd backend && uv run python ../scripts/fetch_form4_fixtures.py
"""

from __future__ import annotations

import gzip
import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Any

USER_AGENT = "AssayDesk/0.1 fixtures (contact: dev@assay-desk.example)"
RATE_LIMIT_SECONDS = 0.35
TARGET = Path(__file__).resolve().parents[1] / "backend" / "tests" / "fixtures" / "nvda"
CIK = "0001045810"
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/1045810"

PINNED = [
    "0001696841-26-000010",  # EVP, three sales under a 10b5-1 plan
    "0001199039-26-000012",  # director, seven sales not under a plan
    "0001197647-26-000005",  # director, a planned gift held through a trust
    "0001197649-26-000010",  # CEO, shares withheld for tax
    "0001197649-26-000003",  # CEO, two grants
    "0002152188-26-000007",  # a 4/A amendment
]


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
    with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 (trusted SEC host)
        data: bytes = resp.read()
    time.sleep(RATE_LIMIT_SECONDS)
    return data


def main() -> None:
    sub = json.loads(_get(f"https://data.sec.gov/submissions/CIK{CIK}.json"))
    recent = sub["filings"]["recent"]
    rows = {
        row["accessionNumber"]: row
        for row in (dict(zip(recent, v, strict=True)) for v in zip(*recent.values(), strict=True))
    }

    manifest_path = TARGET / "filings_manifest.json"
    manifest: dict[str, Any] = json.loads(manifest_path.read_text())
    known = {f["accession_number"] for f in manifest["filings"]}
    for accession in PINNED:
        row = rows[accession]
        folder = accession.replace("-", "")
        listed = row["primaryDocument"]  # e.g. xslF345X06/wk-form4_1.xml, the rendering
        raw = re.sub(r"^xslF345X\d+/", "", listed)
        local = f"form4_{accession}.xml"
        xml = _get(f"{ARCHIVE}/{folder}/{raw}")
        (TARGET / f"{local}.gz").write_bytes(gzip.compress(xml, mtime=0))
        if accession in known:
            continue
        manifest["filings"].append(
            {
                "form": row["form"],
                "accession_number": accession,
                "primary_document": listed,
                "filing_date": row["filingDate"],
                "report_date": row["reportDate"] or None,
                "accepted_at": row["acceptanceDateTime"],
                "items": [],
                "url": f"{ARCHIVE}/{folder}/{listed}",
                "local_file": local,
            }
        )
    manifest["filings"].sort(key=lambda f: f["filing_date"], reverse=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"wrote {len(PINNED)} Form 4 fixtures")


if __name__ == "__main__":
    main()
