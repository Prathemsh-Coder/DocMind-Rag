import pytest

from app.services.chunker import chunk_pages
from app.services.extractor import FileValidationError, extract_document, sanitize_filename


def test_sanitize_filename_strips_traversal_and_control_chars():
    assert sanitize_filename("../../etc/passwd.txt") == "passwd.txt"
    assert sanitize_filename("C:\\Users\\test\\my\x00file.pdf") == "myfile.pdf"
    assert sanitize_filename("") == "document"


def test_empty_file_rejected():
    with pytest.raises(FileValidationError) as exc:
        extract_document("notes.txt", b"")
    assert exc.value.status_code == 400


def test_unsupported_extension_rejected():
    with pytest.raises(FileValidationError) as exc:
        extract_document("malware.exe", b"MZ...")
    assert exc.value.status_code == 415


def test_spoofed_pdf_magic_bytes_rejected():
    with pytest.raises(FileValidationError) as exc:
        extract_document("fake.pdf", b"not a real pdf header")
    assert exc.value.status_code == 415


def test_spoofed_docx_magic_bytes_rejected():
    with pytest.raises(FileValidationError) as exc:
        extract_document("fake.docx", b"plain text pretending to be docx")
    assert exc.value.status_code == 415


def test_binary_disguised_as_txt_rejected():
    with pytest.raises(FileValidationError) as exc:
        extract_document("binary.txt", b"hello\x00\x01\x02world")
    assert exc.value.status_code == 415


def test_max_extracted_chars_enforced():
    with pytest.raises(FileValidationError) as exc:
        extract_document("big.txt", b"a" * 500, max_extracted_chars=100)
    assert exc.value.status_code == 413


def test_valid_markdown_and_chunking_with_overlap():
    text = ("Paragraph one has some important facts about RAG systems. " * 20).encode("utf-8")
    doc = extract_document("guide.md", text)
    assert doc.filename == "guide.md"
    assert doc.content_type == "text/markdown"
    chunks = chunk_pages(doc.pages, chunk_size=200, chunk_overlap=40)
    assert len(chunks) > 1
    assert all(c.char_count <= 240 for c in chunks)
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
