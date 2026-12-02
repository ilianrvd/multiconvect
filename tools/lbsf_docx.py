"""Stage 4 of the LBSF table (docs/lbsf_table.md): fills the .docx template from lbsf_table.json.

The template (templates/lbsf_template.docx) keeps its own formatting: only the text of the existing
runs and cells is replaced. Usage:
python tools/lbsf_docx.py [--table lbsf_table.json] [--template templates/lbsf_template.docx] [--out lbsf_table.docx]
"""
import argparse
import copy
import json
import re
from datetime import date
from pathlib import Path

import docx

ROOT = Path(__file__).resolve().parent.parent
NB = " "
COLS = ["temperature", "precipitation", "amount", "hazards"]       # columns 2..5; column 6 (other) is left as it is


def long_date(d):
    return f"{d.day:02d}.{d.month:02d}.{d.year}г."


def validity_text(table):
    """First period start to last period end by the local clock: 12:00 of the issue date to 24:00 two days later."""
    d0 = date.fromisoformat(table["issue_date"])
    d2 = date.fromordinal(d0.toordinal() + 2)
    return f"{long_date(d0)} 12:00 – {long_date(d2)} 24:00"


def set_cell(cell, text):
    p = cell.paragraphs[0]
    if p.runs:
        p.runs[0].text = text
        for r in p.runs[1:]:
            r.text = ""
    else:
        p.add_run(text)


def fill_header(doc, table):
    issue = None
    validity = None
    for p in doc.paragraphs:
        if "Issue date" in p.text:
            issue = p
        elif p.text.strip() == "validity":
            validity = p
    if issue is None or validity is None:
        raise ValueError("template: 'Issue date' or 'validity' paragraph not found")
    runs = issue.runs
    k = next(i for i, r in enumerate(runs) if "Issue date" in r.text)
    rest = [r for r in runs[k + 1:] if r.text.strip(" " + NB)]
    if not rest:
        raise ValueError("template: no date runs after 'Issue date:'")
    rest[0].text = long_date(date.fromisoformat(table["issue_date"]))
    for r in rest[1:]:
        r.text = ""
    v = next(r for r in validity.runs if r.text.strip() == "validity")
    new = copy.deepcopy(v._r)                       # same font, size and colour as the word "validity"
    v._r.addnext(new)
    from docx.text.run import Run
    Run(new, validity).text = NB * 4 + validity_text(table)


def fill_table(doc, table):
    t = doc.tables[0]
    periods = [p for d in table["days"] for p in d["periods"]]
    first_of_day = {d["periods"][0]["label"] + "|" + d["date"] for d in table["days"]}
    n = 0
    for row in t.rows[1:]:
        label = row.cells[1].text.strip()
        if not label:
            if any(c.text.strip() for c in row.cells):
                raise ValueError("template: a separator row is not empty")
            continue
        if n >= len(periods):
            raise ValueError("template has more period rows than the table")
        p = periods[n]
        if label != p["label"]:
            raise ValueError(f"template row {label!r} does not match period {p['label']!r} (#{n + 1})")
        day_start = bool(row.cells[0].text.strip())
        if day_start != (p["label"] + "|" + p["date"] in first_of_day and (n == 0 or periods[n - 1]["date"] != p["date"])):
            raise ValueError(f"template date column does not start a day at period {p['label']} {p['date']}")
        if day_start:
            set_cell(row.cells[0], p["date"])
        for i, key in enumerate(COLS, start=2):
            set_cell(row.cells[i], p["cells"][key])
        n += 1
    if n != len(periods):
        raise ValueError(f"template has {n} period rows, the table has {len(periods)}")


def build(template, table, out):
    doc = docx.Document(str(template))
    fill_header(doc, table)
    fill_table(doc, table)
    cp = doc.core_properties
    cp.title = "Weather forecast for Sofia Airport"
    cp.subject = f"{table['point']} {table['issue_date']}"
    cp.comments = f"generated_at={table['generated_at']}; source={table['source']}; run={table['run']}"
    cp.keywords = table["schema"]
    doc.save(str(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--table", default="lbsf_table.json")
    ap.add_argument("--template", default=str(ROOT / "templates" / "lbsf_template.docx"))
    ap.add_argument("--out", default="lbsf_table.docx")
    a = ap.parse_args()
    table = json.loads(Path(a.table).read_text(encoding="utf-8"))
    build(a.template, table, a.out)
    print(f"{a.out}: issue {table['issue_date']}, run {table['run']}")


if __name__ == "__main__":
    main()
