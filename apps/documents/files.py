"""Checking uploaded files by their content (not their name) and normalising them."""
import io
import warnings

import pypdfium2
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

register_heif_opener()
MAX_PIXELS = 80_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS
MAX_PAGES = 100


def sniff(data: bytes) -> str | None:
    if data[:1024].lstrip().startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[4:8] == b"ftyp" and data[8:12] in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"heim", b"heis"):
        return "image/heic"
    return None


def prepare(data: bytes, filename: str) -> tuple[bytes, str, str]:
    """-> (bytes to store, mime, extension). Raises ValidationError with a text for the person who sent it."""
    if not data:
        raise ValidationError("Fayl bo'sh.")
    if len(data) > settings.MAX_UPLOAD_MB * 1024 * 1024:
        raise ValidationError(f"Fayl {settings.MAX_UPLOAD_MB} MB dan katta.")
    mime = sniff(data)
    if mime is None:
        raise ValidationError("Faqat PDF, JPG, PNG yoki HEIC fayl yuboring.")
    if mime == "application/pdf":
        try:
            pdf = pypdfium2.PdfDocument(data)
            pages = len(pdf)
            pdf.close()
        except pypdfium2.PdfiumError as exc:
            raise ValidationError("PDF ochilmadi: fayl buzilgan yoki parol bilan himoyalangan.") from exc
        if not 0 < pages <= MAX_PAGES:
            raise ValidationError(f"PDF {MAX_PAGES} sahifadan oshmasin.")
        return data, mime, ".pdf"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data))
            image.load()
    except Exception as exc:
        raise ValidationError("Rasm ochilmadi: fayl buzilgan yoki juda katta.") from exc
    if mime == "image/heic":
        out = io.BytesIO()
        ImageOps.exif_transpose(image).convert("RGB").save(out, "JPEG", quality=92)
        return out.getvalue(), "image/jpeg", ".jpg"
    return data, mime, ".png" if mime == "image/png" else ".jpg"
