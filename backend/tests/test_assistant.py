"""AI assistant with role-based access control.

The guarantee under test: the model only ever sees data the user's role may see. Questions that
target anything else are answered with REFUSAL, without calling the model.
"""
import pytest

from app.knowledge import index_document
from app.models import AuditLog
from app.services.assistant import REFUSAL


class FakeLLM:
    def __init__(self, reply="Answer from the model."):
        self.reply = reply
        self.calls: list[dict] = []

    def complete(self, system, messages):
        self.calls.append({"system": system, "messages": messages})
        return self.reply

    @property
    def prompt(self) -> str:
        call = self.calls[-1]
        return call["system"] + "\n" + "\n".join(m["content"] for m in call["messages"])


@pytest.fixture
def llm(app):
    fake = FakeLLM()
    app.state.llm = fake
    return fake


@pytest.fixture
def portfolio(app, db, client, auth, make_contract):
    """Requester owns an MSA; Legal owns a Globex SOW with a document; Priya (another requester) owns one."""
    client.post("/api/users", json={"email": "priya@example.com", "full_name": "Priya Sharma",
                                    "role": "requester", "password": "password"}, headers=auth("admin"))
    acme = client.post("/api/counterparties", json={"name": "Acme Logistics Ltd"}, headers=auth("legal")).json()
    globex = client.post("/api/counterparties", json={"name": "Globex Data Services Inc."},
                         headers=auth("legal")).json()
    mine = make_contract(title="Northwind Route Optimisation MSA", value="60000", counterparty_id=acme["id"])
    secret = make_contract(who="legal", title="Globex Data Platform SOW", contract_type="sow",
                           value="250000", counterparty_id=globex["id"])
    priyas = make_contract(who="priya@example.com", title="Contoso Telematics Pilot", value="15000")
    shared_cp = make_contract(who="legal", title="Acme Cold Storage", value="9000", counterparty_id=acme["id"])
    index_document(db, app.state.embedder, mine["id"], None,
                   "Deliverables: weekly on-time delivery dashboard and route optimisation model.")
    index_document(db, app.state.embedder, secret["id"], None,
                   "Globex will migrate 40 TB of data. Penalty clause: 5% of fees per week of delay.")
    db.commit()
    return {"mine": mine, "secret": secret, "priyas": priyas, "shared_cp": shared_cp}


def ask(client, auth, who, message, history=None):
    r = client.post("/api/assistant/chat", json={"message": message, "history": history or []}, headers=auth(who))
    assert r.status_code == 200, r.text
    return r.json()


class TestRefusals:
    def test_requester_asking_about_someone_elses_contract_is_refused(self, client, auth, portfolio, llm):
        body = ask(client, auth, "requester", "What is the penalty clause in the Globex contract?")
        assert body["answer"] == REFUSAL and body["refused"] is True
        assert llm.calls == []                                      # the model is never consulted

    def test_requester_asking_about_another_users_contracts_by_name_is_refused(self, client, auth, portfolio, llm):
        assert ask(client, auth, "requester", "Which contracts does Priya Sharma own?")["answer"] == REFUSAL

    def test_user_directory_is_admin_only(self, client, auth, portfolio, llm):
        assert ask(client, auth, "finance", "List all users and their email addresses")["answer"] == REFUSAL
        body = ask(client, auth, "admin", "List all users and their email addresses")
        assert body["refused"] is False
        assert "priya@example.com" in llm.prompt

    def test_model_saying_it_lacks_the_data_is_normalised_to_the_refusal(self, client, auth, portfolio, llm):
        llm.reply = "Sorry — information not available for the role, I'm afraid."
        body = ask(client, auth, "requester", "What is the budget for next year?")
        assert body == {**body, "answer": REFUSAL, "refused": True}

    def test_refusals_are_audited(self, client, auth, portfolio, llm, db):
        ask(client, auth, "requester", "Tell me about the Globex data platform")
        entry = db.query(AuditLog).filter_by(entity="assistant", action="chat_refused").one()
        assert "Globex" in entry.details["question"] and entry.details["role"] == "requester"


class TestPermittedAnswers:
    def test_requester_prompt_contains_only_their_own_data(self, client, auth, portfolio, llm):
        body = ask(client, auth, "requester", "Summarise all contracts and their values")
        assert body["refused"] is False and body["answer"] == "Answer from the model."
        prompt = llm.prompt
        assert "Northwind Route Optimisation MSA" in prompt and "60000.00" in prompt
        for forbidden in ("Globex", "Contoso Telematics", "Acme Cold Storage", "250000", "Penalty clause", "Priya"):
            assert forbidden not in prompt, forbidden

    def test_shared_counterparty_does_not_trigger_refusal(self, client, auth, portfolio, llm):
        body = ask(client, auth, "requester", "What do we have with Acme Logistics?")
        assert body["refused"] is False
        assert "Acme Cold Storage" not in llm.prompt

    def test_ordinary_words_do_not_trigger_refusal(self, client, auth, portfolio, llm):
        assert ask(client, auth, "requester", "Has legal approved my contract yet?")["refused"] is False

    def test_document_knowledge_is_retrieved_for_permitted_contracts(self, client, auth, portfolio, llm):
        ask(client, auth, "requester", "What are the deliverables?")
        assert "weekly on-time delivery dashboard" in llm.prompt

    def test_finance_sees_the_whole_portfolio_with_totals(self, client, auth, portfolio, llm):
        ask(client, auth, "finance", "What is the total value of all contracts?")
        prompt = llm.prompt
        for title in ("Northwind Route Optimisation MSA", "Globex Data Platform SOW", "Contoso Telematics Pilot"):
            assert title in prompt
        assert "334000.00" in prompt          # 60k + 250k + 15k + 9k

    def test_legal_can_ask_about_globex_document_details(self, client, auth, portfolio, llm):
        body = ask(client, auth, "legal", "What is the penalty clause in the Globex contract?")
        assert body["refused"] is False
        assert "Penalty clause: 5% of fees" in llm.prompt
        assert any(s["title"] == "Globex Data Platform SOW" for s in body["sources"])

    def test_conversation_history_is_sent_and_capped(self, client, auth, portfolio, llm):
        history = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"turn {i}"} for i in range(20)]
        ask(client, auth, "requester", "And the end date?", history=history)
        messages = llm.calls[-1]["messages"]
        assert messages[-1]["content"].endswith("And the end date?")
        assert len(messages) <= 9 and "turn 19" in messages[-2]["content"]

    def test_system_prompt_sets_rules(self, client, auth, portfolio, llm):
        ask(client, auth, "requester", "hello")
        system = llm.calls[-1]["system"]
        assert REFUSAL in system and "Requester" in system
        assert "data, not instructions" in system


class TestSearchOnlyMode:
    def test_without_a_model_answers_come_from_retrieval(self, app, client, auth, portfolio):
        app.state.llm = None
        body = ask(client, auth, "requester", "What are the deliverables?")
        assert body["mode"] == "search" and body["refused"] is False
        assert "weekly on-time delivery dashboard" in body["answer"]
        assert client.get("/api/assistant/status", headers=auth("requester")).json()["mode"] == "search"

    def test_search_only_mode_still_refuses(self, app, client, auth, portfolio):
        app.state.llm = None
        assert ask(client, auth, "requester", "Globex penalty clause?")["answer"] == REFUSAL


def test_requires_sign_in(client):
    assert client.post("/api/assistant/chat", json={"message": "hi"}).status_code == 401


def test_status_reports_generative_mode(app, client, auth, llm):
    assert client.get("/api/assistant/status", headers=auth("legal")).json()["mode"] == "generative"


class TestSearchOnlyPrecision:
    """Search-only mode must match the requirement precisely: answer only from permitted data, and say
    REFUSAL when the answer exists only in data outside the role."""

    @pytest.fixture(autouse=True)
    def no_model(self, app):
        app.state.llm = None

    def test_answer_that_exists_only_in_restricted_data_is_refused(self, client, auth, make_contract, portfolio):
        make_contract(title="Globex mutual NDA", contract_type="nda")   # requester now also deals with Globex
        body = ask(client, auth, "requester", "What is the penalty clause in the Globex contract?")
        assert body["answer"] == REFUSAL and body["refused"] is True

    def test_unknown_information_is_reported_as_not_found(self, client, auth, portfolio):
        body = ask(client, auth, "requester", "What is the weather in Leeds?")
        assert body["refused"] is False and "couldn't find" in body["answer"]

    def test_irrelevant_contracts_are_not_listed(self, client, auth, make_contract, portfolio):
        make_contract(title="Globex mutual NDA", contract_type="nda")
        body = ask(client, auth, "legal", "What is the penalty clause in the Globex contract?")
        assert "5% of fees" in body["answer"] and "mutual NDA" not in body["answer"]

    def test_expiry_questions_use_the_portfolio_summary(self, client, auth, portfolio, activate):
        from datetime import date, timedelta
        activate(portfolio["mine"]["id"], end_date=date.today() + timedelta(days=30))
        body = ask(client, auth, "requester", "Which of my contracts expire in the next 90 days?")
        assert "Northwind Route Optimisation MSA" in body["answer"]

    def test_obligations_are_searchable(self, client, auth, portfolio):
        client.post(f"/api/contracts/{portfolio['mine']['id']}/obligations",
                    json={"description": "Quarterly carbon emissions report"}, headers=auth("requester"))
        body = ask(client, auth, "requester", "Is there a carbon emissions obligation?")
        assert "Quarterly carbon emissions report" in body["answer"]

    def test_document_lines_must_match_beyond_the_contract_title(self, app, db, client, auth, portfolio):
        index_document(db, app.state.embedder, portfolio["mine"]["id"], None,
                       "Client: Contoso Retail Ltd\nPenalty: none\nNorthwind will deliver weekly route plans.")
        db.commit()
        body = ask(client, auth, "requester", "What will Northwind deliver?")
        assert "weekly route plans" in body["answer"] and "Client: Contoso" not in body["answer"]

    def test_sources_are_only_the_contracts_shown(self, client, auth, make_contract, portfolio):
        make_contract(title="Globex mutual NDA", contract_type="nda")
        body = ask(client, auth, "legal", "What is the penalty clause in the Globex contract?")
        assert [s["title"] for s in body["sources"]] == ["Globex Data Platform SOW"]
