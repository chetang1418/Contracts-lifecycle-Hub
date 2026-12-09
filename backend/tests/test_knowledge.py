"""Knowledge layer: chunking, embeddings and vector search (pgvector on Postgres), filtered by contract."""
import pytest
from sqlalchemy import text

from app.knowledge import HashingEmbedder, chunk_text, index_document, search
from app.models import DocumentChunk


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b))


class TestChunking:
    def test_short_text_is_one_chunk(self):
        assert chunk_text("Hello world.") == ["Hello world."]

    def test_long_text_is_split_with_overlap(self):
        paragraphs = [f"Paragraph {i}. " + "word " * 60 for i in range(20)]
        chunks = chunk_text("\n\n".join(paragraphs), size=800, overlap=150)
        assert len(chunks) > 3
        assert all(len(c) <= 950 for c in chunks)
        assert "Paragraph 0" in chunks[0] and "Paragraph 19" in chunks[-1]

    def test_blank_text_gives_no_chunks(self):
        assert chunk_text("   \n ") == []


class TestEmbeddings:
    def test_vectors_are_normalised_and_fixed_size(self):
        [v] = HashingEmbedder(dim=512).embed(["route optimisation dashboard"])
        assert len(v) == 512
        assert abs(cosine(v, v) - 1.0) < 1e-6

    def test_related_text_scores_higher_than_unrelated(self):
        e = HashingEmbedder()
        q, near, far = e.embed(["weekly delivery dashboard",
                                "Weekly on-time delivery performance dashboard",
                                "Mutual non-disclosure of confidential information"])
        assert cosine(q, near) > cosine(q, far)


class TestIndexAndSearch:
    def test_search_only_returns_chunks_from_permitted_contracts(self, app, db, make_contract, upload):
        e = app.state.embedder
        mine = make_contract(title="Mine")
        theirs = make_contract(who="legal", title="Theirs")
        index_document(db, e, mine["id"], None, "Deliverable: weekly on-time delivery dashboard for Contoso.")
        index_document(db, e, theirs["id"], None, "Deliverable: weekly on-time delivery dashboard for Globex.")
        db.commit()

        hits = search(db, e, "delivery dashboard", contract_ids=[mine["id"]], k=5)
        assert [h.contract_id for h in hits] == [mine["id"]]
        assert "Contoso" in hits[0].text
        assert search(db, e, "delivery dashboard", contract_ids=[], k=5) == []

    def test_reindexing_a_version_replaces_its_chunks(self, app, db, make_contract, upload):
        e = app.state.embedder
        c = make_contract()
        v = upload(c["id"]).json()
        index_document(db, e, c["id"], v["id"], "first text")
        index_document(db, e, c["id"], v["id"], "second text")
        db.commit()
        assert [x.text for x in db.query(DocumentChunk).filter_by(version_id=v["id"])] == ["second text"]

    def test_most_relevant_chunk_ranks_first(self, app, db, make_contract):
        e = app.state.embedder
        c = make_contract()
        index_document(db, e, c["id"], None,
                       "Payment terms are Net 30 days.\n\n" + "filler " * 200 +
                       "\n\nThe supplier will deliver a route optimisation model.")
        db.commit()
        hits = search(db, e, "route optimisation model", contract_ids=[c["id"]], k=2)
        assert "route optimisation model" in hits[0].text

    def test_postgres_stores_embeddings_in_pgvector(self, app, db):
        if db.bind.dialect.name != "postgresql":
            pytest.skip("pgvector check runs on PostgreSQL only")
        udt = db.execute(text("select udt_name from information_schema.columns "
                              "where table_name='document_chunks' and column_name='embedding'")).scalar()
        assert udt == "vector"
