"""Stage 1: Recursively scan directories and extract text from files."""

import fnmatch
import hashlib
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Dataclass
# ---------------------------------------------------------------------------

@dataclass
class FileInfo:
    name: str
    path: str
    extension: str
    size_bytes: int
    modified_at: datetime
    created_at: datetime
    extracted_text: str = ""
    file_hash: str = ""
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def compute_hash(path: str) -> str:
    """Return MD5 hex digest of file contents. Returns '' on read failure."""
    try:
        md5 = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                md5.update(chunk)
        return md5.hexdigest()
    except OSError as e:
        logger.debug("Cannot hash %s: %s", path, e)
        return ""


def is_excluded(path: Path, patterns: list[str]) -> bool:
    path_str = str(path)
    parts = path.parts
    for pattern in patterns:
        if fnmatch.fnmatch(path_str, pattern):
            return True
        for part in parts:
            if fnmatch.fnmatch(part, pattern.strip("*/")):
                return True
    return False


# ---------------------------------------------------------------------------
# Text extractors
# ---------------------------------------------------------------------------

def _extract_pdf(path: str, max_chars: int) -> str:
    from pypdf import PdfReader
    reader = PdfReader(path)
    texts = []
    total = 0
    for page in reader.pages:
        text = page.extract_text() or ""
        texts.append(text)
        total += len(text)
        if total >= max_chars:
            break
    return "".join(texts)[:max_chars]


def _extract_docx(path: str, max_chars: int) -> str:
    from docx import Document
    doc = Document(path)
    return "\n".join(p.text for p in doc.paragraphs)[:max_chars]


def _extract_xlsx(path: str, max_chars: int) -> str:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets:
        for row in ws.iter_rows(values_only=True):
            row_text = "\t".join(str(c) if c is not None else "" for c in row)
            parts.append(row_text)
    wb.close()
    return "\n".join(parts)[:max_chars]


def _extract_pptx(path: str, max_chars: int) -> str:
    from pptx import Presentation
    prs = Presentation(path)
    texts = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if hasattr(shape, "text"):
                texts.append(shape.text)
    return "\n".join(texts)[:max_chars]


_ENCODINGS = ("utf-8", "utf-8-sig", "shift_jis", "cp932", "latin-1")

def _extract_text_file(path: str, max_chars: int) -> str:
    for enc in _ENCODINGS:
        try:
            with open(path, encoding=enc) as f:
                return f.read(max_chars)
        except (UnicodeDecodeError, LookupError):
            continue
    raise ValueError(f"Could not decode {path} with any known encoding")


_EXTRACTOR_MAP = {
    ".pdf": _extract_pdf,
    ".docx": _extract_docx,
    ".doc": _extract_docx,   # python-docx handles docx XML; legacy binary .doc may fail gracefully
    ".xlsx": _extract_xlsx,
    ".xls": _extract_xlsx,
    ".pptx": _extract_pptx,
    ".txt": _extract_text_file,
    ".md": _extract_text_file,
    ".csv": _extract_text_file,
}


def extract_text(path: str, extension: str, max_chars: int = 3000) -> tuple[str, Optional[str]]:
    """Extract text from a file. Returns (text, error_message)."""
    extractor = _EXTRACTOR_MAP.get(extension)
    if extractor is None:
        return "", f"No extractor for extension '{extension}'"
    try:
        text = extractor(path, max_chars)
        return text, None
    except Exception as e:
        logger.debug("Extraction failed for %s: %s", path, e)
        return "", str(e)


# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------

def scan_directory(
    directories: list[str],
    target_extensions: list[str],
    exclude_patterns: list[str],
    max_text_chars: int = 3000,
) -> list[FileInfo]:
    """Recursively scan directories and return FileInfo for each matched file."""
    ext_set = {e.lower() for e in target_extensions}
    results: list[FileInfo] = []

    for directory in directories:
        base = Path(directory).expanduser().resolve()
        if not base.exists():
            logger.warning("Scan directory not found, skipping: %s", base)
            continue

        for file_path in base.rglob("*"):
            if not file_path.is_file():
                continue
            if is_excluded(file_path, exclude_patterns):
                continue
            ext = file_path.suffix.lower()
            if ext not in ext_set:
                continue

            try:
                stat = file_path.stat()
            except OSError as e:
                logger.warning("Cannot stat %s: %s", file_path, e)
                continue

            text, error = extract_text(str(file_path), ext, max_text_chars)
            file_hash = compute_hash(str(file_path))

            results.append(FileInfo(
                name=file_path.name,
                path=str(file_path),
                extension=ext,
                size_bytes=stat.st_size,
                modified_at=datetime.fromtimestamp(stat.st_mtime),
                created_at=datetime.fromtimestamp(stat.st_ctime),
                extracted_text=text,
                file_hash=file_hash,
                error=error,
            ))
            logger.debug("Scanned: %s (%d bytes)", file_path.name, stat.st_size)

    logger.info("Scan complete: %d files found", len(results))
    return results
