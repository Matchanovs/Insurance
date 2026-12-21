"""Reading and rendering Word files."""
import io
import subprocess
import tempfile
import zipfile
from pathlib import Path

import jinja2
from docx import Document as Docx
from docx.table import Table
from docxtpl import DocxTemplate
from jinja2.sandbox import ImmutableSandboxedEnvironment

MAX_UNPACKED = 100 * 1024 * 1024


class TemplateProblem(Exception):
    """Uzbek text for the administrator."""


def check_docx(data: bytes):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise TemplateProblem("Word fayl juda katta.")
            if any(n.lower().endswith("vbaproject.bin") for n in z.namelist()):
                raise TemplateProblem("Makrosli Word fayl qabul qilinmaydi.")
        return Docx(io.BytesIO(data))
    except TemplateProblem:
        raise
    except Exception as exc:
        raise TemplateProblem("Bu .docx fayl emas yoki fayl buzilgan.") from exc


def render(template: bytes, context: dict) -> bytes:
    """Fill a template. Templates are uploaded by people, so expressions run in Jinja's sandbox."""
    env = ImmutableSandboxedEnvironment(autoescape=True, undefined=jinja2.StrictUndefined)
    doc = DocxTemplate(io.BytesIO(template))
    try:
        doc.render(context, jinja_env=env)
    except jinja2.UndefinedError as exc:
        raise TemplateProblem(f"Shablonda noma'lum maydon: {exc.message}") from exc
    except jinja2.TemplateError as exc:
        raise TemplateProblem(f"Shablon xatosi: {exc}") from exc
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def fields_used(template: bytes) -> set[str]:
    return DocxTemplate(io.BytesIO(template)).get_undeclared_template_variables(
        jinja_env=ImmutableSandboxedEnvironment(autoescape=True))


def _blocks(container):
    for block in container.iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                seen = []
                for cell in row.cells:
                    if cell._tc not in seen:  # merged cells repeat
                        seen.append(cell._tc)
                        yield from _blocks(cell)
        else:
            yield block


def _all_paragraphs(doc):
    yield from _blocks(doc)
    done = set()
    for section in doc.sections:
        for part in (section.header, section.footer, section.first_page_header, section.first_page_footer):
            if not part.is_linked_to_previous and id(part._element) not in done:
                done.add(id(part._element))
                yield from _blocks(part)


def to_text(data: bytes) -> str:
    """One line per paragraph, table cells included, in document order."""
    lines = (p.text.replace("\xa0", " ").strip() for p in _all_paragraphs(Docx(io.BytesIO(data))))
    return "\n".join(line for line in lines if line)


def replace(data: bytes, old: str, new: str) -> tuple[bytes, int]:
    """Replace text even when Word has split it into several runs; formatting of the first run is kept."""
    doc = Docx(io.BytesIO(data))
    count = 0
    for paragraph in _all_paragraphs(doc):
        while old in "".join(r.text for r in paragraph.runs):
            runs = paragraph.runs
            start = "".join(r.text for r in runs).index(old)
            end, position, first = start + len(old), 0, True
            for run in runs:
                text = run.text
                a, b = max(start - position, 0), min(end - position, len(text))
                position += len(text)
                if a < b:
                    run.text = text[:a] + (new if first else "") + text[b:]
                    first = False
            count += 1
            if old in new:
                break
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue(), count


def to_pdf(data: bytes) -> bytes:
    """LibreOffice, in the worker only."""
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "protocol.docx"
        source.write_bytes(data)
        subprocess.run(  # noqa: S603
            ["soffice", f"-env:UserInstallation=file://{folder}/profile", "--headless", "--convert-to",  # noqa: S607
             "pdf", "--outdir", folder, str(source)], check=True, timeout=120, capture_output=True)
        return (Path(folder) / "protocol.pdf").read_bytes()
