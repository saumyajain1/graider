"""Exercise the installed LangChain integrations and both SDKs down to HTTP."""

import base64
import json
import os
from unittest.mock import Mock, patch

import httpx
import httpx2
from ai import adapters, operations, providers
from ai.exceptions import (
    LLMConfigurationError,
    LLMGenerationError,
    LLMSpendLimitError,
    LLMTransientError,
    PDFInputError,
)
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import connection
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from apps.grading.models import GradingResult, LLMQuotaLock, LLMUsage
from apps.grading.tests.test_uploads import PRIVATE_TEST_STORAGE, pdf_with_pages
from config import ai_config

from ..scheduler import claim_next, run_claim
from .test_admission import JobFixtures
from .test_contract import FIXTURE

CASE = json.loads(FIXTURE.read_text())
OUTPUTS = {
    "question_generation": {"parts": [{"text": "Question?", "max_marks": 5}]},
    "reference_answer": {"answer_text": "4"},
    "rubric_generation": {
        "criteria": [{"title": "Method", "description": "Addition", "max_points": 5}]
    },
    "answer_mapping": {
        "answers": [
            {
                "part_key": "Q1",
                "extraction_status": "partial",
                "extraction_issue": "blur",
                "mapping_issue": None,
                "extracted_answer_text": "2+2=5",
            }
        ]
    },
    "submission_grading": CASE["response"],
}
PROFILES = {
    "openai_primary": "gpt-6-luna",
    "openai_mini": "gpt-5.4-mini",
    "claude_primary": "claude-haiku-5-5",
}


class Transport:
    def setUp(self):
        super().setUp()
        self.requests = []
        self.failure = None
        self.enterContext(
            patch.dict(
                os.environ,
                OPENAI_API_KEY="openai-synthetic",
                ANTHROPIC_API_KEY="anthropic-synthetic",
            )
        )
        for lib in (httpx, httpx2):
            self.enterContext(
                patch.object(lib.HTTPTransport, "handle_request", side_effect=self.send)
            )

    def send(self, request):
        self.requests.append(request)
        anthropic = request.url.host == "api.anthropic.com"
        lib = httpx2 if anthropic else httpx
        if self.failure == "redirect" and len(self.requests) == 1:
            return lib.Response(307, headers={"location": "/v1/unexpected"})
        if self.failure == "timeout":
            raise lib.ReadTimeout("secret", request=request)
        if isinstance(self.failure, tuple):
            status, code = self.failure
            return lib.Response(
                status,
                json={
                    "type": "error",
                    "error": {"code": code, "type": code, "message": "sensitive-error"},
                },
            )
        output = self.output(request)
        text = {
            "malformed": '{"answer_text":"4"',
            "empty": "",
            "invalid": '{"answer_text":""}',
        }.get(self.failure, json.dumps(output))
        count = 2 if self.failure == "duplicate" else 1
        data = dict(
            id="msg_test",
            model=json.loads(request.content)["model"],
            usage=dict(input_tokens=13, output_tokens=5),
        )
        if anthropic:
            data.update(
                type="message",
                role="assistant",
                stop_reason={"truncated": "max_tokens", "refused": "refusal"}.get(
                    self.failure, "end_turn"
                ),
                content=[dict(type="text", text=text)] * count,
            )
            if self.failure == "thinking":
                data["content"][:0] = [
                    dict(type="thinking", thinking="private", signature="signature"),
                    dict(type="redacted_thinking", data="private"),
                ]
            data["usage"].update(cache_read_input_tokens=4, cache_creation_input_tokens=3)
        else:
            blocks = [dict(type="output_text", text=text, annotations=[])] * count
            if self.failure == "refused":
                blocks = [dict(type="refusal", refusal="secret")]
            data.update(
                object="response",
                created_at=1,
                status="incomplete" if self.failure == "truncated" else "completed",
                output=[
                    dict(
                        id="msg",
                        role="assistant",
                        type="message",
                        status="completed",
                        content=blocks,
                    )
                ],
            )
            data["usage"].update(
                total_tokens=18,
                input_tokens_details={"cached_tokens": 4, "cache_write_tokens": 3},
                output_tokens_details={"reasoning_tokens": 2},
            )
        if self.failure == "missing_writes":
            data["usage"]["input_tokens_details"].pop("cache_write_tokens")
        if self.failure == "missing_usage":
            data.pop("usage")
        if self.failure == "incomplete_usage":
            data["usage"].pop("output_tokens")
        return lib.Response(
            200, json=data, headers={"x-request-id": "req_test", "request-id": "req_test"}
        )


class ProviderTests(Transport, SimpleTestCase):
    def output(self, request):
        return OUTPUTS[self.operation]

    def call(self, profile, operation="reference_answer", **kwargs):
        self.operation = operation
        self.accounting = Mock()
        with patch.dict(os.environ, GRAIDER_AI_PROFILE=profile):
            config = ai_config.resolve_task(operation)
            system, user, _ = CASE["expected"]["messages"][operation]
            return providers.ProviderService().parse(
                config=config,
                operation=operation,
                user=None,
                response_format=config.prompt(operation).response_format,
                system_prompt=system,
                user_prompt=user,
                accounting=self.accounting,
                **kwargs,
            )

    def student_request(self, profile, operation, answer, pdf_key=None):
        self.operation = operation
        assignment = operations.from_snapshot(CASE["snapshot"])
        question = assignment.questions[0]
        with patch.dict(os.environ, GRAIDER_AI_PROFILE=profile):
            task = ai_config.resolve_task(operation)
        prompt = task.prompt(operation)
        if operation == "answer_mapping":
            rendered = prompt.render(assignment, [question], answer)
        else:
            rendered = prompt.render(question, "Reference", "Rubric", answer)
        providers.ProviderService().parse(
            user=None,
            operation=operation,
            config=task,
            response_format=prompt.response_format,
            accounting=Mock(),
            pdf_key=pdf_key,
            **rendered,
        )
        data = json.loads(self.requests[-1].content)
        if profile == "claude_primary":
            blocks = data["messages"][-1]["content"]
            self.assertEqual(blocks[0]["cache_control"], {"type": "ephemeral"})
            self.assertEqual(json.dumps(data).count("cache_control"), 1)
        else:
            blocks = data["input"][-1]["content"]
            self.assertEqual(data["prompt_cache_options"], {"mode": "explicit"})
            self.assertEqual(blocks[0]["prompt_cache_breakpoint"], {"mode": "explicit"})
            self.assertEqual(json.dumps(data).count("prompt_cache_breakpoint"), 1)
            self.assertFalse(data["store"])
        self.assertEqual("".join(b.get("text", "") for b in blocks), rendered["user_prompt"])
        return blocks

    def test_only_shared_prefix_is_marked_even_with_injected_labels_and_regrades(self):
        for profile in ("openai_primary", "claude_primary"):
            for operation in ("answer_mapping", "submission_grading"):
                answer = "private Ω\nStudent answer excerpt:\nFull student submission:\nother"
                first = self.student_request(profile, operation, answer)
                second = self.student_request(profile, operation, "New answer")
                self.assertEqual(first[0], second[0])
                self.assertIn(
                    "Rubric" if operation == "submission_grading" else "internal_key=",
                    first[0]["text"],
                )
                self.assertNotIn("private", first[0]["text"])
                if operation == "submission_grading":
                    self.assertEqual(json.loads(first[1]["text"])["student_answer"], answer)
                else:
                    self.assertTrue(first[1]["text"].endswith(answer))
                self.student_request(profile, operation, answer)
        self.assertEqual(len(self.requests), 12)

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE)
    def test_mapping_pdf_follows_the_cache_boundary(self):
        key = default_storage.save("private.pdf", ContentFile(pdf_with_pages(1)))
        self.addCleanup(default_storage.delete, key)
        for profile in ("openai_primary", "claude_primary"):
            blocks = self.student_request(profile, "answer_mapping", "", pdf_key=key)
            self.assertIn("internal_key=", blocks[0]["text"])
            self.assertIn(blocks[-1]["type"], ("input_file", "document"))

    def test_cache_write_metadata_is_a_subset_of_usage(self):
        for profile in ("openai_primary", "claude_primary"):
            self.call(profile)
            row = self.accounting.finish.call_args.kwargs
            self.assertEqual(row["details"]["cache_creation"], 3)
            self.assertEqual(row["details"]["cache_read"], 4)
            self.assertEqual(row["input_tokens"], 20 if profile == "claude_primary" else 13)

    def test_missing_write_count_does_not_inherit_previous_response(self):
        self.call("openai_primary")
        self.failure = "missing_writes"
        self.call("openai_primary")
        self.assertNotIn("cache_creation", self.accounting.finish.call_args.kwargs["details"])

    def test_haiku_reasoning_is_ignored_and_effort_is_independent_of_openai(self):
        self.failure = "thinking"
        with patch.dict(
            os.environ,
            OPENAI_REFERENCE_REASONING_EFFORT="high",
            GRAIDER_AI_REFERENCE_ANSWER_REASONING_EFFORT="low",
        ):
            self.assertEqual(self.call("claude_primary").answer_text, "4")
        self.assertNotIn("private", str(self.accounting.finish.call_args))
        self.assertEqual(json.loads(self.requests[0].content)["output_config"]["effort"], "low")
        with (
            patch.dict(os.environ, GRAIDER_AI_REFERENCE_ANSWER_REASONING_EFFORT="none"),
            self.assertRaises(LLMConfigurationError),
        ):
            self.call("claude_primary")
        self.assertEqual(len(self.requests), 1)

    def test_worker_prepares_only_selected_clients_without_dispatch_and_respects_key_changes(self):
        with (
            patch.dict(
                os.environ, GRAIDER_AI_PROFILE="claude_primary", ANTHROPIC_API_KEY="startup-test"
            ),
            patch.object(adapters, "_openai") as other,
            patch.object(adapters, "_claude", wraps=adapters._claude) as create,
        ):
            adapters.prepare_clients()
            self.assertFalse(self.requests)
            other.assert_not_called()
            count = create.call_count
            self.assertGreater(count, 0)
            for task in OUTPUTS:
                self.call("claude_primary", task)
            self.assertEqual(create.call_count, count)
            os.environ["ANTHROPIC_API_KEY"] = "changed"
            self.call("claude_primary")
            self.assertEqual(self.requests[-1].headers["authorization"], "Bearer changed")
            os.environ["ANTHROPIC_API_KEY"] = ""
            adapters.prepare_clients()
            with self.assertRaises(LLMConfigurationError):
                self.call("claude_primary")

    def test_native_schema_endpoint_model_limits_and_metering_for_every_task(self):
        for profile, model in PROFILES.items():
            claude = profile == "claude_primary"
            for operation, task in ai_config.TASKS.items():
                cap = task.output_tokens
                with self.subTest(profile=profile, operation=operation):
                    self.requests.clear()
                    parsed = self.call(profile, operation)
                    (request,) = self.requests
                    system, user, schema = CASE["expected"]["messages"][operation]
                    if operation == "answer_mapping":
                        schema = "AnswerMappingV2"
                    self.assertEqual(type(parsed).__name__, schema)
                    payload = json.loads(request.content)
                    self.assertNotIn("prompt_cache_options", payload)
                    self.assertNotIn("cache_control", str(payload))
                    self.assertEqual(payload["model"], model)
                    self.assertNotIn("synthetic", str(payload))
                    self.assertNotIn("tools", payload)
                    self.assertEqual(request.extensions["timeout"]["read"], 60)
                    if claude:
                        self.assertEqual(str(request.url), "https://api.anthropic.com/v1/messages")
                        self.assertEqual(
                            request.headers["authorization"], "Bearer anthropic-synthetic"
                        )
                        self.assertNotIn("openai-synthetic", str(dict(request.headers)))
                        self.assertEqual(payload["system"], system)
                        self.assertEqual(payload["messages"], [{"role": "user", "content": user}])
                        self.assertEqual(payload["max_tokens"], cap)
                        self.assertNotIn("reasoning", payload)
                        self.assertNotIn("store", payload)
                        self.assertEqual(
                            payload["output_config"]["effort"],
                            "low" if operation == "question_generation" else "medium",
                        )
                        fmt = payload["output_config"]["format"]
                    else:
                        self.assertEqual(str(request.url), "https://api.openai.com/v1/responses")
                        self.assertEqual(
                            request.headers["authorization"], "Bearer openai-synthetic"
                        )
                        self.assertNotIn("anthropic-synthetic", str(dict(request.headers)))
                        self.assertEqual([m["content"] for m in payload["input"]], [system, user])
                        self.assertIs(payload["store"], False)
                        self.assertEqual(payload["max_output_tokens"], cap)
                        self.assertEqual(
                            payload["reasoning"]["effort"],
                            "low" if operation == "question_generation" else "medium",
                        )
                        fmt = payload["text"]["format"]
                        self.assertTrue(fmt["strict"])
                    self.assertEqual(fmt["type"], "json_schema")
                    self.assertFalse(fmt["schema"]["additionalProperties"])
                    self.accounting.reserve.assert_called_once()
                    self.accounting.finish.assert_called_once()
                    row = self.accounting.finish.call_args.kwargs
                    self.assertEqual(row["total_tokens"], 25 if claude else 18)
                    self.assertEqual(row["details"]["cache_read"], 4)
                    self.assertEqual(row["details"].get("reasoning", 0), 0 if claude else 2)
                    self.assertGreaterEqual(row["details"]["duration_ms"], 0)

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE)
    def test_full_inline_pdf_in_both_modes_and_no_other_task(self):
        pdf = pdf_with_pages(2)
        key = default_storage.save("private.pdf", ContentFile(pdf))
        self.addCleanup(default_storage.delete, key)
        encoded = base64.b64encode(pdf).decode()
        for profile in PROFILES:
            for operation in OUTPUTS:
                if operation not in ("question_generation", "answer_mapping"):
                    with self.assertRaises(PDFInputError):
                        self.call(profile, operation, pdf_key=key)
                    self.accounting.reserve.assert_not_called()
                    continue
                self.call(profile, operation, pdf_key=key)
                payload = json.loads(self.requests[-1].content)
                self.assertNotIn(key, str(payload))
                if profile == "claude_primary":
                    block = payload["messages"][0]["content"][1]
                    self.assertEqual(
                        block,
                        {
                            "type": "document",
                            "source": {
                                "type": "base64",
                                "media_type": "application/pdf",
                                "data": encoded,
                            },
                        },
                    )
                else:
                    self.assertEqual(
                        payload["input"][-1]["content"][1],
                        {
                            "type": "input_file",
                            "filename": "document.pdf",
                            "file_data": "data:application/pdf;base64," + encoded,
                        },
                    )
        self.assertEqual(len(self.requests), 6)

    @override_settings(GRAIDER_ASSIGNMENT_PDF_ENABLED=False, GRAIDER_SUBMISSION_PDF_ENABLED=False)
    def test_disabled_pdf_never_reads_or_reserves(self):
        with patch.object(default_storage, "open") as read:
            for task in ("answer_mapping", "question_generation"):
                with self.assertRaises(PDFInputError):
                    self.call("claude_primary", task, pdf_key="private")
                self.accounting.reserve.assert_not_called()
            read.assert_not_called()

    def test_no_partial_output_no_repair_and_reconcile_billed_failures(self):
        for profile in PROFILES:
            for failure in ("malformed", "invalid", "refused", "empty", "duplicate", "truncated"):
                with self.subTest(profile=profile, failure=failure):
                    self.failure = failure
                    self.requests.clear()
                    with self.assertRaises(LLMGenerationError):
                        self.call(profile)
                    self.assertEqual(len(self.requests), 1)
                    row = self.accounting.finish.call_args.kwargs
                    self.assertEqual(row["status"], "failed")
                    self.assertEqual(row["details"]["outcome"], failure)
                    self.assertGreater(row["total_tokens"], 0)
                    self.assertFalse(row.get("output"))

    def test_no_sdk_retry_or_content_leak_and_uncertain_charges_retained(self):
        for profile in PROFILES:
            for failure, error, status in (
                ((429, "rate_limit_error"), LLMTransientError, "failed"),
                ((429, "insufficient_quota"), LLMSpendLimitError, "failed"),
                ((402, "billing_error"), LLMSpendLimitError, "failed"),
                ((500, "api_error"), LLMGenerationError, "uncertain"),
                ("timeout", LLMGenerationError, "uncertain"),
            ):
                with (
                    self.subTest(profile=profile, failure=failure),
                    self.assertLogs(level="DEBUG") as logs,
                ):
                    import logging

                    logging.info("start")
                    self.failure = failure
                    self.requests.clear()
                    with self.assertRaises(error) as exc:
                        self.call(profile)
                    self.assertEqual(len(self.requests), 1)
                    self.assertEqual(self.accounting.finish.call_args.kwargs["status"], status)
                    for value in (
                        "sensitive-error",
                        "-synthetic",
                        CASE["expected"]["messages"]["reference_answer"][1],
                    ):
                        self.assertNotIn(value, str(logs.output) + str(exc.exception))

    def test_incomplete_usage_never_releases_the_reservation(self):
        for profile in PROFILES:
            for failure in ("missing_usage", "incomplete_usage"):
                with self.subTest(profile=profile, failure=failure):
                    self.failure = failure
                    self.requests.clear()
                    if failure == "incomplete_usage" and profile.startswith("openai"):
                        # ChatOpenAI rejects this malformed envelope before returning a message.
                        with self.assertRaises(LLMGenerationError):
                            self.call(profile)
                        expected = "uncertain"
                    else:
                        self.call(profile)
                        expected = "unmetered"
                    self.assertEqual(len(self.requests), 1)
                    self.assertEqual(self.accounting.finish.call_args.kwargs["status"], expected)

    def test_redirect_cannot_resend_a_private_request(self):
        self.failure = "redirect"
        for profile in PROFILES:
            self.requests.clear()
            with self.subTest(profile=profile), self.assertRaises(LLMGenerationError):
                self.call(profile)
            self.assertEqual(len(self.requests), 1)

    def test_debug_and_tracing_flags_cannot_capture_work(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO

        from langchain_core.globals import set_debug

        self.addCleanup(set_debug, False)
        buffer = StringIO()
        with (
            patch.dict(os.environ, LANGSMITH_TRACING="true", LANGCHAIN_TRACING_V2="true"),
            patch(
                "langchain_core.tracers.langchain.LangChainTracer.__init__", return_value=None
            ) as trace,
            redirect_stdout(buffer),
            redirect_stderr(buffer),
        ):
            for profile in PROFILES:
                set_debug(True)
                self.call(profile)
        trace.assert_not_called()
        self.assertNotIn("answer_text", buffer.getvalue())
        self.assertNotIn("osmosis", buffer.getvalue())

    def test_unsupported_model_or_effort_and_missing_key_are_pre_dispatch(self):
        for settings in (
            {"OPENAI_ARTIFACT_MODEL": "gpt-99"},
            {"OPENAI_ARTIFACT_MODEL": "gpt-5.4-mini", "OPENAI_REFERENCE_REASONING_EFFORT": "max"},
        ):
            with patch.dict(os.environ, settings), self.assertRaises(LLMConfigurationError):
                ai_config.resolve_task("reference_answer")
        with patch.dict(os.environ, ANTHROPIC_API_KEY=""), self.assertRaises(LLMConfigurationError):
            self.call("claude_primary")
        self.accounting.reserve.assert_not_called()
        self.assertFalse(self.requests)


@override_settings(GRAIDER_AI_JOBS_ENABLED=True)
class MixedJobTests(Transport, JobFixtures, TransactionTestCase):
    def output(self, request):
        self.assertFalse(connection.in_atomic_block)
        if (
            request.url.host == "api.anthropic.com"
            or json.loads(request.content)["text"]["format"]["name"] == "AnswerMappingV2"
        ):
            return OUTPUTS["answer_mapping"]
        return {
            **CASE["response"],
            "criteria": [
                {"criterion_id": c.pk, "score": 1, "feedback": "OK"}
                for c in self.question.rubric_criteria.all()
            ],
        }

    def test_fresh_regrade_repeats_scoring_with_the_same_shared_prefix(self):
        LLMQuotaLock.objects.get_or_create(pk=1)
        with patch.dict(os.environ, GRAIDER_AI_PROFILE="openai_primary"):
            for regrade in (False, True):
                job = self.enqueue(options={"regrade": regrade})
                while claim := claim_next():
                    run_claim(*claim)
                job.refresh_from_db()
                self.assertEqual(job.state, "succeeded")
        mapping, first, second = [
            json.loads(r.content)["input"][-1]["content"] for r in self.requests
        ]
        self.assertIn("prompt_cache_breakpoint", mapping[0])
        self.assertIn("prompt_cache_breakpoint", first[0])
        self.assertEqual(first, second)
        self.assertEqual(LLMUsage.objects.filter(details__cache_creation=3).count(), 3)

    def test_mixed_job_freezes_routing_and_new_regrade_uses_current_profile(self):
        LLMQuotaLock.objects.get_or_create(pk=1)
        with patch.dict(
            os.environ,
            GRAIDER_AI_PROFILE="claude_primary",
            GRAIDER_AI_SUBMISSION_GRADING_PROFILE="openai_mini",
        ):
            job = self.enqueue()
        while claim := claim_next():
            run_claim(*claim)
        job.refresh_from_db()
        self.assertEqual(job.state, "succeeded")
        self.assertEqual(
            [r.url.host for r in self.requests], ["api.anthropic.com", "api.openai.com"]
        )
        self.assertEqual(
            [u.details["provider"] for u in LLMUsage.objects.order_by("pk")],
            ["anthropic", "openai"],
        )
        self.assertTrue(GradingResult.objects.exists())
        with patch.dict(
            os.environ,
            GRAIDER_AI_PROFILE="claude_primary",
            OPENAI_API_KEY="",
            OPENAI_TIMEOUT_SECONDS="bad",
        ):
            fresh = self.enqueue(options={"regrade": True})
        config = fresh.input_snapshot["configuration"]
        self.assertEqual(set(config), {"submission_grading"})
        self.assertEqual(config["submission_grading"]["provider"], "anthropic")

    def test_retry_shows_original_providers_and_reuses_the_saved_mapping(self):
        from ..job_management import retry_job
        from ..serializers import JobDetailSerializer

        LLMQuotaLock.objects.get_or_create(pk=1)
        with patch.dict(
            os.environ,
            GRAIDER_AI_PROFILE="claude_primary",
            GRAIDER_AI_SUBMISSION_GRADING_PROFILE="openai_mini",
        ):
            job = self.enqueue()
        run_claim(*claim_next())
        self.failure = "truncated"
        run_claim(*claim_next())
        job.refresh_from_db()
        self.assertEqual(job.state, "failed")
        self.assertFalse(GradingResult.objects.exists())
        self.assertEqual(
            JobDetailSerializer(job).data["provider_labels"],
            ["Answer matching · Claude (Anthropic)", "Grading · OpenAI"],
        )
        self.failure = None
        with patch.dict(os.environ, ANTHROPIC_API_KEY="", GRAIDER_AI_PROFILE="claude_primary"):
            retry_job(owner=self.owner, job_id=job.pk)
            while claim := claim_next():
                run_claim(*claim)
        self.assertEqual(
            [r.url.host for r in self.requests],
            ["api.anthropic.com", "api.openai.com", "api.openai.com"],
        )
        self.assertTrue(GradingResult.objects.exists())

    def test_upload_limits_only_disclose_safe_operation_labels(self):
        client = APIClient()
        client.force_authenticate(self.owner)
        with patch.dict(
            os.environ,
            GRAIDER_AI_PROFILE="claude_primary",
            GRAIDER_AI_REFERENCE_ANSWER_PROFILE="openai_mini",
            GRAIDER_AI_ANSWER_MAPPING_PROFILE="secret-invalid",
        ):
            response = client.get("/api/upload-limits")
        self.assertEqual(
            response.data["ai_providers"],
            {
                **dict.fromkeys(OUTPUTS, "Claude (Anthropic)"),
                "reference_answer": "OpenAI",
                "answer_mapping": "Unavailable",
            },
        )
        self.assertNotIn("synthetic", str(response.data))
