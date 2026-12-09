"""SOW import: extract a draft (nothing saved), a person validates, then save creates the contract."""
import json
from pathlib import Path

import pytest

from app.models import AuditLog, Contract, DocumentChunk

FIX = Path(__file__).parent / "fixtures"


def extract(client, auth, name="sow_text.pdf", mime="application/pdf", who="requester"):
    return client.post("/api/sow/extract", files={"file": (name, (FIX / name).read_bytes(), mime)},
                       headers=auth(who))


def test_extract_returns_a_draft_and_saves_nothing(client, auth, db):
    r = extract(client, auth)
    assert r.status_code == 200, r.text
    draft = r.json()
    assert draft["method"] == "pdf-text"
    assert draft["fields"]["title"]["value"] == "Northwind Freight Route Optimisation"
    assert draft["fields"]["value"]["value"] == "75000.00"
    assert draft["fields"]["start_date"]["value"] == "2027-01-01"
    assert len(draft["deliverables"]) == 3
    assert "Total Fees" in draft["text_preview"]
    assert db.query(Contract).count() == 0                       # human in the loop: nothing persisted yet


def test_extract_rejects_unsupported_files(client, auth):
    r = client.post("/api/sow/extract", files={"file": ("x.exe", b"MZ", "application/octet-stream")},
                    headers=auth("requester"))
    assert r.status_code == 415


@pytest.mark.slow
def test_extract_scanned_sow_uses_ocr(client, auth):
    draft = extract(client, auth, "sow_scanned.pdf").json()
    assert draft["method"] == "ocr"
    assert draft["fields"]["title"]["value"] == "Warehouse Robotics Pilot"
    assert draft["fields"]["value"]["value"] == "42500.00"


def confirm(client, auth, data: dict, who="requester"):
    return client.post("/api/sow/confirm",
                       files={"file": ("sow_text.pdf", (FIX / "sow_text.pdf").read_bytes(), "application/pdf")},
                       data={"data": json.dumps(data)}, headers=auth(who))


VALIDATED = {
    "title": "Northwind Route Optimisation (validated)",
    "counterparty_name": "Northwind Freight plc",
    "value": "75000.00", "currency": "GBP",
    "start_date": "2027-01-01", "end_date": "2027-12-31",
    "notice_period_days": 60, "payment_terms": "Net 30 days from invoice",
    "deliverables": ["Route optimisation model", "Weekly dashboard", "Handover report"],
    "edited_fields": ["title"],
    "reviewed": True,
}


def test_confirm_creates_draft_contract_with_document_and_knowledge(client, auth, db):
    r = confirm(client, auth, VALIDATED)
    assert r.status_code == 201, r.text
    c = r.json()
    assert (c["title"], c["contract_type"], c["status"]) == ("Northwind Route Optimisation (validated)", "sow", "draft")
    assert c["counterparty"]["name"] == "Northwind Freight plc"
    assert c["value"] == "75000.00" and c["notice_period_days"] == 60
    assert [v["filename"] for v in c["versions"]] == ["sow_text.pdf"]
    assert db.query(DocumentChunk).filter_by(contract_id=c["id"]).count() >= 1

    obligations = client.get(f"/api/contracts/{c['id']}/obligations", headers=auth("requester")).json()
    assert [o["description"] for o in obligations] == [f"Deliverable: {d}" for d in VALIDATED["deliverables"]]

    audit = db.query(AuditLog).filter_by(entity_id=c["id"], action="created_from_sow").one()
    assert audit.details["edited_fields"] == ["title"] and audit.details["extraction_method"] == "pdf-text"


def test_confirm_requires_human_review(client, auth, db):
    r = confirm(client, auth, {**VALIDATED, "reviewed": False})
    assert r.status_code == 422
    assert db.query(Contract).count() == 0


def test_confirm_reuses_existing_counterparty(client, auth):
    cp = client.post("/api/counterparties", json={"name": "Northwind Freight plc"}, headers=auth("legal")).json()
    c = confirm(client, auth, VALIDATED).json()
    assert c["counterparty"]["id"] == cp["id"]


def test_assistant_answers_from_the_imported_sow_only_for_permitted_users(app, client, auth):
    from tests.test_assistant import FakeLLM
    from app.services.assistant import REFUSAL
    app.state.llm = FakeLLM()
    confirm(client, auth, VALIDATED)
    client.post("/api/users", json={"email": "other@example.com", "full_name": "Other Person",
                                    "role": "requester", "password": "password"}, headers=auth("admin"))

    r = client.post("/api/assistant/chat", json={"message": "What does the scope say about empty running miles?"},
                    headers=auth("requester")).json()
    assert r["refused"] is False and "empty running miles" in app.state.llm.prompt

    r = client.post("/api/assistant/chat", json={"message": "What is in the Northwind route optimisation SOW?"},
                    headers=auth("other@example.com")).json()
    assert r["answer"] == REFUSAL
