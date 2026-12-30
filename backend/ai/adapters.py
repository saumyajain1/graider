"""One native structured response per call. Load SDKs only in workers that need them."""

from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from threading import Lock

from pydantic import BaseModel, SecretStr

from ai.exceptions import LLMConfigurationError
from config.ai_config import TASKS, TaskConfig, provider_key, resolve_task


@dataclass(frozen=True, repr=False)
class ProviderRequest:
    config: TaskConfig
    response_format: type[BaseModel]
    system_prompt: str
    user_prompt: str
    pdf: str | None
    shared_prefix: str = ""

    def content(self, kind, marker, attachment):
        if self.shared_prefix and marker:
            blocks = [
                {"type": kind, "text": self.shared_prefix, **marker},
                {"type": kind, "text": self.user_prompt[len(self.shared_prefix) :]},
            ]
        elif self.pdf:
            blocks = [{"type": kind, "text": self.user_prompt}]
        else:
            return self.user_prompt
        if self.pdf:
            blocks.append(attachment(self.pdf))
        return blocks


@dataclass(frozen=True, repr=False)
class ProviderResult:
    text: str = ""
    outcome: str = "returned"
    usage: dict | None = None
    request_id: str = ""


def native_schema(response_format):
    """Common strict subset. Pydantic checks bounds and cross-field rules locally."""
    schema = response_format.model_json_schema()

    def normalize(node):
        if isinstance(node, list):
            for value in node:
                normalize(value)
        elif isinstance(node, dict):
            for key in (
                "default",
                "minLength",
                "maxLength",
                "minimum",
                "maximum",
                "exclusiveMinimum",
                "minItems",
            ):
                node.pop(key, None)
            if node.get("type") == "object":
                node.update(required=list(node["properties"]), additionalProperties=False)
            for value in node.values():
                normalize(value)

    normalize(schema)
    return schema


def _rejection(exc):
    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None) or {}
    error = body.get("error", body) if isinstance(body, dict) else {}
    codes = [error.get(k) for k in ("type", "code")] if isinstance(error, dict) else []
    if status == 402 or any(
        code
        in (
            "billing_error",
            "insufficient_quota",
            "project_spend_limit_exceeded",
            "organization_spend_limit_exceeded",
            "organization_usage_limit_exceeded",
            "credit_balance_exhausted",
            "billing_hard_limit_reached",
        )
        for code in codes
    ):
        outcome = "quota"
    elif status == 429:
        outcome = "busy"
    elif status is None or status >= 500 or status == 408:
        outcome = "uncertain"
    else:
        outcome = "rejected"
    return ProviderResult(outcome=outcome, request_id=getattr(exc, "request_id", None) or "")


def _invoke(model, request, content, **kwargs):
    from langchain_core.globals import set_debug
    from langchain_core.messages import HumanMessage, SystemMessage
    from langsmith import tracing_context

    # Keep the raw AIMessage. LangChain's JSON parsers can repair truncated JSON.
    # The debug console callback prints prompts even with tracing disabled.
    set_debug(False)
    with tracing_context(enabled=False):
        return model.invoke(
            [SystemMessage(request.system_prompt), HumanMessage(content)],
            config={"callbacks": []},
            max_tokens=request.config.max_output_tokens,
            **kwargs,
        )


# The pinned LangChain Responses adapter drops cache_write_tokens. Capture
# only that count from the same non-streaming HTTP response, scoped to invoke.
_cache_writes = ContextVar("openai_cache_writes", default=None)


def _read_cache_writes(response):
    if response.is_success:
        response.read()
        try:
            count = response.json()["usage"]["input_tokens_details"]["cache_write_tokens"]
        except (KeyError, TypeError, ValueError, RecursionError):
            return
        if type(count) is int and count >= 0:
            _cache_writes.set(count)


def _openai_pdf(pdf):
    return {
        "type": "input_file",
        "filename": "document.pdf",
        "file_data": "data:application/pdf;base64," + pdf,
    }


def _claude_pdf(pdf):
    return {
        "type": "document",
        "source": {"type": "base64", "media_type": "application/pdf", "data": pdf},
    }


def _openai(options):
    from langchain_openai import ChatOpenAI
    from openai import DefaultHttpxClient, OpenAIError

    model = ChatOpenAI(
        **options,
        base_url="https://api.openai.com/v1",
        use_responses_api=True,
        output_version="responses/v1",
        store=False,
        include_response_headers=True,
        # Do not follow redirects that would replay a private request.
        http_client=DefaultHttpxClient(
            follow_redirects=False, event_hooks={"response": [_read_cache_writes]}
        ),
    )

    def send(request):
        # Earlier models (including Mini) only support implicit caching.
        explicit = request.shared_prefix and request.config.model == "gpt-6-luna"
        marker = {"prompt_cache_breakpoint": {"mode": "explicit"}} if explicit else None
        content = request.content("input_text", marker, _openai_pdf)
        # The pinned SDK predates prompt_cache_options. Explicit-only mode
        # suppresses the implicit write at the end of the student's answer.
        kwargs = {"extra_body": {"prompt_cache_options": {"mode": "explicit"}}} if explicit else {}
        fmt = {
            "type": "json_schema",
            "name": request.response_format.__name__,
            "strict": True,
            "schema": native_schema(request.response_format),
        }
        token = _cache_writes.set(None)
        try:
            message = _invoke(
                model,
                request,
                content,
                text={"format": fmt},
                reasoning={"effort": request.config.reasoning_effort},
                **kwargs,
            )
        except OpenAIError as exc:
            return _rejection(exc)
        finally:
            writes = _cache_writes.get()
            _cache_writes.reset(token)
        if writes is not None and message.usage_metadata:
            message.usage_metadata.setdefault("input_token_details", {})["cache_creation"] = writes
        meta = message.response_metadata
        blocks = message.content
        texts = [b["text"] for b in blocks if b["type"] == "text"]
        outcome = "returned"
        if any(b["type"] == "refusal" for b in blocks):
            outcome = "refused"
        elif meta.get("status") == "incomplete":
            outcome = "truncated"
        elif meta.get("status") != "completed" or any(
            b["type"] not in ("text", "reasoning") for b in blocks
        ):
            outcome = "invalid"
        elif len(texts) > 1:
            outcome = "duplicate"
        return ProviderResult(
            texts[0] if texts else "",
            outcome,
            message.usage_metadata,
            meta["headers"].get("x-request-id", ""),
        )

    return send


def _claude(options):
    from anthropic import APIError
    from langchain_anthropic import ChatAnthropic

    model = ChatAnthropic(**options, base_url="https://api.anthropic.com")
    model._client._client.follow_redirects = False

    def send(request):
        content = request.content("text", {"cache_control": {"type": "ephemeral"}}, _claude_pdf)
        fmt = {"type": "json_schema", "schema": native_schema(request.response_format)}
        output_config = {"format": fmt}
        if request.config.reasoning_effort is not None:
            output_config["effort"] = request.config.reasoning_effort
        try:
            message = _invoke(model, request, content, output_config=output_config)
        except APIError as exc:
            return _rejection(exc)
        meta = message.response_metadata
        outcome = {
            "end_turn": "returned",
            "max_tokens": "truncated",
            "model_context_window_exceeded": "truncated",
            "refusal": "refused",
        }.get(meta.get("stop_reason"), "invalid")
        # ChatAnthropic collapses exactly one plain text block to a string.
        text = message.content
        if not isinstance(text, str):
            blocks = text
            text = ""
            if outcome == "returned":
                # Haiku may prepend adaptive thinking. Never persist it or
                # join partial answers into a single apparently valid result.
                if not blocks:
                    outcome = "empty"
                elif sum(b["type"] == "text" for b in blocks) > 1:
                    outcome = "duplicate"
                elif blocks[-1]["type"] == "text" and all(
                    b["type"] in ("thinking", "redacted_thinking") for b in blocks[:-1]
                ):
                    text = blocks[-1]["text"]
                else:
                    outcome = "invalid"
        # ChatAnthropic turns missing usage into zeroes. Preserve the reservation
        # unless the raw message actually included both token counts.
        raw = meta.get("usage") or {}
        metered = all(
            type(raw.get(k)) is int and raw[k] >= 0 for k in ("input_tokens", "output_tokens")
        )
        return ProviderResult(
            text, outcome, message.usage_metadata if metered else None, meta.get("id", "")
        )

    return send


_client_lock = Lock()


@lru_cache(maxsize=16)
def _client(provider, model, timeout, key):
    options = dict(
        model=model,
        api_key=key,
        timeout=timeout,
        max_retries=0,
        cache=False,
        verbose=False,
        disable_streaming=True,
    )
    return _openai(options) if provider == "openai" else _claude(options)


def build_adapter(config):
    # lru_cache alone allows simultaneous cold misses. Lock only construction,
    # never invoke. Prompts, effort, schemas and token caps stay request-local.
    key = SecretStr(provider_key(config.provider))
    with _client_lock:
        return _client(config.provider, config.model, config.timeout_seconds, key)


def prepare_clients():
    """Best-effort startup in the worker only. Frozen jobs can need other clients."""
    for operation in TASKS:
        try:
            build_adapter(resolve_task(operation))
        except LLMConfigurationError:
            continue  # Missing credentials and unused task settings are allowed.
        except Exception:
            import logging

            logging.getLogger(__name__).warning(
                "AI client initialization deferred for %s.", operation
            )
