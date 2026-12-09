"""Knowledge layer: contract documents split into passages, embedded and searched by similarity.

Vector store: pgvector inside the existing PostgreSQL database (free; supported by Neon and
Cloud SQL), so access control is a plain SQL filter on contract id. On SQLite (tests) the same
search runs in Python.

Embeddings: HashingEmbedder is a free, dependency-free feature-hashing model (no download, no
API). It matches on shared words and phrases, which suits contract questions. A neural model
(e.g. a sentence-transformer or Gemini embeddings) can be plugged in behind the same interface;
chunks record which embedder produced them, so mixing never happens.
"""
import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import delete, select, text as sql_text
from sqlalchemy.orm import Session

from .models import DocumentChunk

STOPWORDS = set("""a an and are as at be been but by can could did do does for from had has have how i if in into is it
its me my no not of on or our shall should so such that the their them then there these they this to was we were what
when where which who will with would you your yours any all also may must per via upon""".split())


class Embedder(Protocol):
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [_stem(w) for w in words if w not in STOPWORDS and (len(w) > 1 or w.isdigit())]


class HashingEmbedder:
    def __init__(self, dim: int = 512):
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _bucket(self, feature: str) -> tuple[int, float]:
        h = int.from_bytes(hashlib.blake2b(feature.encode(), digest_size=8).digest(), "big")
        return h % self.dim, (1.0 if (h >> 63) & 1 else -1.0)

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            toks = tokens(text)
            feats = Counter(toks)
            feats.update({f"{a}_{b}": 0.5 for a, b in zip(toks, toks[1:])})
            vec = [0.0] * self.dim
            for feat, count in feats.items():
                i, sign = self._bucket(feat)
                vec[i] += sign * (1.0 + math.log(count) if count >= 1 else count)
            norm = math.sqrt(sum(x * x for x in vec)) or 1.0
            out.append([x / norm for x in vec])
        return out


def chunk_text(text: str, size: int = 800, overlap: int = 150) -> list[str]:
    paragraphs = [re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]  # keep line breaks
    pieces: list[str] = []
    for p in paragraphs:
        if not p:
            continue
        while len(p) > size:  # split oversized paragraphs at a word boundary
            cut = p.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            pieces.append(p[:cut].strip())
            p = p[cut:].strip()
        pieces.append(p)

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + 2 + len(piece) > size:
            chunks.append(current)
            tail = current[-overlap:]
            tail = tail[tail.find(" ") + 1:] if " " in tail else tail
            current = f"{tail} {piece}" if overlap and len(tail) + 1 + len(piece) <= size + overlap else piece
        else:
            current = f"{current}\n\n{piece}" if current else piece
    if current:
        chunks.append(current)
    return chunks


def index_document(db: Session, embedder: Embedder, contract_id: int, version_id: int | None, text: str) -> int:
    """(Re)index one document. Does not commit: the caller owns the transaction."""
    stmt = delete(DocumentChunk).where(DocumentChunk.contract_id == contract_id)
    stmt = stmt.where(DocumentChunk.version_id == version_id) if version_id is not None \
        else stmt.where(DocumentChunk.version_id.is_(None))
    db.execute(stmt)
    chunks = chunk_text(text)
    if not chunks:
        return 0
    for i, (chunk, vector) in enumerate(zip(chunks, embedder.embed(chunks))):
        db.add(DocumentChunk(contract_id=contract_id, version_id=version_id, chunk_index=i, text=chunk,
                             embedder=embedder.name, embedding=vector))
    db.flush()
    return len(chunks)


@dataclass
class ChunkHit:
    contract_id: int
    version_id: int | None
    text: str
    score: float


def search(db: Session, embedder: Embedder, query: str, contract_ids: list[int], k: int = 6) -> list[ChunkHit]:
    """Most similar passages, restricted to `contract_ids` (the caller's permitted contracts)."""
    if not contract_ids or not query.strip():
        return []
    [qv] = embedder.embed([query])
    if db.bind.dialect.name == "postgresql":
        literal = "[" + ",".join(f"{x:.6f}" for x in qv) + "]"
        rows = db.execute(sql_text(
            "SELECT contract_id, version_id, text, 1 - (embedding <=> CAST(:q AS vector)) AS score "
            "FROM document_chunks WHERE contract_id = ANY(:ids) AND embedder = :e "
            "ORDER BY embedding <=> CAST(:q AS vector) LIMIT :k"),
            {"q": literal, "ids": list(contract_ids), "e": embedder.name, "k": k}).all()
        return [ChunkHit(r.contract_id, r.version_id, r.text, float(r.score)) for r in rows]

    rows = db.execute(select(DocumentChunk).where(DocumentChunk.contract_id.in_(contract_ids),
                                                  DocumentChunk.embedder == embedder.name)).scalars().all()
    scored = [ChunkHit(r.contract_id, r.version_id, r.text, sum(a * b for a, b in zip(qv, r.embedding)))
              for r in rows]
    return sorted(scored, key=lambda h: h.score, reverse=True)[:k]
