"""Tests for tools/lbsf_docx.py. Run: python tests/test_lbsf_docx.py (or pytest)."""
import copy
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import docx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import lbsf_docx as ld  # noqa: E402
import lbsf_table as lt  # noqa: E402

TEMPLATE = ROOT / "templates" / "lbsf_template.docx"
FIXTURE = ROOT / "tests" / "data" / "lbsf_series_20261202.json"


def table_json():
    return lt.build(json.loads(FIXTURE.read_text(encoding="utf-8")), "2026-12-02T18:00:00Z")


def make(table=None, template=TEMPLATE):
    out = Path(tempfile.mkdtemp()) / "o.docx"
    ld.build(template, table or table_json(), out)
    return docx.Document(str(out))


def test_header_texts():
    d = make()
    texts = [p.text for p in d.paragraphs]
    assert texts[0] == "Weather forecast for Sofia Airport"
    assert "Issue date:" in texts[1] and texts[1].rstrip().endswith("02.12.2026г.")
    assert texts[2].replace(ld.NB, " ").split("validity")[1].strip() == "02.12.2026г. 12:00 – 04.12.2026г. 24:00"


def test_validity_keeps_template_formatting():
    d = make()
    p = d.paragraphs[2]
    runs = [r for r in p.runs if r.text.strip()]
    assert [r.text for r in runs][0] == "validity" and len(runs) == 2
    assert runs[0].font.size == runs[1].font.size and runs[0].font.name == runs[1].font.name == "Calibri"


def test_table_cells():
    d = make()
    rows = [[c.text for c in r.cells] for r in d.tables[0].rows]
    assert len(rows) == 24
    assert rows[0][0] == "дата"                                       # header untouched
    assert rows[1][:2] == ["02.12", "12-15"] and rows[1][2] == "-6/-1" and rows[1][6] == ""
    assert rows[5] == [""] * 7 and rows[14] == [""] * 7 and rows[23] == [""] * 7     # separators stay empty
    assert rows[6][:2] == ["03.12", "00-03"] and rows[15][:2] == ["04.12", "00-03"]
    fog = rows[8]                                                     # 03.12 06-09
    assert fog[1] == "06-09" and fog[5] == "умерена вероятност за мъгла"
    assert all(r[6] == "" for r in rows[1:])                          # "other" is never filled


def test_all_period_rows_filled_from_table():
    t = table_json()
    d = make(t)
    periods = [p for day in t["days"] for p in day["periods"]]
    rows = [r for r in [[c.text for c in r.cells] for r in d.tables[0].rows][1:] if r[1]]
    assert len(rows) == len(periods) == 20
    for r, p in zip(rows, periods):
        assert r[1] == p["label"] and r[2] == p["cells"]["temperature"] and r[3] == p["cells"]["precipitation"]
        assert r[4] == p["cells"]["amount"] and r[5] == p["cells"]["hazards"]


def test_core_properties():
    d = make()
    cp = d.core_properties
    assert "generated_at=2026-12-02T18:00:00Z" in cp.comments and "run=2026-12-02T00:00:00Z" in cp.comments
    assert "source=MultiConvect" in cp.comments and cp.keywords == "multiconvect.lbsf_table/1.0"


def test_template_file_is_not_changed():
    before = hashlib.sha256(TEMPLATE.read_bytes()).hexdigest()
    make()
    assert hashlib.sha256(TEMPLATE.read_bytes()).hexdigest() == before


def test_other_issue_date():
    t = table_json()
    t["issue_date"] = "2027-01-09"
    d = make(t)
    assert d.paragraphs[1].text.rstrip().endswith("09.01.2027г.")
    assert d.paragraphs[2].text.endswith("09.01.2027г. 12:00 – 11.01.2027г. 24:00")


def test_template_layout_is_consistent():
    from docx.oxml.ns import qn
    t = docx.Document(str(TEMPLATE)).tables[0]._tbl
    grid = t.find(qn("w:tblGrid"))
    cols = [int(g.get(qn("w:w"))) for g in grid.findall(qn("w:gridCol"))]
    assert len(cols) == 7 and sum(cols) == int(t.tblPr.find(qn("w:tblW")).get(qn("w:w")))
    assert grid.find(qn("w:tblGridChange")) is None
    for tc in t.iter(qn("w:tc")):
        assert tc.tcPr.find(qn("w:tcW")) is not None


def test_wrong_template_is_an_error_not_a_guess():
    t = table_json()
    bad = copy.deepcopy(t)
    bad["days"][0]["periods"][0]["label"] = "11-14"
    try:
        make(bad)
    except ValueError as e:
        assert "does not match" in str(e)
    else:
        raise AssertionError("expected ValueError")
    short = copy.deepcopy(t)
    short["days"][2]["periods"].pop()
    try:
        make(short)
    except ValueError as e:
        assert "20 period" in str(e) or "template" in str(e)
    else:
        raise AssertionError("expected ValueError")


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
