"""First application layer. Map registry metadata to a portfolio watchlist."""

import csv
from datetime import date
from io import StringIO
import json
import re
from pathlib import Path
import time
from urllib.request import urlopen

from .config import Trial


def registry(payload: bytes, expected: str) -> dict:
    """Select registry metadata from a ClinicalTrials.gov v2 study response."""
    study = json.loads(payload)["protocolSection"]
    identifier = study["identificationModule"]["nctId"]
    if identifier != expected or not re.fullmatch(r"NCT[0-9]{8}", identifier):
        raise ValueError("Registry identifier mismatch")
    status = study["statusModule"]
    posted = date.fromisoformat(status["lastUpdatePostDateStruct"]["date"])
    state = status["overallStatus"]
    if not re.fullmatch(r"[A-Z_]+", state):
        raise ValueError("Invalid registry status")
    return {"identity_key": "trial:" + identifier, "status": state,
            "posted": posted.isoformat(), "url": "https://clinicaltrials.gov/study/" + identifier}


def download(identifier: str) -> bytes:
    """Explicit network operation, separate from offline portfolio processing."""
    if not re.fullmatch(r"NCT[0-9]{8}", identifier):
        raise ValueError("Invalid NCT identifier")
    with urlopen("https://clinicaltrials.gov/api/v2/studies/" + identifier, timeout=15) as response:
        raw = response.read(8_000_001)
    if len(raw) > 8_000_000:
        raise ValueError("Response too large")
    registry(raw, identifier)
    return raw


def cached(space: Path, rule: Trial) -> Path:
    """Refresh only on explicit opt-in. Expired data never drives a new suggestion."""
    path = space / (rule.nct_id + ".json")
    if path.is_symlink() or not rule.refresh_minutes:
        raise ValueError("Expected a local cache and an explicit refresh interval")
    if path.exists() and 0 <= time.time() - path.stat().st_mtime < rule.refresh_minutes * 60:
        return path
    raw = download(rule.nct_id)
    # Retain just the metadata consumed by this application.
    fields = registry(raw, rule.nct_id)
    projected = {"protocolSection": {
        "identificationModule": {"nctId": rule.nct_id},
        "statusModule": {"overallStatus": fields["status"],
                         "lastUpdatePostDateStruct": {"date": fields["posted"]}}}}
    pending = path.with_suffix(".tmp")
    if pending.is_symlink():
        raise ValueError("Expected a regular file")
    pending.write_text(json.dumps(projected), encoding="utf-8")
    pending.replace(path)
    return path


def watchlist(data: bytes, rule: Trial) -> dict | None:
    rows = csv.DictReader(StringIO(data.decode("utf-8-sig")))
    matches = [row for row in rows if row["nct_id"] == rule.nct_id]
    if not matches:
        return None
    if len(matches) != 1 or not matches[0]["portfolio"].strip():
        raise ValueError("Expected a single portfolio match")
    row = matches[0]
    return {"portfolio": row["portfolio"], "since": date.fromisoformat(row["reviewed"]).isoformat()}


def brief(context: dict, fields: dict) -> dict | None:
    if fields["posted"] <= context["since"]:
        return None
    status = fields["status"].replace("_", " ").lower()
    text = (f"{context['portfolio']} last reviewed {context['nct_id']} on {context['since']}. "
            f"ClinicalTrials.gov posted an update on {fields['posted']} "
            f"and lists the study as {status}. {fields['url']}")
    return {"brief": text, "citation": fields["url"]}
