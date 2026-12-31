"""Tests for eCFR regulation ingestion (FR-1 for HTML; design §4).

A tiny hand-written page mirrors the real eCFR structure: div.section → h4 →
top-level paragraph divs (id "p-1005.11(c)") holding <p> blocks.
"""

from pathlib import Path

import pytest

from quillmark_rag.ecfr import read_ecfr
from quillmark_rag.ingest import IngestError, ingest_paths
from tests.conftest import fake_embed

PAGE = """<html><body>
<div class="section" id="1005.2"><h4>§ 1005.2 Definitions.</h4>
  <div id="p-1005.2(a)"><p>( a )</p><p>“Access device” means a card, code, or other means of access.</p></div>
  <div id="p-1005.2(d)"><p>( d ) “Business day” means any day the offices are open.</p></div>
  <p class="citation">[ 76 FR 81023 , Dec. 27, 2011]</p>
</div>
<div class="section" id="1005.11"><h4>§ 1005.11 Procedures for resolving errors.</h4>
  <div id="p-1005.11(c)"><p>( c ) Time limits and extent of investigation —</p>
    <div id="p-1005.11(c)(1)"><p>( 1 ) Ten-day period. Determine whether an error occurred within 10 business days.</p></div>
  </div>
  <p class="citation">[ 76 FR 81023 , Dec. 27, 2011]</p>
</div>
<div class="section" id="1005.35"><h4>§ 1005.35 Reserved note.</h4><p>Short text with no lettered paragraphs.</p>
  <p class="citation">[ 81 FR 84369 ]</p></div>
</body></html>"""

META = """doc_id: CFR-TEST
title: CFPB Regulation E (12 CFR 1005)
version: "eCFR 2026-11-24"
status: Current
effective_date: 2026-11-24
access_level: all_staff
"""


def test_fr1_each_top_level_paragraph_is_a_section():
    names = [name for name, _ in read_ecfr(PAGE)]
    assert names == [
        "§ 1005.2(a) “Access device”",
        "§ 1005.2(d) “Business day”",
        "§ 1005.11(c) Time limits and extent of investigation",
        "§ 1005.35 Reserved note",
    ]


def test_fr1_paragraph_text_keeps_section_heading_and_subparagraphs():
    text = dict(read_ecfr(PAGE))["§ 1005.11(c) Time limits and extent of investigation"]
    assert text.startswith("§ 1005.11 Procedures for resolving errors.")
    assert "(1) Ten-day period." in text      # "( 1 )" spacing cleaned up
    assert "76 FR 81023" not in text          # amendment citations are left out
    short = dict(read_ecfr(PAGE))["§ 1005.35 Reserved note"]
    assert "81 FR 84369" not in short         # also in sections with no lettered paragraphs


def write_files(tmp_path, html=PAGE, meta=META):
    pub = tmp_path / "corpus" / "public"
    pub.mkdir(parents=True)
    (pub / "reg-e.html").write_text(html, encoding="utf-8")
    if meta is not None:
        (pub / "reg-e.meta.yaml").write_text(meta, encoding="utf-8")
    return pub / "reg-e.html"


def test_fr1_html_ingested_with_sidecar_metadata(db, tmp_path):
    path = write_files(tmp_path)
    counts = ingest_paths(db, [path], fake_embed, root=tmp_path)
    assert counts == {"corpus/public/reg-e.html": 4}
    rows = db.execute(
        "SELECT DISTINCT title, version, access_level, status, source FROM policy_chunks WHERE doc_id = 'CFR-TEST'"
    ).fetchall()
    assert rows == [("CFPB Regulation E (12 CFR 1005)", "eCFR 2026-11-24", "all_staff", "Current",
                     "corpus/public/reg-e.html")]


def test_fr1_html_without_sidecar_refused(db, tmp_path):
    path = write_files(tmp_path, meta=None)
    with pytest.raises(IngestError, match="no metadata file reg-e.meta.yaml"):
        ingest_paths(db, [path], fake_embed, root=tmp_path)


def test_fr1_html_sidecar_with_bad_level_refused(db, tmp_path):
    path = write_files(tmp_path, meta=META.replace("all_staff", "public"))
    with pytest.raises(IngestError, match="access_level"):
        ingest_paths(db, [path], fake_embed, root=tmp_path)


def test_q6_long_ids_in_page_markup_are_not_flagged(db, tmp_path):
    # Real eCFR markup is full of long numeric ids; only the visible text is checked.
    html = PAGE.replace('<div class="section" id="1005.2">', '<div class="section" id="1005.2" data-x="12345678901234">')
    path = write_files(tmp_path, html=html)
    assert ingest_paths(db, [path], fake_embed, root=tmp_path)["corpus/public/reg-e.html"] == 4


def test_q6_ssn_in_regulation_text_still_flagged(db, tmp_path):
    html = PAGE.replace("Short text with no lettered paragraphs.", "Example SSN 912-45-6789.")
    path = write_files(tmp_path, html=html)
    with pytest.raises(IngestError, match="SSN-like number"):
        ingest_paths(db, [path], fake_embed, root=tmp_path)
