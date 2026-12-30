import base64
import json
import logging
from io import BytesIO
from time import monotonic

from common.uploads import inspect_pdf
from django.conf import settings
from django.core.files.storage import default_storage
from pydantic import ValidationError

from config.ai_metrics import provider_timing

from .adapters import ProviderRequest, ProviderResult, build_adapter, native_schema
from .exceptions import (
    LLMConfigurationError,
    LLMGenerationError,
    LLMSpendLimitError,
    LLMTransientError,
    PDFInputError,
)

logger = logging.getLogger(__name__)


def _estimate_tokens(system_prompt, user_prompt, response_format, max_output_tokens):
    schema = json.dumps(native_schema(response_format), ensure_ascii=False)
    # Each UTF-8 byte is charged as one estimated input token, plus framing headroom.
    return (
        sum(len(text.encode("utf-8")) for text in (system_prompt, user_prompt, schema))
        + 256
        + max_output_tokens
    )


# Provisional quota headroom per page image. Metered responses settle actual usage.
PDF_PAGE_IMAGE_TOKENS = 4096


def pdf_content(key, operation):
    limits = {
        "question_generation": (
            settings.GRAIDER_ASSIGNMENT_PDF_ENABLED,
            settings.GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES,
            settings.GRAIDER_MAX_ASSIGNMENT_CHARS,
        ),
        "answer_mapping": (
            settings.GRAIDER_SUBMISSION_PDF_ENABLED,
            settings.GRAIDER_MAX_SUBMISSION_UPLOAD_BYTES,
            settings.GRAIDER_MAX_RESPONSE_CHARS,
        ),
    }
    if operation not in limits:
        raise PDFInputError()
    enabled, byte_limit, text_limit = limits[operation]
    if not enabled:
        raise PDFInputError()
    byte_limit = min(byte_limit, 49_000_000)
    try:
        with default_storage.open(key, "rb") as stream:
            data = stream.read(byte_limit + 1)
        if len(data) > byte_limit:
            raise PDFInputError()
        reader = inspect_pdf(BytesIO(data))
        pages = len(reader.pages)
        # Reserve text headroom without interpreting the document locally.
        text_tokens = min(len(data), text_limit)
    except Exception:
        # Storage errors can include signed URLs. Keep exception details private.
        raise PDFInputError() from None

    encoded = base64.b64encode(data).decode("ascii")
    return encoded, text_tokens + pages * PDF_PAGE_IMAGE_TOKENS


def _validate(result, response_format):
    if result.outcome != "returned":
        return None, result.outcome
    if not result.text.strip():
        return None, "empty"
    try:
        data = json.loads(result.text)
    except (ValueError, RecursionError):
        return None, "malformed"
    try:
        return response_format.model_validate(data, strict=True, extra="forbid"), "succeeded"
    except ValidationError:
        return None, "invalid"


def _tokens(usage, details):
    # LangChain includes Claude cache reads and writes in input_tokens and
    # OpenAI reasoning in output_tokens. Detail counts are subsets, never added.
    if not usage:
        return {}
    tokens = {k: usage.get(k) for k in ("input_tokens", "output_tokens", "total_tokens")}
    if not all(type(v) is int and v >= 0 for v in tokens.values()):
        return {}
    if (
        not tokens["total_tokens"]
        or tokens["input_tokens"] + tokens["output_tokens"] != tokens["total_tokens"]
    ):
        return {}
    for key, fields in (
        ("input_token_details", ("cache_read", "cache_creation")),
        ("output_token_details", ("reasoning",)),
    ):
        for field in fields:
            value = (usage.get(key) or {}).get(field)
            if type(value) is int and value >= 0:
                details[field] = value
    if ephemeral := sum(
        (usage.get("input_token_details") or {}).get(key, 0) or 0
        for key in ("ephemeral_5m_input_tokens", "ephemeral_1h_input_tokens")
    ):
        details["cache_creation"] = ephemeral
    if details.get("cache_read", 0) + details.get("cache_creation", 0) > tokens["input_tokens"]:
        # Discard inconsistent breakdowns, preserving the actual aggregate charge.
        details.pop("cache_read", None)
        details.pop("cache_creation", None)
    return tokens


class ProviderService:
    def __init__(self, client=None):
        self.client = client

    def parse(
        self,
        *,
        user,
        operation,
        config,
        response_format,
        system_prompt,
        user_prompt,
        accounting,
        pdf_key=None,
        shared_prefix="",
    ):
        pdf, pdf_tokens = pdf_content(pdf_key, operation) if pdf_key else (None, 0)
        if shared_prefix and (
            operation not in ("answer_mapping", "submission_grading")
            or not user_prompt.startswith(shared_prefix)
            or len(shared_prefix) >= len(user_prompt)
        ):
            raise LLMConfigurationError("Invalid AI prompt boundary.")
        request = ProviderRequest(
            config, response_format, system_prompt, user_prompt, pdf, shared_prefix
        )
        try:
            send = self.client or build_adapter(config)
        except Exception:
            raise LLMConfigurationError("AI provider is unavailable.") from None

        row = accounting.reserve(
            user=user,
            operation=operation,
            model=config.model,
            estimated_tokens=_estimate_tokens(
                system_prompt, user_prompt, response_format, config.max_output_tokens
            )
            + pdf_tokens,
            details={
                "provider": config.provider,
                "prompt_version": config.prompt_version,
                "schema": config.response_schema,
                "transport": "responses" if config.provider == "openai" else "messages",
            },
        )
        start = monotonic()
        try:
            with provider_timing(row.pk, operation, config.model):
                result = send(request)
        except Exception:
            # Exception text, chained causes and request bodies can contain private work.
            logger.warning("Unexpected background AI request failure.")
            result = ProviderResult(outcome="uncertain")
        details = {"duration_ms": round((monotonic() - start) * 1000)}
        parsed, outcome = _validate(result, response_format)
        details["outcome"] = outcome
        tokens = _tokens(result.usage, details)
        if outcome == "uncertain":
            status = "uncertain"
        elif outcome in ("busy", "quota", "rejected"):
            status = "failed"
        elif not tokens:
            status = "unmetered"
        else:
            status = "succeeded" if parsed else "failed"
        accounting.finish(
            row,
            output=parsed.model_dump(mode="json") if parsed else {},
            status=status,
            request_id=result.request_id,
            details=details,
            **tokens,
        )
        if outcome == "quota":
            raise LLMSpendLimitError("Provider spending limit reached.")
        if outcome == "busy":
            raise LLMTransientError("Provider rate limit reached.")
        if parsed is None:
            raise LLMGenerationError("AI request did not return a usable response.")
        return parsed
