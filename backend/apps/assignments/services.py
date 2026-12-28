import logging

from django.conf import settings
from pypdf import PdfReader
from rest_framework.exceptions import ValidationError

from apps.uploads import UploadTooLarge, check_file_size, check_text_length

logger = logging.getLogger(__name__)

SUPPORTED_TEXT_UPLOAD_EXTENSIONS = (".txt", ".pdf")


def inspect_pdf(stream):
    reader = PdfReader(stream, strict=True)
    if reader.is_encrypted or not reader.pages:
        raise ValueError("Encrypted or empty PDF")
    if len(reader.pages) > settings.GRAIDER_MAX_PDF_PAGES:
        raise UploadTooLarge(f"PDF exceeds the {settings.GRAIDER_MAX_PDF_PAGES}-page limit.")
    return reader


def extract_assignment_source(upload):
    return extract_text_from_uploaded_file(
        upload,
        byte_limit=settings.GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES,
        max_chars=settings.GRAIDER_MAX_ASSIGNMENT_CHARS,
        assignment=True,
    )


def extract_text_from_uploaded_file(uploaded_file, *, byte_limit, max_chars, assignment=False):
    check_file_size(uploaded_file, byte_limit)
    file_name = uploaded_file.name.lower()

    if file_name.endswith(".txt"):
        uploaded_file.seek(0)
        extracted_text = uploaded_file.read().decode("utf-8", errors="ignore").strip()
        uploaded_file.seek(0)
        check_text_length(extracted_text, max_chars)
        return extracted_text, ""

    if file_name.endswith(".pdf"):
        try:
            uploaded_file.seek(0)
            inspect_pdf(uploaded_file)
            if assignment:
                return (
                    "",
                    "PDF saved. Choose Extract from PDF to create editable drafts, or enter text manually.",
                )
            return (
                "",
                "The original PDF will be sent to OpenAI once for answer extraction when you grade this submission.",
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
