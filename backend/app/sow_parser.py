"""Rule-based extraction of Statement of Work fields from document text.

Deterministic and free: it looks for the labels SOWs commonly use ("Supplier:", "Total Fees:",
"Effective Date:" ...). Every value carries the line it came from, so the reviewer can check it,
and anything not found is left empty rather than guessed. When an AI model is configured,
services/sow_import.py can fill the gaps (see refine_with_llm).
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

from .state_machine import add_months

FIELD_NAMES = ["title", "counterparty_name", "client_name", "start_date", "end_date",
               "value", "currency", "payment_terms", "notice_period_days"]


@dataclass
class ExtractedField:
    value: object = None
    evidence: str | None = None   # the source line, for the human reviewer


@dataclass
class SowDraft:
    fields: dict[str, ExtractedField]
    deliverables: list[str] = field(default_factory=list)

    @property
    def missing(self) -> list[str]:
        return [name for name in FIELD_NAMES if self.fields[name].value in (None, "")]


LABELS = {
    "title": r"sow title|project title|project name|title|project",
    "counterparty_name": r"supplier|service provider|vendor|contractor|consultant",
    "client_name": r"client|customer|buyer",
    "start_date": r"effective date|start date|commencement date|start",
    "end_date": r"end date|expiry date|expiration date|completion date|termination date|end",
    "value": r"total fees|total value|contract value|total price|total cost|total contract value|fees|price|value|total",
    "payment_terms": r"payment terms",
    "term": r"term|duration",
}

CURRENCY_SYMBOLS = {"£": "GBP", "$": "USD", "€": "EUR", "₹": "INR"}
CURRENCY_CODES = {"GBP", "USD", "EUR", "INR", "AUD", "CAD", "CHF", "JPY", "SGD", "AED"}
MONEY = re.compile(
    r"(?P<pre>[£$€₹]|\b(?:" + "|".join(CURRENCY_CODES) + r")\b)?\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d+(?:\.\d{1,2})?)"
    r"\s*(?P<post>\b(?:" + "|".join(CURRENCY_CODES) + r")\b)?", re.I)
DATE_FORMATS = ["%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d"]
BULLET = re.compile(r"^\s*(?:[-•*–·▪]|\(?[a-z]\)|[ivx]+\.)\s+(.*\S)", re.I)


def _lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.splitlines()]


def _labelled(lines: list[str], labels: str) -> tuple[str, str] | None:
    pattern = re.compile(rf"^(?:\d+[.)]\s*)?(?:{labels})\s*[:\-–]\s*(.+)$", re.I)
    for line in lines:
        m = pattern.match(line)
        if m and m.group(1).strip():
            return m.group(1).strip(), line
    return None


def parse_date(raw: str) -> date | None:
    s = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", raw.strip(), flags=re.I)
    s = s.replace(",", " ")
    s = re.sub(r"\s+", " ", s).strip(" .")
    m = re.search(r"\d{1,2}[ ](?:[A-Za-z]+)[ ]\d{4}|[A-Za-z]+[ ]\d{1,2}[ ]\d{4}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{4}-\d{2}-\d{2}", s)
    if not m:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(m.group(0), fmt).date()
        except ValueError:
            continue
    return None


def parse_money(raw: str) -> tuple[str, str | None] | None:
    for m in MONEY.finditer(raw):
        if not (m.group("pre") or m.group("post")) and "," not in m.group("num"):
            continue  # a bare small number is probably not the fee
        try:
            amount = Decimal(m.group("num").replace(",", ""))
        except InvalidOperation:
            continue
        marker = (m.group("pre") or m.group("post") or "").strip()
        currency = CURRENCY_SYMBOLS.get(marker) or (marker.upper() if marker else None)
        return f"{amount:.2f}", currency
    return None


def _deliverables(lines: list[str]) -> list[str]:
    heading = re.compile(r"^(?:\d+[.)]\s*)?(?:key\s+)?deliverables?\s*:?\s*$", re.I)
    items: list[str] = []
    for i, line in enumerate(lines):
        if heading.match(line):
            for nxt in lines[i + 1:]:
                if not nxt:
                    if items:
                        break
                    continue
                m = BULLET.match(nxt)
                if not m:
                    break
                items.append(m.group(1).strip())
            break
    return items


def parse_sow(text: str) -> SowDraft:
    lines = _lines(text)
    fields = {name: ExtractedField() for name in FIELD_NAMES}

    def put(name, value, evidence):
        if value not in (None, "") and fields[name].value in (None, ""):
            fields[name] = ExtractedField(value, evidence)

    for name in ("title", "counterparty_name", "client_name"):
        hit = _labelled(lines, LABELS[name])
        if hit:
            put(name, hit[0].rstrip(), hit[1])
    if fields["title"].value is None:
        for line in lines:
            m = re.match(r"^statement of work\s*(?:for|:|-|–)\s*(.+)$", line, re.I)
            if m:
                put("title", m.group(1).strip(" ."), line)
                break

    for name in ("start_date", "end_date"):
        hit = _labelled(lines, LABELS[name])
        if hit:
            put(name, parse_date(hit[0]), hit[1])
    if fields["end_date"].value is None and fields["start_date"].value:
        hit = _labelled(lines, LABELS["term"])
        m = re.search(r"(\d+)\s*(month|year)s?", hit[0], re.I) if hit else None
        if m:
            months = int(m.group(1)) * (12 if m.group(2).lower() == "year" else 1)
            put("end_date", add_months(fields["start_date"].value, months) - timedelta(days=1), hit[1])

    hit = _labelled(lines, LABELS["value"])
    money = parse_money(hit[0]) if hit else None
    if not money:
        for line in lines:
            if re.search(r"\b(fees?|value|price|cost|total)\b", line, re.I):
                money = parse_money(line)
                if money:
                    hit = (line, line)
                    break
    if money:
        put("value", money[0], hit[1])
        put("currency", money[1], hit[1])

    hit = _labelled(lines, LABELS["payment_terms"])
    if hit:
        put("payment_terms", hit[0].rstrip("."), hit[1])
    else:
        for line in lines:
            m = re.search(r"\b(?:payable|paid|due)\s+within\s+(\d+)\s+days?(?P<inv>[^.]*invoice)?", line, re.I)
            if m:
                put("payment_terms", f"Payable within {m.group(1)} days" + (" of invoice" if m.group("inv") else ""),
                    line)
                break

    for line in lines:
        m = re.search(r"(\d+)\s*days?['’]?\s*(?:prior\s+)?(?:written\s+)?notice", line, re.I)
        if m:
            put("notice_period_days", int(m.group(1)), line)
            break

    return SowDraft(fields=fields, deliverables=_deliverables(lines))
