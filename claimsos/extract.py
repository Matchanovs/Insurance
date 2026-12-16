"""Read the text out of a claim file: PDF text layer, OCR for photos and
scanned PDFs (Tesseract, Uzbek + Russian + English), and Word .docx files.

Nothing here uses AI. If Tesseract is not installed, photos are still accepted
but their text stays empty, and staff can set the document type by hand.
"""
from __future__ import annotations

import io
import logging
import os
import shutil
import subprocess
import tempfile
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

log = logging.getLogger(__name__)

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff", ".heic"}
PDF_EXT = {".pdf"}
DOCX_EXT = {".docx"}
TEXT_EXT = {".txt"}
SUPPORTED_EXT = IMAGE_EXT | PDF_EXT | DOCX_EXT | TEXT_EXT

MIN_IMAGE_SIDE = 400        # px; smaller photos are usually unreadable
MAX_OCR_PAGES = 5           # OCR only the first pages of a scanned PDF
OCR_LANGS = os.environ.get("OCR_LANGS", "uzb+uzb_cyrl+rus+eng")


@dataclass
class Extracted:
    text: str = ""
    kind: str = "other"          # image | pdf | docx | text | other
    pages: int = 0
    problems: list[str] = field(default_factory=list)   # codes, see replies.PROBLEMS


def kind_for(filename: str, mime: str | None = None) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext in PDF_EXT or (mime or "").endswith("/pdf"):
        return "pdf"
    if ext in IMAGE_EXT or (mime or "").startswith("image/"):
        return "image"
    if ext in DOCX_EXT:
        return "docx"
    if ext in TEXT_EXT or (mime or "") == "text/plain":
        return "text"
    return "other"


def ocr_available() -> bool:
    if shutil.which("tesseract") is None:
        return False
    try:
        import pytesseract  # noqa: F401
    except ImportError:
        return False
    return True


def _available_langs() -> str:
    try:
        import pytesseract
        have = set(pytesseract.get_languages(config=""))
    except Exception:  # pragma: no cover - depends on install
        return "eng"
    wanted = [l for l in OCR_LANGS.split("+") if l in have]
    return "+".join(wanted) or "eng"


def _ocr_image(img) -> str:
    import pytesseract
    img = img.convert("L")
    return pytesseract.image_to_string(img, lang=_available_langs())


def _from_image(data: bytes, out: Extracted, ocr: bool = True) -> None:
    try:
        from PIL import Image, ImageOps
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
        img.load()
    except Exception:
        out.problems.append("unreadable")
        return
    out.pages = 1
    if min(img.size) < MIN_IMAGE_SIDE:
        out.problems.append("low_resolution")
    if ocr and ocr_available():
        try:
            out.text = _ocr_image(img)
        except Exception as exc:  # pragma: no cover
            log.warning("OCR failed: %s", exc)


def _ocr_pdf(data: bytes, pages: int) -> str:
    if not (ocr_available() and shutil.which("pdftoppm")):
        return ""
    from PIL import Image
    texts = []
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "in.pdf"
        src.write_bytes(data)
        last = min(pages or 1, MAX_OCR_PAGES)
        subprocess.run(
            ["pdftoppm", "-r", "200", "-gray", "-png", "-f", "1", "-l", str(last), str(src), str(Path(tmp) / "p")],
            check=False, capture_output=True, timeout=120,
        )
        for png in sorted(Path(tmp).glob("p*.png")):
            with Image.open(png) as img:
                texts.append(_ocr_image(img))
    return "\n".join(texts)


def _from_pdf(data: bytes, out: Extracted, ocr: bool = True) -> None:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    out.problems.append("password_protected")
                    return
            except Exception:
                out.problems.append("password_protected")
                return
        out.pages = len(reader.pages)
        parts = []
        for page in reader.pages[:30]:
            try:
                parts.append(page.extract_text() or "")
            except Exception:
                parts.append("")
        out.text = "\n".join(parts)
    except Exception:
        out.problems.append("unreadable")
        return
    if ocr and len(out.text.strip()) < 20:
        # scanned PDF without a text layer
        try:
            out.text = _ocr_pdf(data, out.pages)
        except Exception as exc:  # pragma: no cover
            log.warning("PDF OCR failed: %s", exc)


def _from_docx(data: bytes, out: Extracted) -> None:
    import re
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
    except Exception:
        out.problems.append("unreadable")
        return
    xml = re.sub(r"</w:p>", "\n", xml)
    out.text = re.sub(r"<[^>]+>", " ", xml)
    out.pages = 1


def extract(data: bytes, filename: str, mime: str | None = None, ocr: bool = True) -> Extracted:
    """``ocr=False`` skips Tesseract (slow); used when Gemini reads the file itself."""
    out = Extracted(kind=kind_for(filename, mime))
    if not data:
        out.problems.append("empty")
        return out
    if out.kind == "image":
        _from_image(data, out, ocr)
    elif out.kind == "pdf":
        _from_pdf(data, out, ocr)
    elif out.kind == "docx":
        _from_docx(data, out)
    elif out.kind == "text":
        out.text = data.decode("utf-8", "ignore")
        out.pages = 1
    else:
        out.problems.append("unsupported_type")
    return out
