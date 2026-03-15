"""Generate binary test fixtures programmatically.

Run once before tests:
    python tests/fixtures/create_fixtures.py
"""

from pathlib import Path

FIXTURES_DIR = Path(__file__).parent


def create_pdf() -> None:
    """Create a minimal valid PDF with a date string."""
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DecodedStreamObject, NameObject, NumberObject

    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)

    # Minimal content stream with text
    content = b"BT /F1 12 Tf 50 750 Td (Sample PDF fixture. Due date: 2026-04-01. This is a test document.) Tj ET"
    stream = DecodedStreamObject()
    stream.set_data(content)

    from pypdf.generic import DictionaryObject, IndirectObject
    page[NameObject("/Contents")] = writer._add_object(stream)

    out_path = FIXTURES_DIR / "sample.pdf"
    with open(out_path, "wb") as f:
        writer.write(f)
    print(f"Created: {out_path}")


def create_docx() -> None:
    from docx import Document
    doc = Document()
    doc.add_paragraph("This is the first paragraph of the sample DOCX fixture.")
    doc.add_paragraph("Second paragraph: project deadline is 2026-05-15. Priority: high.")
    out_path = FIXTURES_DIR / "sample.docx"
    doc.save(str(out_path))
    print(f"Created: {out_path}")


def create_xlsx() -> None:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    data = [
        ["Name", "Status", "Due"],
        ["Task A", "In Progress", "2026-04-10"],
        ["Task B", "Pending", "2026-03-30"],
        ["Task C", "Done", ""],
    ]
    for row in data:
        ws.append(row)
    out_path = FIXTURES_DIR / "sample.xlsx"
    wb.save(str(out_path))
    print(f"Created: {out_path}")


def create_shiftjis_txt() -> None:
    text = "これはShift-JISエンコードのテストファイルです。\n締め切り：2026年4月1日\n重要度：高\n"
    out_path = FIXTURES_DIR / "sample_shiftjis.txt"
    with open(out_path, "wb") as f:
        f.write(text.encode("shift_jis"))
    print(f"Created: {out_path}")


def create_utf8_txt() -> None:
    text = "This is a UTF-8 plain text fixture.\nIt contains task information: review by 2026-04-15.\n"
    out_path = FIXTURES_DIR / "sample_utf8.txt"
    out_path.write_text(text, encoding="utf-8")
    print(f"Created: {out_path}")


def create_corrupt_pdf() -> None:
    out_path = FIXTURES_DIR / "corrupt.pdf"
    out_path.write_bytes(b"%PDF-1.4\nThis is not a valid PDF body.")
    print(f"Created: {out_path}")


if __name__ == "__main__":
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)
    create_docx()
    create_xlsx()
    create_shiftjis_txt()
    create_utf8_txt()
    create_corrupt_pdf()
    try:
        create_pdf()
    except Exception as e:
        # pypdf writer may need special handling on some versions
        print(f"PDF creation skipped (manual fixture needed): {e}")
        # Fallback: create a real minimal PDF manually
        _create_minimal_pdf()


def _create_minimal_pdf() -> None:
    """Minimal hand-crafted PDF without relying on pypdf writer internals."""
    content = b"""\
%PDF-1.4
1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj
2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj
3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R/Resources<</Font<</F1 4 0 R>>>>>>endobj
4 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj
5 0 obj<</Length 80>>
stream
BT /F1 12 Tf 50 750 Td (Sample PDF. Due date 2026-04-01. Test document.) Tj ET
endstream
endobj
xref
0 6
0000000000 65535 f
0000000009 00000 n
0000000058 00000 n
0000000115 00000 n
0000000266 00000 n
0000000347 00000 n
trailer<</Size 6/Root 1 0 R>>
startxref
479
%%EOF"""
    out_path = FIXTURES_DIR / "sample.pdf"
    out_path.write_bytes(content)
    print(f"Created (minimal): {out_path}")
