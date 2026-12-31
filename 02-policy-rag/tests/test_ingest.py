"""Tests for the ingester (design §2 rows FR-1, FR-2, Q6; §4 constraints).

Test names carry requirement IDs so P5 can trace coverage. Expected values are
written by hand from the tiny documents below, never computed by the code under test.
"""

from pathlib import Path

import psycopg
import pytest

from quillmark_rag.ingest import (
    ingest_paths,
    IngestError,
    check_one_current_per_doc,
    ingest_text,
    read_front_matter,
    split_long,
)
from tests.conftest import fake_embed


def doc(version="2026.2", status="Current", effective="2026-10-01", access="advisor",
        sections=("## Fees\nThe wire fee is $30.", "## Waivers\nPremier accounts pay nothing."),
        doc_id="TEST-001", extra=""):
    body = "\n\n".join(sections)
    return (f"---\ndoc_id: {doc_id}\ntitle: Test Policy\nversion: \"{version}\"\nstatus: {status}\n"
            f"effective_date: {effective}\naccess_level: {access}\n{extra}---\n\n# Test Policy\n\n{body}\n")


def rows(conn, doc_id="TEST-001"):
    return conn.execute(
        "SELECT section, chunk_index, title, version, effective_date::text, access_level, status, source"
        " FROM policy_chunks WHERE doc_id = %s ORDER BY version, section, chunk_index",
        (doc_id,),
    ).fetchall()


# ---------- FR-1: metadata on every chunk ----------

def test_fr1_metadata_on_every_chunk(db):
    n = ingest_text(db, doc(), "corpus/internal/test.md", fake_embed)
    assert n == 2
    assert rows(db) == [
        ("Fees", 0, "Test Policy", "2026.2", "2026-10-01", "advisor", "Current", "corpus/internal/test.md"),
        ("Waivers", 0, "Test Policy", "2026.2", "2026-10-01", "advisor", "Current", "corpus/internal/test.md"),
    ]


def test_fr1_intro_text_becomes_its_own_section(db):
    ingest_text(db, doc(sections=("Read this first.", "## Fees\nThe wire fee is $30.")), "t.md", fake_embed)
    assert [r[0] for r in rows(db)] == ["Fees", "Introduction"]


def test_fr1_keyword_index_filled_from_text(db):
    ingest_text(db, doc(), "t.md", fake_embed)
    hits = db.execute(
        "SELECT section FROM policy_chunks WHERE doc_id = 'TEST-001'"
        " AND search_text @@ plainto_tsquery('english', 'waiver')"
    ).fetchall()
    assert hits == [("Waivers",)]  # 'waiver' matches 'Waivers' after stemming


@pytest.mark.parametrize("bad, message", [
    (doc(access="all-staff"), "access_level"),
    (doc(access="Compliance"), "access_level"),
    (doc(status="current"), "status"),
    (doc().replace('version: "2026.2"', "version: 2026.2"), "version must be quoted"),
    (doc().replace("effective_date: 2026-10-01\n", ""), "effective_date"),
])
def test_fr1_bad_front_matter_refused_and_nothing_written(db, bad, message):
    with pytest.raises(IngestError, match=message):
        ingest_text(db, bad, "t.md", fake_embed)
    assert rows(db) == []


# ---------- FR-2: re-ingest ----------

def test_fr2_same_version_reload_replaces_chunks(db):
    ingest_text(db, doc(), "t.md", fake_embed)
    ingest_text(db, doc(sections=("## Fees\nThe wire fee is now $35.",)), "t.md", fake_embed)
    assert [r[0] for r in rows(db)] == ["Fees"]  # the removed Waivers section is gone


def test_fr2_new_version_supersedes_old(db):
    ingest_text(db, doc(), "t.md", fake_embed)
    ingest_text(db, doc(version="2027.1", effective="2027-01-01"), "t.md", fake_embed)
    assert [(r[3], r[6]) for r in rows(db)] == [
        ("2026.2", "Superseded"), ("2026.2", "Superseded"),
        ("2027.1", "Current"), ("2027.1", "Current"),
    ]


def test_fr2_loading_a_superseded_file_leaves_current_alone(db):
    ingest_text(db, doc(), "t.md", fake_embed)
    ingest_text(db, doc(version="2026.1", status="Superseded", effective="2026-03-01"), "old.md", fake_embed)
    assert {(r[3], r[6]) for r in rows(db)} == {("2026.1", "Superseded"), ("2026.2", "Current")}


def test_fr2_old_file_wrongly_marked_current_is_refused(db):
    ingest_text(db, doc(), "t.md", fake_embed)
    with pytest.raises(IngestError, match="later effective date"):
        ingest_text(db, doc(version="2026.1", effective="2026-03-01"), "old.md", fake_embed)
    assert {(r[3], r[6]) for r in rows(db)} == {("2026.2", "Current")}  # untouched


def test_fr2_two_current_files_in_one_batch_refused():
    with pytest.raises(IngestError, match="both claim Current"):
        check_one_current_per_doc([("a.md", read_front_matter(doc())[0]),
                                   ("b.md", read_front_matter(doc(version="2027.1"))[0])])


def test_fr2_duplicate_chunk_rejected_by_database(db):
    insert = ("INSERT INTO policy_chunks (doc_id, source, title, version, effective_date, section,"
              " chunk_index, chunk_text, embedding, access_level, status) VALUES"
              " ('TEST-001','t.md','T','1','2026-01-01','Fees',0,'x', %s::vector,'all_staff','Current')")
    vec = "[" + ",".join(["0"] * 383 + ["1"]) + "]"
    db.execute(insert, (vec,))
    with pytest.raises(psycopg.errors.UniqueViolation):
        db.execute(insert, (vec,))


def test_db_check_rejects_misspelled_access_level(db):
    vec = "[" + ",".join(["0"] * 383 + ["1"]) + "]"
    with pytest.raises(psycopg.errors.CheckViolation):
        db.execute(
            "INSERT INTO policy_chunks (doc_id, source, title, version, effective_date, section,"
            " chunk_index, chunk_text, embedding, access_level, status) VALUES"
            " ('TEST-001','t.md','T','1','2026-01-01','Fees',0,'x', %s::vector,'Compliance','Current')",
            (vec,),
        )


# ---------- Q6: sensitive data in a document ----------

def test_q6_ssn_in_document_refused_without_echoing_it(db):
    bad = doc(sections=("## Case\nCustomer SSN 912-45-6789 was reviewed.",))
    with pytest.raises(IngestError) as err:
        ingest_text(db, bad, "t.md", fake_embed)
    assert "SSN-like number" in str(err.value)
    assert "912-45-6789" not in str(err.value)
    assert rows(db) == []


def test_q6_bad_reload_keeps_the_good_chunks(db):
    ingest_text(db, doc(), "t.md", fake_embed)
    with pytest.raises(IngestError):
        ingest_text(db, doc(sections=("## Fees\nAccount 1234567890123 fee.",)), "t.md", fake_embed)
    assert [r[0] for r in rows(db)] == ["Fees", "Waivers"]


def test_q6_money_and_dates_are_not_flagged(db):
    ok = doc(sections=("## Fees\nOverdraft $32 per item, at most 3 per day, effective 2026-10-01; 45 days to resolve.",))
    assert ingest_text(db, ok, "t.md", fake_embed) == 1


# ---------- chunking ----------

def test_split_long_never_cuts_a_table():
    table = "| A | B |\n|---|---|\n" + "\n".join(f"| row {i} | value {i} |" for i in range(80))
    text = "Intro paragraph here.\n\n" + table + "\n\nClosing note."
    pieces = split_long(text, max_words=50)
    assert sum(1 for p in pieces if "| row 0 |" in p) == 1
    table_piece = next(p for p in pieces if "| row 0 |" in p)
    assert "| row 79 |" in table_piece  # the whole table stayed in one piece


def test_split_long_splits_at_paragraphs():
    text = "\n\n".join(["word " * 40] * 3)  # three 40-word paragraphs
    assert len(split_long(text, max_words=100)) == 2  # 40+40 fit, the third starts a new piece


def test_fr1_source_is_relative_path_even_when_given_relative_paths(db, tmp_path, monkeypatch):
    # The CLI passes relative paths (corpus/internal/x.md) and an absolute root (cwd).
    (tmp_path / "corpus").mkdir()
    (tmp_path / "corpus" / "t.md").write_text(doc(), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    ingest_paths(db, [Path("corpus/t.md")], fake_embed, root=Path.cwd())
    assert {r[7] for r in rows(db)} == {"corpus/t.md"}
