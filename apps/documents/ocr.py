"""Text from PDFs and photos. Runs only in the Celery worker."""
import io
import os
import re

import pdfplumber
import pypdfium2
import pytesseract
from PIL import Image, ImageOps

# one thread per page: several workers at once would otherwise slow each other down badly
os.environ.setdefault("OMP_THREAD_LIMIT", "1")
LANGS = "uzb+uzb_cyrl+rus+eng"
MAX_OCR_PAGES = 15
MIN_TEXT = 40  # a page with less text than this is treated as a scan


def ocr_image(image: Image.Image) -> str:
    image = ImageOps.exif_transpose(image).convert("L")
    longest = max(image.size)
    if longest > 3500:
        image.thumbnail((3500, 3500))
    elif longest < 1600:
        scale = 1600 / longest
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    image = ImageOps.autocontrast(image)
    return pytesseract.image_to_string(image, lang=LANGS, config="--psm 6", timeout=120)


def read_text(data: bytes, mime: str) -> str:
    if mime != "application/pdf":
        return clean(ocr_image(Image.open(io.BytesIO(data))))
    pages = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages[:MAX_OCR_PAGES]:
            pages.append(page.extract_text() or "")
    weak = [i for i, text in enumerate(pages) if len(text.strip()) < MIN_TEXT]
    if weak:
        document = pypdfium2.PdfDocument(data)
        try:
            for i in weak:
                page = document[i]
                scale = min(300 / 72, 3500 / max(page.get_size()))
                pages[i] = ocr_image(page.render(scale=scale, grayscale=True).to_pil())
        finally:
            document.close()
    return clean("\n".join(pages))


def clean(text: str) -> str:
    text = text.replace("\x00", "").replace("\xa0", " ").replace("\u202f", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()[:200_000]


def detect_language(text: str) -> str:
    cyr = len(re.findall(r"[А-Яа-яЁёЎўҚқҒғҲҳ]", text))
    lat = len(re.findall(r"[A-Za-z]", text))
    if cyr + lat < 10:
        return ""
    if lat > cyr:
        return "uz-Latn"
    return "uz-Cyrl" if re.search(r"[ЎўҚқҒғҲҳ]", text) else "ru"
