"""Rule-based extraction of SOW fields from document text (no AI needed; AI can refine later)."""
from datetime import date
from pathlib import Path

from app.documents import extract_text
from app.sow_parser import parse_sow

FIX = Path(__file__).parent / "fixtures"
TEXT = extract_text("sow.pdf", "application/pdf", (FIX / "sow_text.pdf").read_bytes()).text


def test_core_fields_extracted_with_evidence():
    draft = parse_sow(TEXT)
    f = draft.fields
    assert f["title"].value == "Northwind Freight Route Optimisation"
    assert f["counterparty_name"].value == "Northwind Freight plc"   # the supplier
    assert f["client_name"].value == "Contoso Retail Ltd"
    assert f["start_date"].value == date(2027, 1, 1)
    assert f["end_date"].value == date(2027, 12, 31)
    assert f["value"].value == "75000.00"
    assert f["currency"].value == "GBP"
    assert f["payment_terms"].value == "Net 30 days from invoice"
    assert f["notice_period_days"].value == 60
    assert "Total Fees: GBP 75,000" in f["value"].evidence


def test_deliverables_listed():
    assert parse_sow(TEXT).deliverables == [
        "Route optimisation model for the UK distribution network",
        "Weekly on-time delivery performance dashboard",
        "Final handover report and staff training",
    ]


def test_alternative_formats():
    text = """Statement of Work for Data Platform Migration
    Service Provider: Globex Data Services Inc.
    Commencement Date: 03/02/2027
    Term: 6 months
    Contract Value: $120,500.50
    Fees are payable within 45 days of invoice."""
    f = parse_sow(text).fields
    assert f["title"].value == "Data Platform Migration"
    assert f["counterparty_name"].value == "Globex Data Services Inc."
    assert f["start_date"].value == date(2027, 2, 3)          # UK day/month order
    assert f["end_date"].value == date(2027, 8, 2)            # start + 6 months - 1 day
    assert (f["value"].value, f["currency"].value) == ("120500.50", "USD")
    assert f["payment_terms"].value == "Payable within 45 days of invoice"


def test_missing_fields_are_reported_not_guessed():
    draft = parse_sow("STATEMENT OF WORK\nSomething unrelated.")
    assert draft.fields["value"].value is None
    assert draft.fields["start_date"].value is None
    assert "value" in draft.missing and "start_date" in draft.missing
