"""Reads a regulation page saved from eCFR (HTML) into sections the ingester can store.

Where it fits: the ingester calls this for `corpus/public/*.html`. The metadata
(doc_id, title, access level...) can't live inside the regulation's HTML, so it
sits in a small sidecar file next to it: `reg-e-12cfr1005.meta.yaml`.

Key concept: chunk along the regulation's own structure. Each top-level paragraph,
e.g. "§ 1005.11(c) Time limits and extent of investigation", becomes one section, so a
citation points staff to the exact paragraph (FR-5), and the eval's expected section
("1005.11(c)") can be checked directly.

Scope (decisions.md 2026-11-27): the rule text only. Appendices and the Official
Interpretations (Supplement I) are skipped for the pilot.
"""

import re

from bs4 import BeautifulSoup

_SPACED_LABEL = re.compile(r"\(\s*([0-9A-Za-z]+)\s*\)")  # "( c )" → "(c)"


def _clean(text: str) -> str:
    text = _SPACED_LABEL.sub(r"(\1)", text)
    return re.sub(r"\s+", " ", text).strip()


def _paragraph_text(div) -> str:
    """All the <p> text inside one paragraph div, one block per <p>.

    Blank lines between blocks let split_long cut a very long paragraph at its
    sub-paragraphs ((1), (2), (i)...) instead of mid-sentence.
    """
    blocks = [_clean(p.get_text(" ")) for p in div.find_all("p")]
    blocks = [b for b in blocks if b]
    return "\n\n".join(blocks) if blocks else _clean(div.get_text(" "))


def _heading_of(text: str) -> str:
    """A short name for a paragraph, from its first words.

    '(c) Time limits and extent of investigation — (1) ...' → 'Time limits and extent of investigation'
    '(e) “Consumer” means a natural person.'                → '“Consumer”'   (definitions: the term)
    '(a)' then '“Access device” means ...'                  → '“Access device”' (label on its own line)
    """
    blocks = [re.sub(r"^\([0-9A-Za-z]+\)\s*", "", b) for b in text.split("\n\n")]
    head = next((b for b in blocks if b), "")
    term = re.match(r"^(“[^”]{1,80}”)", head)
    if term:
        return term.group(1)
    head = re.split(r"\s+—\s+|\.\s|\.$", head, maxsplit=1)[0]
    return head.rstrip(" .—")[:80]


def read_ecfr(html: str) -> list[tuple[str, str]]:
    """→ [(section, text)], one per top-level paragraph of each § section.

    A § section with no lettered paragraphs (e.g. a short definition section)
    becomes one section named after its heading.
    """
    soup = BeautifulSoup(html, "html.parser")
    out: list[tuple[str, str]] = []
    for sec in soup.select("div.section"):
        number = sec.get("id", "")  # e.g. "1005.11"
        h = sec.find(["h4", "h3", "h2"])
        sec_heading = _clean(h.get_text(" ")) if h else f"§ {number}"
        paragraphs = [d for d in sec.find_all("div", recursive=False) if (d.get("id") or "").startswith("p-")]
        if not paragraphs:
            body = "\n\n".join(
                _clean(p.get_text(" ")) for p in sec.find_all("p")
                if "citation" not in (p.get("class") or [])
            )
            if body:
                out.append((sec_heading.rstrip("."), f"{sec_heading}\n\n{body}"))
            continue
        for div in paragraphs:
            label = div["id"][2:]  # "p-1005.11(c)" → "1005.11(c)"
            text = _paragraph_text(div)
            section = f"§ {label} {_heading_of(text)}".strip()
            # Keep the § heading in the text: "§ 1005.11 Procedures for resolving errors"
            # tells the embedder and the reader what (c) belongs to.
            out.append((section, f"{sec_heading}\n\n{text}"))
    return out
