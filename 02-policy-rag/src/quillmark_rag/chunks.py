"""RetrievedChunk: what Search hands to the Answerer (design §3).

Where it fits: Search returns a list of these (top 8, already filtered by role and
Current status); the Answerer builds its prompt and its citations from them.
Kept in its own module so Search and the Answerer agree on one shape.
"""

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: int
    doc_id: str
    title: str
    version: str
    effective_date: date
    section: str
    text: str
    score: float  # merged search score; higher = better match

    def citation(self) -> str:
        """What staff see: 'Quillmark Fee Schedule, Table 4: Overdraft and returned items (effective 2026-10-01)'."""
        return f"{self.title}, {self.section} (effective {self.effective_date.isoformat()})"
