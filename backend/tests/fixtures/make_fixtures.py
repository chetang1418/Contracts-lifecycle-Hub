"""Regenerate the sample SOW documents used by the tests.

    python tests/fixtures/make_fixtures.py      (needs reportlab, Pillow, python-docx)
"""
from pathlib import Path

from docx import Document
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

HERE = Path(__file__).parent

SOW_LINES = [
    "STATEMENT OF WORK",
    "SOW Title: Northwind Freight Route Optimisation",
    "Client: Contoso Retail Ltd",
    "Supplier: Northwind Freight plc",
    "Effective Date: 1 January 2027",
    "End Date: 31 December 2027",
    "Total Fees: GBP 75,000",
    "Payment Terms: Net 30 days from invoice",
    "Either party may terminate this SOW on 60 days' written notice.",
    "",
    "1. Scope",
    "The Supplier will redesign delivery routes for the Client's UK distribution network",
    "and reduce empty running miles by at least 12 percent.",
    "",
    "2. Deliverables",
    "- Route optimisation model for the UK distribution network",
    "- Weekly on-time delivery performance dashboard",
    "- Final handover report and staff training",
    "",
    "3. Acceptance",
    "Each deliverable is accepted when signed off by the Client's logistics director.",
]

SCANNED_LINES = [
    "STATEMENT OF WORK",
    "SOW Title: Warehouse Robotics Pilot",
    "Client: Contoso Retail Ltd",
    "Supplier: Acme Robotics Ltd",
    "Effective Date: 1 March 2027",
    "End Date: 31 August 2027",
    "Total Fees: GBP 42,500",
]


def font(size):
    try:
        return ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default()


def text_pdf():
    c = canvas.Canvas(str(HERE / "sow_text.pdf"), pagesize=A4)
    y = 800
    for line in SOW_LINES:
        c.setFont("Helvetica-Bold" if line.isupper() else "Helvetica", 11)
        c.drawString(60, y, line)
        y -= 18
    c.save()


def scanned_image() -> Image.Image:
    img = Image.new("RGB", (1240, 80 + 70 * len(SCANNED_LINES)), "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(SCANNED_LINES):
        draw.text((60, 40 + i * 70), line, fill="black", font=font(34))
    return img


def main():
    text_pdf()
    img = scanned_image()
    img.save(HERE / "sow_scanned.png")
    img.save(HERE / "sow_scanned.pdf", "PDF", resolution=150)
    doc = Document()
    for line in SOW_LINES:
        doc.add_paragraph(line)
    doc.save(HERE / "sow.docx")
    print("fixtures written to", HERE)


if __name__ == "__main__":
    main()
