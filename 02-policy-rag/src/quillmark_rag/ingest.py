"""Ingester: turns approved policy files into rows of policy_chunks (design §3, §4, flow 4).

Where it fits: runs offline, as the table owner, whenever Compliance approves a new
or changed document. Search (and the P1 MCP tool) only ever read what this writes.

Key concepts:
- Metadata on every chunk: the front matter is copied onto each row, so the search
  filter is one WHERE line (FR-1, FR-4).
- Fail loudly: a missing or misspelled front-matter value stops the load with a
  clear error. A silent mistake would hide the document and look like a correct
  "I don't know" for weeks.
- One transaction per file: delete this version's old chunks, insert the new ones,
  and retire other versions if this one is Current (FR-2). A crash rolls it all back.
- The embedder is passed in, so tests use a fake one and never download a model.
"""

import re
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import yaml

REQUIRED_FIELDS = ("doc_id", "title", "version", "status", "effective_date", "access_level")
ACCESS_LEVELS = {"all_staff", "advisor", "compliance"}
STATUSES = {"Current", "Superseded"}
MAX_WORDS = 300  # longest chunk; long sections are split into pieces at paragraph breaks
INTRO_SECTION = "Introduction"  # name for text that comes before the first ## heading

# Requirements §9 Q6: anything that looks like an SSN or a full account number means
# a misfiled document. We report the KIND of match, never the matched value.
SENSITIVE_PATTERNS = {
    "SSN-like number": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "full account number": re.compile(r"\b\d{10,17}\b"),
}

# texts in → one vector per text out. "document" vs "query" matters for bge models.
Embedder = Callable[[list[str], str], list[list[float]]]


class IngestError(Exception):
    """The file can't be loaded as it is. Nothing was written."""


@dataclass(frozen=True)
class Chunk:
    section: str
    chunk_index: int
    text: str


def read_front_matter(raw: str) -> tuple[dict, str]:
    """Split a file into (metadata, body) and check every required field.

    # NOTE: YAML guesses types. `version: 2026.2` without quotes becomes the
    # float 2026.2 (and 2026.10 would become 2026.1). So version must be a string.
    """
    if not raw.startswith("---\n"):
        raise IngestError("missing front matter (file must start with ---)")
    try:
        _, header, body = raw.split("---\n", 2)
    except ValueError:
        raise IngestError("front matter is not closed with ---") from None
    return validate_meta(yaml.safe_load(header) or {}), body


def validate_meta(meta: dict) -> dict:
    """Check every required metadata field (front matter or an HTML sidecar file)."""
    missing = [f for f in REQUIRED_FIELDS if f not in meta or meta[f] in (None, "")]
    if missing:
        raise IngestError(f"missing front-matter fields: {', '.join(missing)}")
    if meta["access_level"] not in ACCESS_LEVELS:
        raise IngestError(f"access_level must be one of {sorted(ACCESS_LEVELS)}, got {meta['access_level']!r}")
    if meta["status"] not in STATUSES:
        raise IngestError(f"status must be one of {sorted(STATUSES)}, got {meta['status']!r}")
    if not isinstance(meta["version"], str):
        raise IngestError(f"version must be quoted text, got {meta['version']!r}")
    if not isinstance(meta["effective_date"], date):
        raise IngestError(f"effective_date must be a date (YYYY-MM-DD), got {meta['effective_date']!r}")
    return meta


def split_sections(body: str) -> list[tuple[str, str]]:
    """Cut the body at each `## ` heading → [(section name, text including its heading)].

    The `# Title` line is dropped (the title is already in its own column). Text
    before the first `## ` becomes the Introduction section, if there is any.
    """
    sections: list[tuple[str, list[str]]] = [(INTRO_SECTION, [])]
    for line in body.splitlines():
        if line.startswith("## "):
            sections.append((line[3:].strip(), [line]))
        elif line.startswith("# ") and sections[-1][0] == INTRO_SECTION:
            continue
        else:
            sections[-1][1].append(line)
    return [(name, "\n".join(lines).strip()) for name, lines in sections if "\n".join(lines).strip()]


def split_long(text: str, max_words: int = MAX_WORDS) -> list[str]:
    """Split one section into pieces of at most ~max_words, at blank lines.

    # NOTE: a table is one paragraph (no blank lines inside it), so it is never
    # cut in half; a half table loses its header row and its meaning. A single
    # paragraph longer than max_words stays whole rather than being cut mid-sentence.
    """
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    pieces: list[str] = []
    current: list[str] = []
    for para in paragraphs:
        if current and len(" ".join(current + [para]).split()) > max_words:
            pieces.append("\n\n".join(current))
            current = []
        current.append(para)
    if current:
        pieces.append("\n\n".join(current))
    return pieces


def find_sensitive(text: str) -> list[str]:
    """Kinds of sensitive data present (e.g. ['SSN-like number']); never the values."""
    return [kind for kind, pattern in SENSITIVE_PATTERNS.items() if pattern.search(text)]


def build_chunks(sections: list[tuple[str, str]]) -> list[Chunk]:
    chunks = []
    for section, text in sections:
        for index, piece in enumerate(split_long(text)):
            chunks.append(Chunk(section=section, chunk_index=index, text=piece))
    return chunks


def _vector_literal(vector: list[float]) -> str:
    # pgvector accepts '[0.1,0.2,...]' cast to ::vector, so no extra library is needed.
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"


def ingest_text(conn, raw: str, source: str, embed: Embedder) -> int:
    """Load one Markdown document. Returns the number of chunks stored."""
    meta, body = read_front_matter(raw)
    return store_document(conn, meta, split_sections(body), source, embed)


def ingest_html(conn, html: str, meta_yaml: str, source: str, embed: Embedder) -> int:
    """Load one eCFR regulation page, with its metadata from the sidecar file."""
    from quillmark_rag.ecfr import read_ecfr

    meta = validate_meta(yaml.safe_load(meta_yaml) or {})
    return store_document(conn, meta, read_ecfr(html), source, embed)


def store_document(conn, meta: dict, sections: list[tuple[str, str]], source: str, embed: Embedder) -> int:
    """Check, embed and store one document's sections. Returns the number of chunks.

    Everything is checked BEFORE the transaction starts, so a bad file never
    touches the chunks already in the table, and the transaction stays short
    (embedding is slow; an open transaction holds locks searches may wait on).
    """
    # Check the text staff could see, not raw HTML (page markup is full of long ids).
    found = find_sensitive("\n".join(text for _, text in sections))
    if found:
        # PROD: also notify Compliance (requirements §9 Q6); the message names the
        # file and the kind of match only, so it can be logged safely.
        raise IngestError(f"{source}: contains {', '.join(found)}; not loaded, flag to Compliance")
    chunks = build_chunks(sections)
    if not chunks:
        raise IngestError(f"{source}: no text after the front matter")

    # Embed the title + section with the text: "Table 4: Overdraft and returned
    # items" carries meaning the table rows alone don't.
    vectors = embed([f"{meta['title']}\n{c.text}" for c in chunks], "document")
    if len(vectors) != len(chunks):
        raise IngestError(f"{source}: embedder returned {len(vectors)} vectors for {len(chunks)} chunks")

    with conn.transaction():
        if meta["status"] == "Current":
            # An old file accidentally marked Current must not retire a newer version.
            newer = conn.execute(
                "SELECT version FROM policy_chunks WHERE doc_id = %s AND status = 'Current' "
                "AND version <> %s AND effective_date > %s LIMIT 1",
                (meta["doc_id"], meta["version"], meta["effective_date"]),
            ).fetchone()
            if newer:
                raise IngestError(
                    f"{source}: marked Current, but version {newer[0]} of {meta['doc_id']} "
                    "is Current with a later effective date"
                )
        conn.execute(
            "DELETE FROM policy_chunks WHERE doc_id = %s AND version = %s",
            (meta["doc_id"], meta["version"]),
        )
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO policy_chunks (doc_id, source, title, version, effective_date, section,"
                " chunk_index, chunk_text, embedding, access_level, status)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s)",
                [
                    (meta["doc_id"], source, meta["title"], meta["version"], meta["effective_date"],
                     c.section, c.chunk_index, c.text, _vector_literal(v), meta["access_level"], meta["status"])
                    for c, v in zip(chunks, vectors)
                ],
            )
        if meta["status"] == "Current":
            # FR-2 + Marcus: a new version supersedes the old one the same day.
            # The code does it every time; a person could forget, silently.
            conn.execute(
                "UPDATE policy_chunks SET status = 'Superseded' "
                "WHERE doc_id = %s AND version <> %s AND status = 'Current'",
                (meta["doc_id"], meta["version"]),
            )
    return len(chunks)


def check_one_current_per_doc(metas: Iterable[tuple[str, dict]]) -> None:
    """Refuse a batch where two files both claim Current for the same doc_id (design §4)."""
    current: dict[str, str] = {}
    for source, meta in metas:
        if meta["status"] != "Current":
            continue
        if meta["doc_id"] in current:
            raise IngestError(
                f"{current[meta['doc_id']]} and {source} both claim Current for {meta['doc_id']}; nothing loaded"
            )
        current[meta["doc_id"]] = source


def sidecar_for(path: Path) -> Path:
    """reg-e-12cfr1005.html → reg-e-12cfr1005.meta.yaml"""
    return path.with_name(path.stem + ".meta.yaml")


def ingest_paths(conn, paths: list[Path], embed: Embedder, root: Path | None = None) -> dict[str, int]:
    """Load Markdown and eCFR HTML files. Checks the whole batch first, then loads file by file."""
    jobs = []  # (source, meta, loader)
    for path in sorted(paths):
        # resolve() turns both into full paths, so 'corpus/x.md' and '/home/.../corpus/x.md' compare.
        source = str(path.resolve().relative_to(root.resolve())) if root else str(path)
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() in (".html", ".htm"):
            side = sidecar_for(path)
            if not side.exists():
                raise IngestError(f"{source}: no metadata file {side.name} next to it; nothing loaded")
            meta_yaml = side.read_text(encoding="utf-8")
            meta = validate_meta(yaml.safe_load(meta_yaml) or {})
            jobs.append((source, meta, lambda c, t=text, m=meta_yaml, s=source: ingest_html(c, t, m, s, embed)))
        else:
            meta, _ = read_front_matter(text)
            jobs.append((source, meta, lambda c, t=text, s=source: ingest_text(c, t, s, embed)))
    check_one_current_per_doc((source, meta) for source, meta, _ in jobs)
    # Superseded files first, so a Current file loaded in the same run always wins.
    jobs.sort(key=lambda j: j[1]["status"] == "Current")
    return {source: load(conn) for source, _, load in jobs}


def main() -> None:
    """CLI: `uv run quillmark-ingest corpus/internal corpus/public` (as the table owner)."""
    import os

    import psycopg

    from quillmark_rag.embed import local_embedder

    if len(sys.argv) < 2:
        sys.exit("usage: quillmark-ingest <folders, .md or .html files>...")
    paths: list[Path] = []
    for arg in sys.argv[1:]:
        p = Path(arg)
        paths.extend(sorted([*p.glob("*.md"), *p.glob("*.html")]) if p.is_dir() else [p])
    paths = [p for p in paths if p.name.lower() != "readme.md"]

    dsn = os.environ.get("QUILLMARK_RAG_ADMIN_DB_URL", "postgresql://quillmark:quillmark@localhost:5432/quillmark")  # local Docker only
    try:
        conn = psycopg.connect(dsn, connect_timeout=3)
    except psycopg.OperationalError:
        # PROD: never print the DSN or the driver's message; both can contain the password.
        info = psycopg.conninfo.conninfo_to_dict(dsn)
        sys.exit(
            f"ingest refused: can't reach the database at {info.get('host', '?')}:{info.get('port', '5432')}. "
            "Is Docker running? Try: docker start quillmark-db"
        )
    with conn:
        try:
            counts = ingest_paths(conn, paths, local_embedder(), root=Path.cwd())
        except IngestError as exc:
            sys.exit(f"ingest refused: {exc}")
    for source, n in counts.items():
        print(f"{n:3d} chunks  {source}")
    print(f"{sum(counts.values())} chunks from {len(counts)} files")
