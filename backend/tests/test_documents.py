"""Text extraction from uploaded documents: PDF text layer, OCR for scans/images, Word."""
from pathlib import Path

import pytest

from app.documents import extract_text

FIX = Path(__file__).parent / "fixtures"


def read(name: str) -> bytes:
    return (FIX / name).read_bytes()


def test_pdf_with_text_layer_is_read_directly():
    result = extract_text("sow.pdf", "application/pdf", read("sow_text.pdf"))
    assert result.method == "pdf-text"
    assert "Northwind Freight Route Optimisation" in result.text
    assert "Total Fees: GBP 75,000" in result.text
    assert result.pages == 1


@pytest.mark.slow
def test_scanned_pdf_falls_back_to_ocr():
    result = extract_text("scan.pdf", "application/pdf", read("sow_scanned.pdf"))
    assert result.method == "ocr"
    assert "Warehouse Robotics Pilot" in result.text
    assert "42,500" in result.text


@pytest.mark.slow
def test_image_is_read_with_ocr():
    result = extract_text("scan.png", "image/png", read("sow_scanned.png"))
    assert result.method == "ocr"
    assert "Acme Robotics Ltd" in result.text


def test_word_document_paragraphs_are_read():
    result = extract_text("sow.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                          read("sow.docx"))
    assert result.method == "docx"
    assert "Supplier: Northwind Freight plc" in result.text


def test_unsupported_or_corrupt_file_returns_empty_text_not_an_error():
    assert extract_text("x.pdf", "application/pdf", b"not really a pdf").text == ""
    assert extract_text("notes.exe", "application/octet-stream", b"MZ").method == "unsupported"
