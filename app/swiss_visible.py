"""Re-use a checked rendered salary only while the first-party vacancy fields match."""
from hashlib import sha256
import json
from pathlib import Path
import re

AUDIT = Path(__file__).resolve().parents[1] / "evidence" / "swiss-visible-audit.json"
FIELDS = ("_id", "jobUrl", "company", "companyId", "name", "actualCity", "address",
          "annualSalaryFrom", "annualSalaryTo", "offerStockOrBonus", "expLevel", "jobType",
          "redirectJobUrl", "description", "requirementsMustTextArea", "requirementsNiceTextArea",
          "responsibilitiesTextArea", "isPaused", "isDisabledOrOutdated")


def job_payload(html):
    match = re.search(rb'<script[^>]*>\s*window\.__detailedJob\s*=\s*', html)
    if not match:
        return {}
    obj = json.JSONDecoder().raw_decode(html[match.end():].decode("utf-8"))[0]
    return obj if isinstance(obj, dict) else {}


def material_hash(job):
    payload = json.dumps({k: job.get(k) for k in FIELDS}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def salary_in_header(header, low, high):
    m = re.search(r"CHF\s*([0-9][0-9’' ,.]{2,12})\s*[-–—]\s*([0-9][0-9’' ,.]{2,12})", header, re.I)
    return bool(m and tuple(int(re.sub(r"\D", "", x)) for x in m.groups()) == (low, high))


def visible_header(blob, visible, role):
    match = re.search(rb"<h1\b", blob, re.I)
    if not match:
        return ""
    header = visible(blob[match.start():]).split("Company Size", 1)[0][:360]
    return header if header.casefold().startswith(role.casefold()) else ""
