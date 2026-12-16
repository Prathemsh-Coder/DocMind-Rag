import io
import os
import re
from dataclasses import dataclass
from pathlib import Path
import docx
from pypdf import PdfReader
from pypdf.errors import PdfReadError

ALLOWED_EXTENSIONS = {".pdf", ".txt", ".md", ".csv", ".docx"}

EXTENSION_TO_MIME = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".csv": "text/csv",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


class FileValidationError(ValueError):
    """Raised when an uploaded file fails validation or text extraction."""

    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class ExtractedDocument:
    filename: str
    content_type: str
    pages: list[tuple[int | None, str]]
    page_count: int | None
    total_chars: int


def sanitize_filename(raw_name: str | None) -> str:
    """Strip path traversal, null bytes, and control characters from filename."""
    if not raw_name:
        return "document"
    # Take basename across both POSIX and Windows separators
    name = os.path.basename(raw_name.replace("\\", "/"))
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()
    name = re.sub(r"\s+", " ", name)
    if not name or name in {".", ".."}:
        return "document"
    if len(name) > 200:
        stem, ext = os.path.splitext(name)
        name = f"{stem[: 200 - len(ext)]}{ext}"
    return name


def validate_magic_bytes(ext: str, data: bytes) -> None:
    """Verify file contents match the declared extension (prevents extension spoofing)."""
    if ext == ".pdf":
        # PDF spec allows %PDF- within first 1024 bytes
        if b"%PDF-" not in data[:1024]:
            raise FileValidationError(
                "Invalid PDF file: missing %PDF- header.", status_code=415
            )
    elif ext == ".docx":
        if not data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise FileValidationError(
                "Invalid DOCX file: expected ZIP/OOXML signature.", status_code=415
            )
    elif ext in {".txt", ".md", ".csv"}:
        # Reject binary files disguised as text
        if b"\x00" in data[:8192]:
            raise FileValidationError(
                f"Invalid {ext} file: binary content detected.", status_code=415
            )


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise FileValidationError("Unable to decode text file with supported encodings.")


def validate_upload(raw_filename: str | None, data: bytes) -> tuple[str, str]:
    """Check inexpensive format constraints before reserving indexing capacity."""
    if not data:
        raise FileValidationError("Uploaded file is empty (0 bytes).", status_code=400)

    filename = sanitize_filename(raw_filename)
    ext = Path(filename).suffix.lower()

    if ext not in ALLOWED_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise FileValidationError(
            f"Unsupported file type '{ext or 'none'}'. Allowed types: {allowed}.",
            status_code=415,
        )

    validate_magic_bytes(ext, data)
    return filename, EXTENSION_TO_MIME[ext]


def extract_document(
    raw_filename: str | None,
    data: bytes,
    max_extracted_chars: int = 500_000,
) -> ExtractedDocument:
    """Validate and extract text pages from an uploaded document."""
    filename, content_type = validate_upload(raw_filename, data)
    ext = Path(filename).suffix.lower()

    pages: list[tuple[int | None, str]] = []
    page_count: int | None = None

    if ext == ".pdf":
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                try:
                    decrypt_result = reader.decrypt("")
                    if decrypt_result == 0:
                        raise FileValidationError(
                            "PDF is password-protected. Please upload an unencrypted PDF."
                        )
                except FileValidationError:
                    raise
                except Exception as exc:
                    raise FileValidationError(
                        "PDF is encrypted and could not be decrypted."
                    ) from exc

            page_count = len(reader.pages)
            if page_count == 0:
                raise FileValidationError("PDF contains 0 pages.")

            for idx, page in enumerate(reader.pages, start=1):
                text = (page.extract_text() or "").strip()
                if text:
                    pages.append((idx, text))

            if not pages:
                raise FileValidationError(
                    "No extractable text found in PDF (it may be scanned or image-only; OCR is required)."
                )
        except FileValidationError:
            raise
        except PdfReadError as exc:
            raise FileValidationError(f"Corrupted or unreadable PDF: {exc}") from exc
        except Exception as exc:
            raise FileValidationError(f"Failed to parse PDF: {exc}") from exc

    elif ext == ".docx":
        try:
            doc = docx.Document(io.BytesIO(data))
            parts: list[str] = []
            for para in doc.paragraphs:
                t = para.text.strip()
                if t:
                    parts.append(t)
            for table in doc.tables:
                for row in table.rows:
                    row_cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if row_cells:
                        parts.append(" | ".join(row_cells))
            full_text = "\n\n".join(parts).strip()
            if not full_text:
                raise FileValidationError("DOCX file contains no extractable text.")
            pages.append((None, full_text))
        except FileValidationError:
            raise
        except Exception as exc:
            raise FileValidationError(f"Corrupted or unreadable DOCX: {exc}") from exc

    else:  # .txt, .md, .csv
        text = _decode_text(data).replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            raise FileValidationError(f"Uploaded {ext} file contains no text.")
        pages.append((None, text))

    total_chars = sum(len(text) for _, text in pages)
    if total_chars > max_extracted_chars:
        raise FileValidationError(
            f"Extracted text ({total_chars:,} chars) exceeds limit of {max_extracted_chars:,} chars.",
            status_code=413,
        )

    return ExtractedDocument(
        filename=filename,
        content_type=content_type,
        pages=pages,
        page_count=page_count,
        total_chars=total_chars,
    )
