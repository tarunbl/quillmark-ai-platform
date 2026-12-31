"""Local embedding model (decisions.md 2026-11-27): text in, 384 numbers out.

Where it fits: the ingester embeds chunks with it, and Search embeds each
question with the SAME model, so the numbers are comparable.

Key concept: runs on our own machine (fastembed, ONNX, CPU), so neither documents
nor staff questions leave Quillmark to be embedded (Grace's customer-data rule).
The model files (~130 MB) download once, on first use, then are cached.
"""

from functools import lru_cache

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384  # must match vector(384) in db/001_policy_chunks.sql


@lru_cache(maxsize=1)
def _model():
    from fastembed import TextEmbedding  # imported here so tests never load it

    return TextEmbedding(MODEL_NAME)


def local_embedder():
    """Returns embed(texts, kind) where kind is "document" or "query".

    # NOTE: bge models are trained with a short instruction in front of questions
    # (not documents). fastembed's query_embed adds it for us.
    """

    def embed(texts: list[str], kind: str) -> list[list[float]]:
        model = _model()
        vectors = model.query_embed(texts) if kind == "query" else model.embed(texts)
        out = [list(map(float, v)) for v in vectors]
        if out and len(out[0]) != DIMENSIONS:
            raise RuntimeError(f"{MODEL_NAME} returned {len(out[0])} dimensions, expected {DIMENSIONS}")
        return out

    return embed
