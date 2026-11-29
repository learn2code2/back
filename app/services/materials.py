"""Text extraction from the teacher's files, and how that text goes into an AI prompt."""

import io
from pathlib import PurePath

from docx import Document as DocxDocument
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.models import Material

MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_TEXT_CHARS = 300_000  # per file, about 75k tokens
PROMPT_BUDGET_CHARS = 120_000  # all the material of one request, about 30k tokens

TEXT_SUFFIXES = {".txt", ".md", ".markdown", ".csv", ".json", ".py", ".java", ".js", ".ts", ".c"}
TEXT_SUFFIXES |= {".cpp", ".h", ".html", ".css", ".sql", ".tex", ".rst"}


class ExtractionError(Exception):
    """`code` is the API error code: unsupported_file_type, unreadable_file, empty_material."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def extract_text(filename: str, data: bytes) -> str:
    suffix = PurePath(filename).suffix.lower()
    try:
        if suffix == ".pdf":
            text = pdf_text(data)
        elif suffix == ".docx":
            text = docx_text(data)
        elif suffix in TEXT_SUFFIXES:
            text = data.decode("utf-8", errors="replace")
        else:
            raise ExtractionError("unsupported_file_type")
    except (PdfReadError, ValueError, KeyError, OSError) as error:
        raise ExtractionError("unreadable_file") from error
    text = text.replace("\x00", "").strip()
    if not text:
        raise ExtractionError("empty_material")  # e.g. a scanned PDF without a text layer
    return text[:MAX_TEXT_CHARS]


def pdf_text(data: bytes) -> str:
    """Each page is marked, so the AI can cite it in the artifact's `sources`."""
    reader = PdfReader(io.BytesIO(data))
    pages = [(page.extract_text() or "").strip() for page in reader.pages]
    return "\n\n".join(f"[page {n}]\n{text}" for n, text in enumerate(pages, 1) if text)


def docx_text(data: bytes) -> str:
    document = DocxDocument(io.BytesIO(data))
    parts = [p.text for p in document.paragraphs if p.text.strip()]
    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def materials_prompt(materials: list[Material], budget: int = PROMPT_BUDGET_CHARS) -> str:
    """The material as one block of text for the prompt, each file cut to its share."""
    if not materials:
        return ""
    share = budget // len(materials)
    blocks = []
    for material in materials:
        text = material.text
        if len(text) > share:
            text = text[:share] + "\n[…truncated]"
        blocks.append(f'<material file="{material.filename}">\n{text}\n</material>')
    return "\n\n".join(blocks)
