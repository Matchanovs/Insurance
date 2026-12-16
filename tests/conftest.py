import io
import shutil
from email.message import EmailMessage
from pathlib import Path

import pytest

from claimsos.config import Settings
from claimsos.service import ClaimsService

ROOT = Path(__file__).resolve().parent.parent
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
HAS_OCR = shutil.which("tesseract") is not None


def make_pdf(*lines: str) -> bytes:
    """A tiny valid PDF with a real text layer (Latin text only)."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    content = "BT /F1 14 Tf 50 780 Td 18 TL " + " ".join(f"({esc(l)}) '" for l in lines) + " ET"
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1"))
    xref = out.tell()
    out.write(f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


def make_image(*lines: str, size=(1400, 900), fmt="PNG") -> bytes:
    """A 'photo' of a document: dark text on white, any script (Cyrillic ok)."""
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT, 40)
    y = 60
    for line in lines:
        draw.text((60, y), line, fill="black", font=font)
        y += 70
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def make_email(subject: str, body: str, attachments=(), sender="ali@example.com", msg_id=None, headers=None) -> bytes:
    m = EmailMessage()
    m["From"] = f"Ali Valiyev <{sender}>"
    m["To"] = "claims@insurer.example"
    m["Subject"] = subject
    if msg_id:
        m["Message-ID"] = msg_id
    for k, v in (headers or {}).items():
        m[k] = v
    m.set_content(body)
    for name, data, ctype in attachments:
        maintype, subtype = ctype.split("/")
        m.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return m.as_bytes()


@pytest.fixture
def settings(tmp_path):
    return Settings(
        data_dir=tmp_path / "data",
        products_dir=ROOT / "config" / "products",
        reply_language="uz+ru",
        admin_password="secret",
        email_from="claims@insurer.example",
        imap_user="claims@insurer.example",
    )


@pytest.fixture
def service(settings):
    return ClaimsService(settings)
