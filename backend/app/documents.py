"""Text extraction from contract documents.

- PDF with a text layer  -> pypdf (fast, exact)
- Scanned PDF pages      -> rendered with pypdfium2, read with RapidOCR (free, offline ONNX models)
- Images (PNG/JPG/TIFF)  -> RapidOCR
- Word (.docx)           -> python-docx (paragraphs and tables)

Extraction never raises for bad input: it returns empty text so uploads still succeed.
"""
import io
import logging
from dataclasses import dataclass
from functools import lru_cache

log = logging.getLogger("clm.documents")

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
MIN_TEXT_CHARS_PER_PAGE = 25  # below this a PDF page is treated as scanned
OCR_RENDER_SCALE = 2.0         # ~144 dpi; good accuracy/speed balance
MAX_OCR_PAGES = 15


@dataclass
class ExtractedText:
    text: str
    method: str  # "pdf-text" | "ocr" | "docx" | "text" | "unsupported" | "failed"
    pages: int = 0


def _ext(filename: str) -> str:
    return "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


@lru_cache(maxsize=1)
def _ocr_engine():
    from rapidocr import RapidOCR  # lazy: loads ONNX models (~3 s) only when OCR is first needed

    return RapidOCR(params={"Global.log_level": "warning"})


def ocr_image(image) -> str:
    """OCR a PIL image, numpy array, path or bytes; returns lines top-to-bottom."""
    result = _ocr_engine()(image)
    lines = list(result.txts or [])
    return "\n".join(lines)


def _pdf(data: bytes) -> ExtractedText:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    page_texts = [(page.extract_text() or "").strip() for page in reader.pages]
    scanned = [i for i, t in enumerate(page_texts) if len(t) < MIN_TEXT_CHARS_PER_PAGE]
    if not scanned:
        return ExtractedText("\n\n".join(page_texts), "pdf-text", len(page_texts))

    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(data)
    for i in scanned[:MAX_OCR_PAGES]:
        image = pdf[i].render(scale=OCR_RENDER_SCALE).to_pil()
        page_texts[i] = ocr_image(image)
    method = "ocr" if len(scanned) == len(page_texts) else "pdf-text+ocr"
    return ExtractedText("\n\n".join(t for t in page_texts if t), method, len(page_texts))


def _docx(data: bytes) -> ExtractedText:
    from docx import Document

    doc = Document(io.BytesIO(data))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return ExtractedText("\n".join(parts), "docx", 1)


def _image(data: bytes) -> ExtractedText:
    from PIL import Image

    image = Image.open(io.BytesIO(data)).convert("RGB")
    return ExtractedText(ocr_image(image), "ocr", 1)


def extract_text(filename: str, content_type: str, data: bytes) -> ExtractedText:
    ext = _ext(filename)
    try:
        if ext == ".pdf" or content_type == "application/pdf":
            return _pdf(data)
        if ext == ".docx":
            return _docx(data)
        if ext in IMAGE_EXTENSIONS or content_type.startswith("image/"):
            return _image(data)
        if ext in {".txt", ".md"}:
            return ExtractedText(data.decode("utf-8", errors="replace"), "text", 1)
    except Exception as exc:  # corrupt file, OCR runtime missing, etc.
        log.warning("Text extraction failed for %s: %s", filename, exc)
        return ExtractedText("", "failed", 0)
    return ExtractedText("", "unsupported", 0)
