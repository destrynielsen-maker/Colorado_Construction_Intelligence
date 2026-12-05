from __future__ import annotations
import csv
from html import escape
import io
import json
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
from .models import Permit

PERMIT_CSV_FIELDS = (
    "key", "state", "jurisdiction", "permit_number", "record_kind", "issued_date",
    "classification", "permit_type", "building_use", "project_name", "address",
    "contractor", "units", "valuation", "status", "score", "source_name", "source_url",
)
FORMULA_PREFIXES = ("=", "+", "-", "@", "＝", "＋", "－", "＠")


def csv_cell(value: str | int | float | None) -> str | int | float | None:
    if isinstance(value, str) and (
        value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(FORMULA_PREFIXES)
    ):
        return "'" + value
    return value


def write_permit_exports(data: Path, permits: list[Permit]) -> None:
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=PERMIT_CSV_FIELDS)
    writer.writeheader()
    for permit in permits:
        row = {field: getattr(permit, field) for field in PERMIT_CSV_FIELDS if field != "record_kind"}
        row["record_kind"] = "building_permit"
        writer.writerow({field: csv_cell(value) for field, value in row.items()})
    content = stream.getvalue()
    (data / "permits.csv").write_text(content, encoding="utf-8", newline="")
    (data / "permits.csv.html").write_text(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<title>Colorado issued building permits</title><h1>Colorado issued building permits</h1>'
        '<p><a href="permits.csv" download>Download permit CSV</a></p>'
        f'<pre>{escape(content, quote=False)}</pre></html>\n',
        encoding="utf-8",
        newline="",
    )


def write_public_data(public_dir: Path, permits: list[Permit], sources: list[dict], generated_at: str) -> None:
    qualified=[p for p in permits if p.qualifies]
    data=public_dir/"data"; data.mkdir(parents=True,exist_ok=True)
    (data/"permits.json").write_text(json.dumps({"generated_at":generated_at,"permits":[p.to_dict() for p in qualified]},indent=2),encoding="utf-8")
    write_permit_exports(data, qualified)
    (data/"sources.json").write_text(json.dumps({"generated_at":generated_at,"sources":sources},indent=2),encoding="utf-8")
    (data/"builders.json").write_text(json.dumps({"generated_at":generated_at,"builders":builder_rollups(qualified)},indent=2),encoding="utf-8")

def builder_rollups(permits: list[Permit]) -> list[dict]:
    cutoff=(date.today()-timedelta(days=90)).isoformat(); groups=defaultdict(list)
    for p in permits:
        if p.contractor and p.issued_date>=cutoff: groups[p.contractor.strip()].append(p)
    rows=[]
    for contractor,items in groups.items():
        rows.append({"contractor":contractor,"permits_90d":len(items),"single_family":sum(p.classification=="SINGLE_FAMILY" for p in items),"multifamily":sum(p.classification=="MULTIFAMILY" for p in items),"commercial":sum(p.classification=="COMMERCIAL" for p in items),"combined_valuation":sum(p.valuation or 0 for p in items),"jurisdictions":sorted({p.jurisdiction for p in items}),"top_score":max((p.score for p in items),default=0)})
    return sorted(rows,key=lambda r:(r["permits_90d"],r["combined_valuation"]),reverse=True)
