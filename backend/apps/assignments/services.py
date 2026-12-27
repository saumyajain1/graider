import logging
import re
import unicodedata

from django.conf import settings
from pypdf import PdfReader
from rest_framework.exceptions import ValidationError

from apps.uploads import UploadTooLarge, check_file_size, check_text_length

logger = logging.getLogger(__name__)

SUPPORTED_TEXT_UPLOAD_EXTENSIONS = (".txt", ".pdf")

QUESTION_LABEL_LINE_RE = re.compile(
    r"^\s*(?:\[?\d+(?:\.\d+)*\]?|(?:question|q)\s*\d+)(?:[.)]|\s)",
    re.IGNORECASE,
)
MATH_HEAVY_LINE_RE = re.compile(r"(?:=|≥|≤|∈|∥|Σ|∑|λ|\^|[_{}]|[A-Za-z]\([^)]+\))")

UNICODE_REPLACEMENTS = {
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\u00a0": " ",
}


def should_join_lines(previous_line: str, current_line: str):
    if not previous_line or not current_line:
        return False
    if QUESTION_LABEL_LINE_RE.match(current_line):
        return False
    if MATH_HEAVY_LINE_RE.search(previous_line) or MATH_HEAVY_LINE_RE.search(current_line):
        return False
    if previous_line.endswith((".", "?", "!", ":", "]")):
        return False
    if current_line[:1].islower():
        return True
    if previous_line[-1:].islower() and current_line[:1].islower():
        return True
    return False


def normalize_extracted_assignment_text(raw_text: str):
    text = unicodedata.normalize("NFKC", raw_text or "")
    for old, new in UNICODE_REPLACEMENTS.items():
        text = text.replace(old, new)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x0c", "\n")
    text = re.sub(r"(?<=\w)-\s*\n\s*(?=\w)", "", text)
    text = re.sub(r"[ \t]+", " ", text)

    normalized_lines = []
    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if line.isdecimal():
            normalized_lines.append(line)
            continue
        if not line:
            if normalized_lines and normalized_lines[-1]:
                normalized_lines.append("")
            continue
        if (
            normalized_lines
            and not normalized_lines[-1].isdecimal()
            and should_join_lines(normalized_lines[-1], line)
        ):
            normalized_lines[-1] = f"{normalized_lines[-1]} {line}"
            continue
        normalized_lines.append(line)

    while normalized_lines and normalized_lines[-1] == "":
        normalized_lines.pop()

    return "\n".join(normalized_lines).strip()


def inspect_pdf(stream):
    reader = PdfReader(stream, strict=True)
    if reader.is_encrypted or not reader.pages:
        raise ValueError("Encrypted or empty PDF")
    if len(reader.pages) > settings.GRAIDER_MAX_PDF_PAGES:
        raise UploadTooLarge(f"PDF exceeds the {settings.GRAIDER_MAX_PDF_PAGES}-page limit.")
    return reader


def read_submission_pdf(reader, max_chars):
    chunks = []
    character_count = 0
    for page in reader.pages:
        chunk = (page.extract_text() or "").strip()
        character_count += len(chunk)
        if character_count > max_chars:
            raise UploadTooLarge(f"PDF text exceeds the {max_chars:,}-character limit.")
        if chunk:
            chunks.append(chunk)
    return "\n\n".join(chunks)


def extract_assignment_source(upload):
    return extract_text_from_uploaded_file(
        upload,
        byte_limit=settings.GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES,
        max_chars=settings.GRAIDER_MAX_ASSIGNMENT_CHARS,
        pdf_enabled=settings.GRAIDER_ASSIGNMENT_PDF_ENABLED,
    )


def extract_text_from_uploaded_file(uploaded_file, *, byte_limit, max_chars, pdf_enabled=False):
    check_file_size(uploaded_file, byte_limit)
    file_name = uploaded_file.name.lower()

    if file_name.endswith(".txt"):
        uploaded_file.seek(0)
        extracted_text = uploaded_file.read().decode("utf-8", errors="ignore").strip()
        uploaded_file.seek(0)
        check_text_length(extracted_text, max_chars)
        # Assignment TXT is a teacher source. Preserve layout and math exactly.
        if pdf_enabled:
            return extracted_text, ""
        normalized = normalize_extracted_assignment_text(extracted_text)
        check_text_length(normalized, max_chars)
        return normalized, ""

    if file_name.endswith(".pdf"):
        try:
            uploaded_file.seek(0)
            reader = inspect_pdf(uploaded_file)
            if pdf_enabled:
                return (
                    "",
                    "PDF saved. Choose Extract from PDF to create editable drafts, or enter text manually.",
                )
            extracted_text = read_submission_pdf(reader, max_chars)
            if extracted_text:
                normalized = normalize_extracted_assignment_text(extracted_text)
                check_text_length(normalized, max_chars)
                return (
                    normalized,
                    "PDF text was normalized conservatively. Complex math may still need a manual pass.",
                )
            return (
                "",
                "No text layer found. Paste text to use AI while scan processing is disabled.",
            )
        except UploadTooLarge:
            raise
        except Exception:
            logger.error("PDF validation failed")
            raise ValidationError(
                "PDF text could not be read. Upload a valid, unlocked PDF."
            ) from None
        finally:
            uploaded_file.seek(0)

    return "", "Only .txt and .pdf files are supported for assignment uploads."


def is_supported_text_upload(uploaded_file):
    return uploaded_file.name.lower().endswith(SUPPORTED_TEXT_UPLOAD_EXTENSIONS)
