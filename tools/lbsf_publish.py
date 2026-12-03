"""Stage 5 of the LBSF table (docs/lbsf_table.md): puts the table into the site under a hidden name.

Writes <out>/<name>.docx and <out>/<name>.json (lbsf_table.json). The name is the LBSF_NAME secret if it is
valid, otherwise DEFAULT_NAME (the repository is public, so the default is not secret: the file is only not linked). One production run a day makes
the table; every other run takes the files of the live site, because the Pages deploy replaces the whole site.
A file of an earlier issue date is never carried over: no file is better than yesterday's table under today's name.
Usage: LBSF_NAME=... python tools/lbsf_publish.py --out docs/sigwx
"""
import argparse
import json
import logging
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import lbsf_docx as ld  # noqa: E402
import lbsf_series as ls  # noqa: E402
import lbsf_table as lt  # noqa: E402
import lbsf_vis as lv  # noqa: E402

logger = logging.getLogger("lbsf_publish")
SITE = "https://ilianrvd.github.io/multiconvect/sigwx/"
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{12,64}$")
DEFAULT_NAME = "lbsf-forecast"


def valid_name(name):
    """The name is the only protection of the file: long enough, and safe as a file name."""
    return bool(name) and bool(NAME_RE.match(name)) and not name.endswith("_state")


def choose_name(value):
    """(name, source): the LBSF_NAME value if it is valid, otherwise the default. The value itself is never printed."""
    v = (value or "").strip()
    if valid_name(v):
        return v, "LBSF_NAME"
    return DEFAULT_NAME, "default (LBSF_NAME is missing or not valid)" if v == "" else "default (LBSF_NAME is not valid)"


def is_current(prev, issue, run_dt):
    """The published table is the one this run would make: same issue date, same model run, same format."""
    return bool(prev) and prev.get("schema") == lt.SCHEMA and prev.get("issue_date") == issue.isoformat() \
        and prev.get("run") == lt.fmt(run_dt)


def fetch_url(url):
    import requests
    r = requests.get(url, timeout=60)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.content


def generate(issue, run_dt, template=None, data_dir="data/lbsf_icon"):
    """(table json bytes, docx bytes). Raises if the series is incomplete."""
    doc, missing, issues = ls.make_series(issue, run_dt, "LBSF", data_dir)
    if not ls.required_ok(missing, issues):
        raise RuntimeError(f"required fields incomplete: missing {sorted(missing)}, issues {sorted(issues)[:5]}")
    try:                                   # visibility from airport-nowcast (MOSMIX); without it the FG hazard is off
        n = lv.overlay(doc, lv.fetch())
        logger.info(f"visibility from airport-nowcast: {n} of {len(doc['series'])} hours")
    except Exception as e:
        logger.warning(f"visibility from airport-nowcast: {e}")
    table = lt.build(doc, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    bad = [(p["date"], p["label"]) for d in table["days"] for p in d["periods"] if p["missing"]]
    if bad:
        raise RuntimeError(f"periods with missing data: {bad}")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "t.docx"
        ld.build(template or ld.ROOT / "templates" / "lbsf_template.docx", table, out)
        docx_bytes = out.read_bytes()
    return json.dumps(table, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), docx_bytes


def publish(name, out_dir, issue, run_dt, fetch, make):
    """Returns 'carried' or 'generated'. fetch(url) -> bytes or None; make(issue, run_dt) -> (json, docx)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pj = fetch(f"{SITE}{name}.json")
    prev = None
    if pj:
        try:
            prev = json.loads(pj)
        except ValueError:
            logger.warning("published table is not readable, making a new one")
    if is_current(prev, issue, run_dt):
        pd = fetch(f"{SITE}{name}.docx")
        if pd:
            (out_dir / f"{name}.json").write_bytes(pj)
            (out_dir / f"{name}.docx").write_bytes(pd)
            return "carried"
        logger.warning("published .json found but not the .docx, making a new one")
    j, d = make(issue, run_dt)
    (out_dir / f"{name}.json").write_bytes(j)
    (out_dir / f"{name}.docx").write_bytes(d)
    return "generated"


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/sigwx")
    a = ap.parse_args()
    name, source = choose_name(os.environ.get("LBSF_NAME"))
    print(f"LBSF table name from {source}")
    issue = datetime.now(lt.TZ).date()
    run_dt = ls.pick_run(issue, ls.run_complete)
    how = publish(name, a.out, issue, run_dt, fetch_url, generate)
    print(f"LBSF table {how}: issue {issue}, run {lt.fmt(run_dt)}")


if __name__ == "__main__":
    main()
