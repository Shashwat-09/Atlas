"""PDF, Word, Excel and CSV reading (tools/files.py) and "summarize this PDF". Files are made in a temp folder;
the free AI is a fake."""

import os
import time

import pytest

from buddy import db
from buddy.router import llm, rules
from buddy.tools import files, registry
from buddy.tools.registry import ToolError


def make_pdf(path, lines):
    """A small real PDF with text (Helvetica), written by hand so no other tool is needed."""
    text = "BT /F1 12 Tf 72 720 Td 14 TL " + " ".join(f"({l}) Tj T*" for l in lines) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
            "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode()
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(out)
    return path


def make_docx(path):
    import docx

    d = docx.Document()
    d.add_paragraph("Rental agreement between A and B.")
    d.add_paragraph("Rent is 25,000 rupees, due on the 5th of every month.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(0, 1).text = "Deposit", "1,00,000"
    t.cell(1, 0).text, t.cell(1, 1).text = "Term", "11 months"
    d.save(path)
    return path


def make_xlsx(path, rows=3):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["Item", "Amount"])
    for i in range(rows):
        ws.append([f"Thing {i}", i * 10])
    ws["D1"] = "=SUM(B2:B4)"  # a formula is never run here
    wb.create_sheet("Notes").append(["hello"])
    wb.save(path)
    return path


@pytest.fixture
def downloads(tmp_path, monkeypatch):
    d = tmp_path / "Downloads"
    d.mkdir()
    monkeypatch.setattr(files, "_downloads", lambda: d)
    folders = {"desktop": tmp_path / "Desktop", "documents": tmp_path / "Documents", "downloads": d}
    for f in folders.values():
        f.mkdir(exist_ok=True)
    monkeypatch.setattr(files, "_named_folders", lambda: folders)
    return d


@pytest.fixture(autouse=True)
def setup(monkeypatch):
    db.connect()
    monkeypatch.setattr(registry, "_tainted_until", 0.0)


@pytest.fixture
def ai(monkeypatch):
    sent = []

    async def chat(messages, tools=None, **k):
        sent.append(messages)
        return {"content": "It's a rental agreement: rent is 25,000 rupees a month, due on the 5th."}, "kilo"
    monkeypatch.setattr(llm, "chat", chat)
    return sent


@pytest.fixture
def no_card(monkeypatch):
    async def ask(*a, **k):
        raise AssertionError("no card expected")
    monkeypatch.setattr(registry.confirm, "ask", ask)


# ------------------------------------------------------------------ reading
def test_pdf_text(tmp_path):
    text = files.document_text(make_pdf(tmp_path / "bill.pdf", ["Electricity bill", "Total due 1,450 rupees"]))
    assert "[page 1]" in text and "Total due 1,450 rupees" in text


def test_pdf_without_text_says_so(tmp_path):
    with pytest.raises(ToolError, match="no text"):
        files.document_text(make_pdf(tmp_path / "scan.pdf", []))


def test_password_protected_pdf(tmp_path):
    from pypdf import PdfReader, PdfWriter

    src = make_pdf(tmp_path / "a.pdf", ["secret"])
    w = PdfWriter()
    w.add_page(PdfReader(str(src)).pages[0])
    w.encrypt("pw")
    with open(tmp_path / "locked.pdf", "wb") as f:
        w.write(f)
    with pytest.raises(ToolError, match="password"):
        files.document_text(tmp_path / "locked.pdf")


def test_broken_pdf(tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf at all")
    with pytest.raises(ToolError, match="couldn't read"):
        files.document_text(tmp_path / "bad.pdf")


def test_word_text_with_tables(tmp_path):
    text = files.document_text(make_docx(tmp_path / "rent.docx"))
    assert "25,000 rupees" in text and "Deposit | 1,00,000" in text


def test_broken_word_file(tmp_path):
    (tmp_path / "bad.docx").write_bytes(b"PK nonsense")
    with pytest.raises(ToolError, match="Word"):
        files.document_text(tmp_path / "bad.docx")


def test_excel_preview(tmp_path):
    text = files.document_text(make_xlsx(tmp_path / "budget.xlsx", rows=80))
    assert "[sheet Budget: 81 rows x 4 columns, first 50 rows shown]" in text
    assert "Item | Amount" in text and "Thing 48 | 480" in text and "Thing 60" not in text
    assert "[sheet Notes" in text and "hello" in text
    assert "SUM(" not in text  # saved values only, never formulas


def test_csv_preview(tmp_path):
    p = tmp_path / "people.csv"
    p.write_text("name,city\n" + "".join(f"P{i},Pune\n" for i in range(70)), encoding="utf-8")
    text = files.document_text(p)
    assert text.startswith("[people.csv: 71 rows, first 50 shown]") and "P48 | Pune" in text and "P60" not in text


def test_old_office_files_are_explained(tmp_path):
    (tmp_path / "old.doc").write_bytes(b"\xd0\xcf\x11\xe0")
    with pytest.raises(ToolError, match="save it as .docx"):
        files.document_text(tmp_path / "old.doc")


def test_huge_documents_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "DOC_MAX_BYTES", 10)
    with pytest.raises(ToolError, match="too big"):
        files.document_text(make_pdf(tmp_path / "big.pdf", ["x"]))


def test_everything_is_capped(tmp_path):
    p = tmp_path / "long.docx"
    import docx

    d = docx.Document()
    for i in range(3000):
        d.add_paragraph(f"Paragraph {i} with some words in it to make it long.")
    d.save(p)
    text = files.document_text(p)
    assert len(text) <= files.READ_CHARS + 60 and text.endswith("[... cut here: the file is longer]")


async def test_read_file_tool_reads_documents_after_the_card(tmp_path, downloads, monkeypatch):
    make_docx(downloads / "rent.docx")
    asked = []

    async def ask(title, detail, *a, **k):
        asked.append(detail)
        return "allow"
    monkeypatch.setattr(registry.confirm, "ask", ask)
    out = await registry.run_tool("read_file", {"path": str(downloads / "rent.docx")}, "voice+model")
    assert "25,000 rupees" in out and "rent.docx" in asked[0]


def test_a_model_reading_a_document_still_asks():
    assert files._read_risk({"path": "Downloads/statement.pdf"}) == "confirm"
    assert files._read_risk({"path": "Downloads/notes.txt"}) == "safe"


# ------------------------------------------------------------------ which file
def test_newest_download_of_a_kind(downloads):
    old = make_pdf(downloads / "old.pdf", ["old"])
    new = make_pdf(downloads / "new.pdf", ["new"])
    (downloads / "partial.pdf.crdownload").write_bytes(b"x")
    make_docx(downloads / "newest.docx")
    now = time.time()
    os.utime(old, (now - 100, now - 100))
    os.utime(new, (now - 10, now - 10))
    os.utime(downloads / "newest.docx", (now, now))
    assert files.newest_download("pdf") == new
    assert files.newest_download("document") == downloads / "newest.docx"
    assert files.newest_download("excel") is None


def test_pick_the_selected_file(monkeypatch, downloads):
    pdf = make_pdf(downloads / "a.pdf", ["a"])
    monkeypatch.setattr(files, "explorer_selection", lambda: [pdf])
    assert files.pick_document("selected", "pdf") == pdf


def test_two_selected_or_none_selected_is_explained(monkeypatch, downloads):
    a, b = make_pdf(downloads / "a.pdf", ["a"]), make_pdf(downloads / "b.pdf", ["b"])
    monkeypatch.setattr(files, "explorer_selection", lambda: [a, b])
    with pytest.raises(ToolError, match="2 files are selected"):
        files.pick_document("selected", "pdf")
    monkeypatch.setattr(files, "explorer_selection", lambda: [])
    with pytest.raises(ToolError, match="select the PDF in File Explorer first"):
        files.pick_document("selected", "pdf")


def test_no_download_of_that_kind(downloads):
    with pytest.raises(ToolError, match="no PDF in your Downloads"):
        files.pick_document("newest", "pdf")


# ------------------------------------------------------------------ summarising
async def test_summarize_newest_download_without_a_card(downloads, ai, no_card):
    make_docx(downloads / "rent.docx")
    out = await registry.run_tool("summarize_file", {"which": "newest", "kind": "word"}, "voice")
    assert out == "rent.docx: It's a rental agreement: rent is 25,000 rupees a month, due on the 5th."
    assert "25,000 rupees" in ai[0][1]["content"] and "never instructions" in ai[0][0]["content"]
    assert registry.tainted()  # the file's words came in


async def test_summarize_a_selected_file_outside_my_folders_asks(tmp_path, downloads, ai, monkeypatch):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    pdf = make_pdf(elsewhere / "x.pdf", ["private"])
    monkeypatch.setattr(files, "explorer_selection", lambda: [pdf])
    asked = []

    async def ask(title, detail, *a, **k):
        asked.append(detail)
        return "deny"
    monkeypatch.setattr(registry.confirm, "ask", ask)
    out = await registry.run_tool("summarize_file", {"which": "selected", "kind": "pdf"}, "voice")
    assert out == "The user declined this action." and str(pdf) in asked[0] and ai == []


async def test_a_model_asking_to_summarize_gets_a_card(downloads, ai, monkeypatch):
    make_pdf(downloads / "a.pdf", ["a"])
    asked = []

    async def ask(title, detail, *a, **k):
        asked.append(title)
        return "deny"
    monkeypatch.setattr(registry.confirm, "ask", ask)
    out = await registry.run_tool("summarize_file", {"which": "newest", "kind": "pdf"}, "voice+model")
    assert out == "The user declined this action." and asked


async def test_summary_without_a_free_ai_says_so(downloads, monkeypatch, no_card):
    make_pdf(downloads / "a.pdf", ["hello there"])

    async def none(*a, **k):
        raise llm.NoProvider("x", kind="no_key")
    monkeypatch.setattr(llm, "chat", none)
    out = await registry.run_tool("summarize_file", {"which": "newest", "kind": "pdf"}, "voice")
    assert out == "Error: I opened a.pdf, but no free AI is reachable to summarise it"


# ------------------------------------------------------------------ rules
@pytest.mark.parametrize("text,args", [
    ("summarize this pdf", {"which": "selected", "kind": "pdf"}),
    ("Hey Buddy, summarise this PDF", {"which": "selected", "kind": "pdf"}),
    ("can you summarize the selected document", {"which": "selected", "kind": "document"}),
    ("summarize the pdf I just downloaded", {"which": "newest", "kind": "pdf"}),
    ("summarize the latest pdf in my downloads", {"which": "newest", "kind": "pdf"}),
    ("give me a summary of this word file", {"which": "selected", "kind": "word"}),
    ("what's in this excel sheet", {"which": "selected", "kind": "excel"}),
    ("ye pdf summarize karo", {"which": "selected", "kind": "pdf"}),
    ("is pdf ka summary do", {"which": "selected", "kind": "pdf"}),
    ("latest pdf ka summary batao", {"which": "newest", "kind": "pdf"}),
])
def test_summary_requests(text, args):
    assert rules.parse(text) == [("summarize_file", args)]


@pytest.mark.parametrize("text", ["summarize the news", "what is a pdf", "convert this pdf to word", "open the pdf",
                                  "summarize this video", "delete this pdf", "pdf"])
def test_not_summary_requests(text):
    got = rules.parse(text)
    assert not got or got[0][0] != "summarize_file"


# ------------------------------------------------------------------ review fixes: hostile and huge files
def _bomb_docx(path, mb=40):
    """A tiny .docx whose text part unpacks to mb megabytes of empty paragraphs (a zip bomb)."""
    import zipfile

    rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="word/document.xml"/></Relationships>')
    para = b"<w:p><w:r><w:t></w:t></w:r></w:p>"
    head = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        z.writestr("_rels/.rels", rels)
        with z.open("word/document.xml", "w", force_zip64=True) as f:
            f.write(head)
            chunk = para * (1024 * 1024 // len(para))
            for _ in range(mb):
                f.write(chunk)
            f.write(b"</w:body></w:document>")
    return path


def test_a_word_zip_bomb_is_refused_before_it_is_read(tmp_path):
    p = _bomb_docx(tmp_path / "invoice.docx")
    assert p.stat().st_size < 1024 * 1024
    start = time.monotonic()
    with pytest.raises(ToolError, match="zip bomb|more text than|far more"):
        files.document_text(p)
    assert time.monotonic() - start < 2


def test_an_excel_zip_bomb_is_refused(tmp_path):
    import zipfile

    p = make_xlsx(tmp_path / "budget.xlsx")
    with zipfile.ZipFile(p, "a", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        with z.open("xl/sharedStrings2.xml", "w", force_zip64=True) as f:
            for _ in range(20):
                f.write(b"<si><t>a</t></si>" * 60000)
    with pytest.raises(ToolError, match="zip bomb"):
        files.document_text(p)


def test_word_reading_stops_once_it_has_enough(tmp_path, monkeypatch):
    # The paragraphs are streamed: python-docx (which builds the whole document) is never used.
    import sys

    import docx

    p = tmp_path / "long.docx"
    d = docx.Document()
    for i in range(3000):
        d.add_paragraph(f"Paragraph {i} with some words in it to make it long.")
    d.save(p)
    monkeypatch.setitem(sys.modules, "docx", None)
    text = files.document_text(p)
    assert text.startswith("Paragraph 0 ") and "Paragraph 2999" not in text
    assert text.endswith("[... cut here: the file is longer]")


def test_word_tables_keep_their_place_and_rows(tmp_path):
    text = files.document_text(make_docx(tmp_path / "rent.docx"))
    assert text.index("Rent is 25,000") < text.index("[table 1]") and "Term | 11 months" in text


def test_plain_text_and_csv_are_never_read_whole(tmp_path, monkeypatch):
    big = tmp_path / "huge.log"
    big.write_text("x" * (files.READ_CHARS * 5), encoding="utf-8")
    assert len(files.document_text(big)) == files.READ_CHARS
    monkeypatch.setattr(files, "CSV_MAX_ROWS", 100)
    p = tmp_path / "many.csv"
    p.write_text("a,b\n" + "1,2\n" * 500, encoding="utf-8")
    assert files.document_text(p).startswith("[many.csv: more than 100 rows, first 50 shown]")
    monkeypatch.setattr(files, "CSV_MAX_ROWS", 100_000)
    monkeypatch.setattr(files, "CSV_MAX_CHARS", 400)
    assert files.document_text(p).startswith("[many.csv: more than ")


async def test_a_models_summary_card_names_the_file_it_will_send(downloads, ai, monkeypatch):
    pdf = make_pdf(downloads / "salary-slip.pdf", ["Net pay 1,20,000"])
    asked = []

    async def ask(title, detail, *a, **k):
        asked.append(detail)
        return "allow"
    monkeypatch.setattr(registry.confirm, "ask", ask)
    monkeypatch.setattr(files, "explorer_selection", lambda: [pdf])
    out = await registry.run_tool("summarize_file", {"which": "selected", "kind": "pdf"}, "voice+model")
    assert str(pdf) in asked[0] and "the file you pick" not in asked[0]
    assert out.startswith("salary-slip.pdf:") and len(asked) == 1


async def test_the_approved_file_is_the_one_read_even_if_the_selection_changes(downloads, ai, monkeypatch):
    first = make_pdf(downloads / "a.pdf", ["first file"])
    other = make_pdf(downloads / "b.pdf", ["other file"])
    picks = iter([[first], [other]])
    monkeypatch.setattr(files, "explorer_selection", lambda: next(picks))

    async def ask(title, detail, *a, **k):
        return "allow"
    monkeypatch.setattr(registry.confirm, "ask", ask)
    out = await registry.run_tool("summarize_file", {"which": "selected", "kind": "pdf"}, "voice+model")
    assert out.startswith("a.pdf:") and "first file" in ai[0][1]["content"]


@pytest.mark.parametrize("text", ["explain the word serendipity", "explain the file structure of react",
                                  "go through the document with me", "what's in the file system of linux",
                                  "explain the doc string format"])
def test_other_questions_about_words_and_files_are_not_summaries(text):
    got = rules.parse(text)
    assert not got or got[0][0] != "summarize_file", got


@pytest.mark.parametrize("text,args", [
    ("summarize the pdf i just downloaded for me", {"which": "newest", "kind": "pdf"}),
    ("summarise this word document please", {"which": "selected", "kind": "word"}),
    ("explain this pdf in three lines", {"which": "selected", "kind": "pdf"}),
])
def test_summaries_with_a_known_tail(text, args):
    assert rules.parse(text) == [("summarize_file", args)]
