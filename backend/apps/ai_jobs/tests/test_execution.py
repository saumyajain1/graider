import base64
import json
import os
import socket
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from ai.adapters import ProviderResult
from ai.output_schemas import (
    AnswerMappingV2,
    GeneratedQuestionGradeSchema,
    GeneratedQuestionSetSchema,
    GeneratedReferenceAnswerSchema,
    GeneratedRubricSchema,
    SubmissionAnswerMappingSchema,
)
from common.fingerprints import fingerprint
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import close_old_connections, connection, connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from PIL import Image, ImageDraw
from rest_framework.test import APIClient

from apps.ai_jobs.usage import reserve_usage
from apps.grading.models import GradingResult, LLMQuotaLock, LLMUsage, SubmissionAnswerPart
from apps.grading.tests.test_uploads import PRIVATE_TEST_STORAGE, pdf_with_pages

from ..execution import execute_recipe
from ..job_management import JobConflict, cancel_job, retry_job
from ..models import AIJob, AIJobAttempt, AIJobStep, JobState
from ..notifications import notify_worker
from ..scheduler import claim_next, heartbeat, run_claim
from ..serializers import JobDetailSerializer
from ..usage import AttemptAccounting, RecipeService
from ..worker import Worker
from .test_admission import JobFixtures


@override_settings(GRAIDER_AI_JOBS_ENABLED=True)
class ExecutionTests(JobFixtures, TransactionTestCase):
    def setUp(self):
        super().setUp()
        LLMQuotaLock.objects.get_or_create(pk=1)
        self.context.parent_key = "shared"
        self.context.save()
        self.calls, self.callback = [], None
        self.provider_client = self.provider

    def provider(self, request):
        self.assertFalse(connection.in_atomic_block)
        self.calls.append(request)
        if self.callback:
            failure = self.callback(request)
            if isinstance(failure, ProviderResult):
                return failure
        schema = request.response_format
        if schema in (SubmissionAnswerMappingSchema, AnswerMappingV2):
            output = {
                "answers": [
                    {
                        "part_key": q.part_key,
                        "extracted_answer_text": "2+2=4",
                        "extraction_status": "readable",
                        "extraction_issue": None,
                        "mapping_issue": None,
                    }
                    for q in self.assignment.question_parts.filter(part_type="question")
                ]
            }
            if schema == SubmissionAnswerMappingSchema:
                for answer in output["answers"]:
                    answer["extraction_reason"] = answer.pop("extraction_issue")
                    answer.pop("mapping_issue")
                    answer["mapping_confidence"] = 0.9
        elif schema == GeneratedQuestionGradeSchema:
            output = {
                "criteria": [
                    {
                        "criterion_id": c.id,
                        "score": float(c.max_points) - 1,
                        "feedback": "Evidence-based deduction",
                    }
                    for c in self.question.rubric_criteria.all()
                ],
                "feedback": "Overall feedback",
                "reasoning_summary": "Used reference and rubric",
                "confidence_score": 0.8,
                "needs_review": True,
            }
        elif schema == GeneratedReferenceAnswerSchema:
            output = {"answer_text": "New model answer"}
        elif schema == GeneratedRubricSchema:
            output = {
                "criteria": [
                    {
                        "title": "New criterion",
                        "description": "Concrete assessment",
                        "max_points": 5,
                    }
                ]
            }
        elif schema == GeneratedQuestionSetSchema:
            output = getattr(
                self,
                "extraction",
                {
                    "parts": [
                        {
                            "part_type": "question",
                            "source_label": "1",
                            "text": "New question",
                            "max_marks": 5,
                        }
                    ]
                },
            )
        else:
            raise AssertionError(schema)
        return ProviderResult(
            json.dumps(output),
            usage=dict(input_tokens=100, output_tokens=30, total_tokens=130),
            request_id="private-test-request",
        )

    def run_step(self, claim=None):
        run_claim(*(claim or claim_next()), client=self.provider_client)

    def drain(self):
        for _ in range(50):
            claim = claim_next()
            if not claim:
                return
            self.run_step(claim)
        raise AssertionError("Worker failed to drain")

    def patch_preferences(self, changes, version=1):
        client = APIClient()
        client.force_authenticate(self.owner)
        response = client.patch(
            f"/api/assignments/{self.assignment.pk}",
            {"preferences_version": version, "grading_preferences": changes},
            format="json",
        )
        self.assertEqual(response.status_code, 200, response.data)

    def test_preference_change_during_scoring_blocks_publication_but_not_setup(self):
        setup = self.enqueue("reference_answers", options={"replace_existing": True})
        self.patch_preferences({"mode": "lenient"})
        self.drain()
        setup.refresh_from_db()
        self.assertEqual(setup.state, "succeeded")
        job = self.enqueue()
        self.assertEqual(job.input_snapshot["assignment"]["grading_preferences"]["mode"], "lenient")
        self.run_step()
        self.callback = lambda request: self.patch_preferences({"mode": "strict"}, 2)
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, "superseded")
        self.assertIn("lenient", self.calls[-1].shared_prefix)
        self.assertFalse(GradingResult.objects.exists())

    def test_policy_changes_warn_on_both_views_without_touching_marks(self):
        self.patch_preferences({"policies": ["require_units", "method_credit"]})
        self.enqueue()
        self.run_step()
        self.patch_preferences({"policies": ["method_credit", "require_units"]}, 2)
        self.drain()
        result = GradingResult.objects.get()
        self.assertEqual(result.score, 3)
        self.assertEqual(len(self.calls), 2)
        client = APIClient()
        client.force_authenticate(self.owner)

        def check(reasons):
            detail = client.get(f"/api/submissions/{self.submission.pk}").data
            self.assertEqual(detail["grading_results"][0]["stale_reasons"], reasons)
            roster = client.get(f"/api/assignments/{self.assignment.pk}/submissions").data
            self.assertEqual(roster[0]["stale_count"], int(bool(reasons)))

        check([])
        self.patch_preferences({"feedback_detail": "detailed"}, 2)
        check(["Grading preferences changed"])
        self.assertEqual(LLMUsage.objects.count(), 2)
        self.assertEqual(GradingResult.objects.get().updated_at, result.updated_at)
        self.patch_preferences({"feedback_detail": "concise"}, 3)
        check([])

    def test_blank_zero_ignores_policy_and_model_changes(self):
        self.submission.answer_parts.create(
            question_part=self.question, extraction_status="blank", answer_text=""
        )
        self.enqueue()
        self.patch_preferences({"grading_instructions": "Use units"})
        self.drain()
        self.assertEqual(GradingResult.objects.get().score, 0)
        self.patch_preferences({"mode": "strict"}, 2)
        client = APIClient()
        client.force_authenticate(self.owner)
        with patch.dict(os.environ, GRAIDER_AI_PROFILE="claude_primary"):
            self.assertEqual(
                client.get(f"/api/submissions/{self.submission.pk}").data["grading_results"][0][
                    "stale_reasons"
                ],
                [],
            )
            self.assertEqual(
                client.get(f"/api/assignments/{self.assignment.pk}/submissions").data[0][
                    "stale_count"
                ],
                0,
            )
        self.assertFalse(self.calls)

    def test_complete_student_uses_rubric_reference_context_and_publishes_atomically(self):
        job = self.enqueue()
        self.run_step()
        self.assertFalse(GradingResult.objects.exists())
        self.run_step()
        self.assertFalse(GradingResult.objects.exists())
        self.assertIsNone(claim_next())
        result = GradingResult.objects.get()
        self.assertEqual(result.score, 3)
        self.assertEqual(len(result.criterion_results), 2)
        prompt = self.calls[-1].user_prompt
        for text in ("reference_answer", "Method", "Answer", "Use x=2.", "2+2=4"):
            self.assertIn(text, prompt)
        self.assertIn("grading_instructions", prompt)
        self.assertEqual(json.loads(self.calls[-1].shared_prefix)["reference_answer"], "4")
        job.refresh_from_db()
        self.assertEqual(job.state, "succeeded")
        self.assertEqual(job.result_reference["submission_id"], self.submission.id)
        self.assertEqual(LLMUsage.objects.count(), 2)
        self.assertEqual(AIJobAttempt.objects.filter(state="succeeded").count(), 2)

    def test_approved_wording_and_shared_context_reach_all_later_prompts(self):
        self.question.text = "Explain the edited expression."
        self.question.uncertainty_reason = "Check the expression."
        self.question.teacher_approved = True
        self.question.save()
        self.context.text = "Edited setup: 42"
        self.context.uncertainty_reason = "Check the constant."
        self.context.teacher_approved = True
        self.context.save()
        for operation in ("reference_answers", "rubric"):
            self.enqueue(operation, options={"replace_existing": True})
            self.drain()
        self.enqueue()
        self.drain()
        self.assertEqual(len(self.calls), 4)
        for request in self.calls:
            prompt = request.user_prompt
            self.assertIn(self.context.text, prompt)
            self.assertIn(self.question.text, prompt)
            self.assertNotIn("Check the constant.", prompt)

    def test_restart_with_new_defaults_replays_saved_grade_and_retains_private_provenance(self):
        with patch.dict(
            os.environ,
            OPENAI_TIMEOUT_SECONDS="21",
            GRAIDER_AI_PROFILE="openai_mini",
            GRAIDER_AI_SUBMISSION_GRADING_OUTPUT_TOKENS="1700",
        ):
            job = self.enqueue()
        frozen = job.input_snapshot["configuration"]
        with (
            patch.dict(os.environ, OPENAI_TIMEOUT_SECONDS="4", GRAIDER_AI_PROFILE="openai_primary"),
            override_settings(GRAIDER_MAX_OUTPUT_TOKENS=300),
        ):
            self.run_step()
            step_id, token = claim_next()
            step = AIJobStep.objects.select_related("job").get(pk=step_id)
            with patch("ai.providers.build_adapter", return_value=self.provider_client) as build:
                execute_recipe(step, RecipeService(step, token))
                self.assertEqual(build.call_args.args[0].timeout_seconds, 21)
            self.assertEqual(self.calls[-1].config.model, "gpt-5.4-mini")
            self.assertEqual(self.calls[-1].config.max_output_tokens, 1700)
            AIJobStep.objects.filter(pk=step_id).update(
                lease_expires_at=timezone.now() - timedelta(seconds=1)
            )
            with patch.dict(os.environ, OPENAI_API_KEY=""):
                self.drain()
        self.assert_content_cleared(job)
        self.assertEqual(job.state, "succeeded")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(LLMUsage.objects.count(), 2)
        result = GradingResult.objects.get()
        self.assertEqual(result.ai_provenance, frozen)
        client = APIClient()
        client.force_authenticate(self.owner)
        detail = client.get(f"/api/submissions/{self.submission.pk}").data
        self.assertEqual(detail["grading_results"][0]["stale_reasons"], ["Grading model changed"])
        self.assertNotIn("gpt-5.4-mini", str(detail))
        self.assertNotIn("gpt-5.4-mini", str(JobDetailSerializer(job).data))
        roster = client.get(f"/api/assignments/{self.assignment.pk}/submissions").data
        self.assertEqual(roster[0]["stale_count"], 1)

    def test_legacy_v1_replays_original_model_without_deployment_configuration(self):
        job = self.enqueue()
        snapshot = job.input_snapshot
        snapshot.update(
            snapshot_version=1,
            output_schema_version=4,
            prompt_version=3,
            configuration={
                "answer_mapping": {"model": "gpt-5.4-mini", "reasoning_effort": "low"},
                "submission_grading": {"model": "gpt-5.4-mini", "reasoning_effort": "medium"},
            },
        )
        AIJob.objects.filter(pk=job.id).update(
            version=1, input_snapshot=snapshot, input_fingerprint=fingerprint(snapshot)
        )
        with patch.dict(os.environ, GRAIDER_AI_PROFILE="unknown", OPENAI_TIMEOUT_SECONDS="bad"):
            self.drain()
        self.assert_content_cleared(job)
        self.assertEqual(job.state, "succeeded")
        self.assertEqual([c.config.model for c in self.calls], ["gpt-5.4-mini"] * 2)
        provenance = GradingResult.objects.get().ai_provenance["submission_grading"]
        self.assertEqual(provenance["prompt_version"], 3)
        self.assertEqual(provenance["model"], "gpt-5.4-mini")

    def test_pre_upgrade_saved_unreadable_regrade_uses_locked_original_status(self):
        self.submission.answer_parts.create(
            question_part=self.question,
            answer_text="",
            extraction_status="unreadable",
            extraction_issue="Page two is blurred",
        )
        job = self.enqueue()
        snapshot = job.input_snapshot
        snapshot["output_schema_version"] = 4
        saved = snapshot["submission"]["saved_answers"]
        key = str(self.question.pk)
        saved[key] = {field: saved[key][field] for field in ("text", "updated_at")}
        AIJob.objects.filter(pk=job.pk).update(
            input_snapshot=snapshot, input_fingerprint=fingerprint(snapshot)
        )
        self.drain()
        self.assertEqual(self.calls, [])
        self.assertIn("No readable work", GradingResult.objects.get().feedback)

    def test_malformed_saved_status_is_rejected_before_dispatch(self):
        from rest_framework.exceptions import ValidationError

        self.submission.answer_parts.create(
            question_part=self.question, answer_text="x", extraction_status="blank"
        )
        with self.assertRaises(ValidationError):
            self.enqueue()
        self.assertFalse(self.calls)

    def test_mapping_checkpoint_rejects_replaced_keys_before_grading(self):
        job = self.enqueue()
        self.run_step()
        step = job.steps.get(key="map")
        self.assertEqual(job.input_snapshot["output_schema_version"], 5)
        self.assertEqual(
            job.input_snapshot["configuration"]["answer_mapping"]["response_schema"], "mapping.v2"
        )
        self.assertNotIn("mapping_confidence", step.checkpoint["answers"][0])
        step.checkpoint["answers"][0]["part_key"] = "Q404"
        step.save(update_fields=["checkpoint"])
        self.drain()
        self.assertEqual(len(self.calls), 1)
        self.assertFalse(GradingResult.objects.exists())

    def test_zero_for_saved_blank_needs_no_provider_settings(self):
        self.submission.answer_parts.create(
            question_part=self.question, extraction_status="blank", answer_text=""
        )
        with patch.dict(os.environ, OPENAI_API_KEY="", OPENAI_GRADING_REASONING_EFFORT="invalid"):
            job = self.enqueue()
            self.assertEqual(job.input_snapshot["configuration"], {})
            self.drain()
        self.assertEqual(self.calls, [])
        grade = GradingResult.objects.get()
        self.assertEqual(grade.score, 0)
        self.assertEqual(grade.ai_provenance, {})

    def test_saved_model_and_reasoning_survive_env_changes(self):
        with patch.dict(
            os.environ,
            {"OPENAI_GRADING_MODEL": "gpt-5.4-mini", "OPENAI_GRADING_REASONING_EFFORT": "low"},
        ):
            self.enqueue()
        with patch.dict(
            os.environ,
            {"OPENAI_GRADING_MODEL": "gpt-6-luna", "OPENAI_GRADING_REASONING_EFFORT": "high"},
        ):
            self.drain()
        self.assertEqual(self.calls[-1].config.model, "gpt-5.4-mini")
        self.assertEqual(self.calls[-1].config.reasoning_effort, "low")

    def assert_content_cleared(self, job):
        job.refresh_from_db()
        self.assertEqual(set(job.input_snapshot), {"options"})
        self.assertFalse(job.steps.exclude(checkpoint={}).exists())
        self.assertFalse(AIJobAttempt.objects.filter(step__job=job).exclude(output={}).exists())

    def test_generation_publishes_all_three_artifact_types(self):
        for operation in ("reference_answers", "rubric"):
            job = self.enqueue(operation, options={"replace_existing": True})
            self.drain()
            job.refresh_from_db()
            self.assertEqual(job.state, "succeeded")
            self.assert_content_cleared(job)
        self.question.refresh_from_db()
        self.assertEqual(self.question.reference_answer.answer_text, "New model answer")
        self.assertEqual(self.question.rubric_criteria.get().title, "New criterion")
        job = self.enqueue("questions")
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, "succeeded")
        self.assert_content_cleared(job)
        self.assertEqual(self.assignment.question_parts.get().text, "New question")

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE)
    def test_pdf_extraction_sends_original_privately_and_replays_saved_response(self):
        # An image-only assignment contains no searchable text.
        pages = [Image.new("RGB", (480, 240), "white") for _ in range(2)]
        ImageDraw.Draw(pages[0]).text(
            (20, 30), "Given\n42\n1. Calculate x. [5 marks]", fill="black"
        )
        ImageDraw.Draw(pages[1]).text((20, 30), "2. Explain your work.", fill="black")
        buffer = BytesIO()
        pages[0].save(buffer, format="PDF", save_all=True, append_images=pages[1:])
        content = buffer.getvalue()
        self.extraction = {
            "parts": [
                {
                    "part_type": "context",
                    "text": "Given\n42",
                    "parent_key": "group",
                    "uncertainty_reason": "Confirm 42.",
                },
                {
                    "source_label": "1",
                    "text": "Calculate x.",
                    "parent_key": "group",
                    "max_marks": 5,
                },
                {
                    "source_label": "2",
                    "text": "Explain your work.",
                    "parent_key": "group",
                    "max_marks": None,
                },
            ]
        }
        self.assignment.raw_assignment_text = ""
        self.assignment.source_file.save("private-student.pdf", ContentFile(content))
        job = self.enqueue("questions", options={"replace_existing": True, "use_pdf": True})
        key = self.assignment.source_file.name
        self.assertEqual(job.input_snapshot["pdf_key"], key)
        receipt = str(JobDetailSerializer(job).data)
        self.assertNotIn(key, receipt)
        self.assertNotIn("private-student.pdf", receipt)
        encoded = base64.b64encode(content).decode()
        self.assertNotIn(encoded, str(job.input_snapshot))
        self.assertNotIn(encoded, receipt)

        step_id, token = claim_next()
        step = AIJobStep.objects.select_related("job").get(pk=step_id)
        with patch("apps.ai_jobs.usage.reserve_usage", wraps=reserve_usage) as reserve:
            execute_recipe(step, RecipeService(step, token, client=self.provider_client))
        self.assertGreater(reserve.call_args.kwargs["estimated_tokens"], 8192 + 2 * 4096)
        self.assertEqual(self.calls[0].pdf, encoded)
        self.assertNotIn(key, str(self.calls))
        self.assertNotIn(Path(key).name, str(self.calls))
        AIJobStep.objects.filter(pk=step_id).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, JobState.SUCCEEDED)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(LLMUsage.objects.count(), 1)
        setup, first, second = self.assignment.question_parts.all()
        self.assertEqual(setup.text, "Given\n42")
        self.assertTrue(setup.approval_pending)
        self.assertEqual(first.source_label, "1")
        self.assertEqual(first.max_marks, 5)
        self.assertEqual(second.source_label, "2")
        self.assertEqual(second.parent_key, setup.parent_key)
        self.assertIsNone(second.max_marks)
        self.assertTrue(second.approval_pending)

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE, GRAIDER_SUBMISSION_PDF_ENABLED=True)
    def test_two_page_scan_maps_once_and_a_correction_regrades_one_question(self):
        other = self.make_question("Q2")
        pages = [Image.new("RGB", (520, 320), "white") for _ in range(2)]
        ImageDraw.Draw(pages[0]).text((20, 40), "1. 2+2 = ", fill="black")
        ImageDraw.Draw(pages[1]).text((20, 40), "5\n2. 4", fill="black")
        file = BytesIO()
        pages[0].save(file, "PDF", save_all=True, append_images=pages[1:])
        self.submission.raw_response_text = ""
        self.submission.response_file.save("scan.pdf", ContentFile(file.getvalue()))

        def provider(request):
            if request.response_format == GeneratedQuestionGradeSchema:
                self.question = other if "Answer for two" in request.user_prompt else first
            result = self.provider(request)
            if request.response_format == AnswerMappingV2:
                parsed = request.response_format.model_validate_json(result.text)
                for item in parsed.answers:
                    item.extracted_answer_text = (
                        "2+2=\n5" if item.part_key == "Q1" else "Answer for two"
                    )
                return replace(result, text=parsed.model_dump_json())
            return result

        first = self.question
        self.provider_client = provider
        job = self.enqueue()
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, "succeeded", job.error_message)
        self.assert_content_cleared(job)
        self.assertEqual(len(self.calls), 3)
        self.assertIn(r"2+2=\n5", self.calls[1].user_prompt)
        self.assertFalse(job.steps.exclude(checkpoint={}).exists())
        self.assertFalse(
            AIJobAttempt.objects.filter(step__job=job, step__key="map").exclude(output={}).exists()
        )
        self.assertEqual(self.submission.response_file.read(), file.getvalue())
        untouched = self.submission.grading_results.get(question_part=other)
        before = untouched.updated_at
        answer = self.submission.answer_parts.get(question_part=first)
        answer.answer_text = "Corrected line\n42"
        answer.save()
        self.enqueue(
            options={
                "regrade": True,
                "question_part_id": first.pk,
                "answer_updated_at": answer.updated_at.isoformat(),
            }
        )
        self.drain()
        self.assertEqual(len(self.calls), 4)
        self.assertIn(r"Corrected line\n42", self.calls[-1].user_prompt)
        self.assertNotIn(r"2+2=\n5", self.calls[-1].user_prompt)
        untouched.refresh_from_db()
        self.assertEqual(before, untouched.updated_at)
        full = self.enqueue(options={"regrade": True})
        self.assertNotIn("pdf_key", full.input_snapshot)
        self.assertNotIn("map", full.steps.values_list("key", flat=True))
        self.drain()
        full.refresh_from_db()
        self.assert_content_cleared(full)
        self.assertEqual(full.state, "succeeded", full.error_message)
        self.assertEqual(len(self.calls), 6)
        self.assertIn(r"Corrected line\n42", self.calls[-2].user_prompt)
        self.assertTrue(all(call.pdf is None for call in self.calls[1:]))

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE, GRAIDER_SUBMISSION_PDF_ENABLED=True)
    def test_submission_pdf_only_goes_to_mapping_and_replacement_blocks_publication(self):
        content = pdf_with_pages(1)
        self.submission.raw_response_text = ""
        self.submission.response_file.save("work.pdf", ContentFile(content))
        job = self.enqueue()
        self.run_step()
        file = self.calls[0].pdf
        self.assertEqual(base64.b64decode(file), content)
        self.callback = lambda _: self.submission.response_file.save(
            "work.pdf", ContentFile(pdf_with_pages(2))
        )
        self.drain()
        self.assertIsNone(self.calls[1].pdf)
        job.refresh_from_db()
        self.assertEqual(job.state, JobState.SUPERSEDED)
        self.assertFalse(GradingResult.objects.exists())

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE)
    def test_inaccessible_pdf_fails_before_reservation_and_keeps_credentials_private(self):
        self.assignment.raw_assignment_text = ""
        self.assignment.source_file.save("work.pdf", ContentFile(pdf_with_pages(1)))
        job = self.enqueue("questions", options={"replace_existing": True, "use_pdf": True})
        with patch.object(default_storage, "open", side_effect=OSError("secret-signed-url")):
            self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, JobState.FAILED)
        self.assertIn("Upload a valid", job.error_message)
        self.assertNotIn("secret-signed-url", str(JobDetailSerializer(job).data))
        self.assertFalse(self.calls)
        self.assertFalse(LLMUsage.objects.exists())

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE)
    def test_pdf_removed_during_request_preserves_existing_questions(self):
        self.assignment.raw_assignment_text = ""
        self.assignment.source_file.save("work.pdf", ContentFile(pdf_with_pages(1)))
        job = self.enqueue("questions", options={"replace_existing": True, "use_pdf": True})
        self.callback = lambda _: default_storage.delete(job.input_snapshot["pdf_key"])
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, JobState.FAILED)
        self.assertTrue(self.assignment.question_parts.filter(pk=self.question.pk).exists())

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE)
    def test_corrupt_saved_pdf_does_not_reach_provider_or_usage(self):
        self.assignment.raw_assignment_text = ""
        self.assignment.source_file.save("corrupt.pdf", ContentFile(b"invalid"))
        job = self.enqueue("questions", options={"replace_existing": True, "use_pdf": True})
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, JobState.FAILED)
        self.assertIn("Upload a valid", job.error_message)
        self.assertFalse(self.calls)
        self.assertFalse(LLMUsage.objects.exists())

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE)
    def test_provider_error_cannot_echo_pdf_in_logs_or_job_detail(self):
        content = pdf_with_pages(1)
        self.assignment.raw_assignment_text = ""
        self.assignment.source_file.save("work.pdf", ContentFile(content))
        job = self.enqueue("questions", options={"replace_existing": True, "use_pdf": True})
        encoded = base64.b64encode(content).decode()

        def reject(request):
            raise RuntimeError(request.pdf + "secret-signed-url")

        self.callback = reject
        with self.assertLogs("ai.providers", "WARNING") as logs:
            self.drain()
        job.refresh_from_db()
        public_output = str(logs.output) + str(JobDetailSerializer(job).data)
        self.assertNotIn(encoded, public_output)
        self.assertNotIn(job.input_snapshot["pdf_key"], public_output)
        self.assertNotIn("secret-signed-url", public_output)
        self.assertEqual(len(self.calls), 1)

    def test_saved_response_replays_after_death_before_checkpoint(self):
        job = self.enqueue("reference_answers", options={"replace_existing": True})
        step_id, token = claim_next()
        step = AIJobStep.objects.select_related("job").get(pk=step_id)
        execute_recipe(step, RecipeService(step, token, client=self.provider_client))
        AIJobStep.objects.filter(pk=step_id).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.drain()
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(LLMUsage.objects.count(), 1)
        job.refresh_from_db()
        self.assertEqual(job.state, "succeeded")

    def test_interrupted_response_cannot_replace_a_later_teacher_edit(self):
        job = self.enqueue("reference_answers", options={"replace_existing": True})
        step_id, token = claim_next()
        step = AIJobStep.objects.select_related("job").get(pk=step_id)
        execute_recipe(step, RecipeService(step, token, client=self.provider_client))
        self.assertTrue(step.attempts.exclude(output={}).exists())
        reference = self.question.reference_answer
        reference.answer_text = "Teacher correction after interruption"
        reference.save()
        AIJobStep.objects.filter(pk=step_id).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.drain()
        self.assert_content_cleared(job)
        self.assertEqual(job.state, "superseded")
        reference.refresh_from_db()
        self.assertEqual(reference.answer_text, "Teacher correction after interruption")
        self.assertEqual(len(self.calls), 1)

    def test_stale_owner_cannot_checkpoint_or_extend_expired_lease(self):
        self.enqueue()
        old = claim_next()
        AIJobStep.objects.filter(pk=old[0]).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        heartbeat([old])
        replacement = claim_next()
        self.assertNotEqual(old[1], replacement[1])
        self.run_step(old)
        self.assertFalse(self.calls)
        self.run_step(replacement)
        self.drain()
        self.assertEqual(len(self.calls), 2)

    def test_unknown_charge_requires_explicit_retry_and_retains_reservation(self):
        job = self.enqueue()

        def disconnect(kwargs):
            return ProviderResult(outcome="uncertain")

        self.callback = disconnect
        self.run_step()
        job.refresh_from_db()
        usage = LLMUsage.objects.get()
        self.assertEqual(job.state, "needs_attention")
        self.assertEqual(usage.status, "uncertain")
        self.assertGreater(usage.reserved_tokens, 0)
        self.assertIsNone(claim_next())
        with self.assertRaises(JobConflict):
            retry_job(owner=self.owner, job_id=job.id)
        self.callback = None
        retry_job(owner=self.owner, job_id=job.id, confirm_possible_charge=True)
        self.drain()
        self.assertEqual(LLMUsage.objects.count(), 3)
        usage.refresh_from_db()
        self.assertEqual(usage.status, "uncertain")

    def test_restart_after_dispatch_marks_charge_unknown_without_repeating(self):
        job = self.enqueue()
        claim = claim_next()
        AttemptAccounting(job.steps.get(key="map"), claim[1]).reserve(
            user=self.owner, operation="answer_mapping", model="test-model", estimated_tokens=1000
        )
        AIJobStep.objects.filter(pk=claim[0]).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertIsNone(claim_next())
        job.refresh_from_db()
        self.assertEqual(job.state, "needs_attention")
        self.assertEqual(LLMUsage.objects.get().status, "uncertain")
        self.assertEqual(LLMUsage.objects.get().reserved_tokens, 1000)
        self.assertFalse(self.calls)

    @override_settings(GRAIDER_USER_DAILY_TOKENS=1)
    def test_quota_pause_neither_dispatches_nor_consumes_usage(self):
        job = self.enqueue()
        self.run_step()
        job.refresh_from_db()
        self.assertEqual(job.state, "paused_quota")
        self.assertFalse(self.calls)
        self.assertFalse(LLMUsage.objects.exists())

    @override_settings(GRAIDER_AI_SAFE_RETRIES=1)
    def test_safe_rate_limit_retry_is_bounded(self):
        job = self.enqueue()

        def rate_limit(kwargs):
            return ProviderResult(outcome="busy")

        self.callback = rate_limit
        self.run_step()
        job.refresh_from_db()
        self.assertEqual(job.state, "retry_wait")
        self.assertIsNone(claim_next())
        AIJob.objects.filter(pk=job.id).update(retry_after=timezone.now() - timedelta(seconds=1))
        self.run_step()
        job.refresh_from_db()
        self.assertEqual(job.state, "failed")
        self.assertEqual(LLMUsage.objects.count(), 2)
        self.assertFalse(LLMUsage.objects.exclude(reserved_tokens=0).exists())

    def test_edits_before_claim_block_calls_and_edits_during_calls_block_publication(self):
        job = self.enqueue()
        self.question.text = "Changed"
        self.question.save()
        self.assertIsNone(claim_next())
        job.refresh_from_db()
        self.assertEqual(job.state, "superseded")
        self.assertFalse(self.calls)
        job = self.enqueue()

        def edit(kwargs):
            self.submission.raw_response_text = "Teacher changed submission"
            self.submission.save()

        self.callback = edit
        self.run_step()
        self.assertIsNone(claim_next())
        job.refresh_from_db()
        self.assertEqual(job.state, "superseded")
        self.assertFalse(GradingResult.objects.exists())

    def test_cancellation_during_request_keeps_charge_but_blocks_publication(self):
        job = self.enqueue()
        self.callback = lambda kwargs: cancel_job(owner=self.owner, job_id=job.id)
        self.run_step()
        job.refresh_from_db()
        self.assertEqual(job.state, "cancelled")
        self.assertEqual(LLMUsage.objects.get().total_tokens, 130)
        self.assertFalse(GradingResult.objects.exists())
        self.assertFalse(job.targets.filter(active=True).exists())

    def test_newer_edit_in_one_batch_child_does_not_block_another_student(self):
        other = self.make_submission("Other student")
        self.enqueue("grade_batch")
        self.drain()
        result = GradingResult.objects.get(submission=self.submission)
        parent = self.enqueue("grade_batch", options={"regrade": True})
        result.feedback = "Updated by teacher"
        result.save()
        self.drain()
        children = dict(parent.children.values_list("submission_id", "state"))
        self.assertEqual(children[self.submission.pk], "superseded")
        self.assertEqual(children[other.pk], "succeeded")
        self.assert_content_cleared(parent)
        for child in parent.children.all():
            self.assert_content_cleared(child)
        result.refresh_from_db()
        self.assertEqual(result.feedback, "Updated by teacher")

    def test_teacher_edit_during_regrade_blocks_publication(self):
        self.enqueue()
        self.drain()
        result = GradingResult.objects.get()
        job = self.enqueue(options={"regrade": True})

        def teacher_save(_):
            result.feedback = "Saved during grading"
            result.teacher_edited = True
            result.save()

        self.callback = teacher_save
        self.drain()
        job.refresh_from_db()
        result.refresh_from_db()
        self.assertEqual(job.state, "superseded")
        self.assertIn("Review", job.error_message)
        self.assertEqual(result.feedback, "Saved during grading")
        self.assertTrue(result.teacher_edited)

    def test_regrading_replaces_teacher_marks_and_feedback(self):
        self.enqueue()
        self.drain()
        result = GradingResult.objects.get()
        rows = result.criterion_results
        rows[0]["score"], rows[0]["feedback"] = "3", "Teacher explanation"
        result.score, result.feedback, result.criterion_results = (
            4,
            "Teacher overall",
            rows,
        )
        # Older published results may still contain an outdated denominator.
        result.teacher_edited = True
        result.max_score = 0
        result.save()
        self.enqueue(options={"regrade": True})
        self.drain()
        result.refresh_from_db()
        self.assertEqual(result.score, 3)
        self.assertEqual(result.max_score, self.question.max_marks)
        self.assertEqual(result.feedback, "Overall feedback")
        self.assertEqual(result.criterion_results[0]["feedback"], "Evidence-based deduction")
        self.assertFalse(result.teacher_edited)

    @override_settings(GRAIDER_AI_STUDENT_CONCURRENCY=1)
    def test_student_result_publishes_while_next_student_is_unfinished(self):
        second = self.make_submission("Student Two")
        parent = self.enqueue("grade_batch")
        first = claim_next()
        self.assertIsNone(claim_next())
        self.run_step(first)
        self.run_step()
        next_student = claim_next()
        self.submission.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(self.submission.grading_status, "graded")
        self.assertEqual(second.grading_status, "pending")
        self.assertFalse(second.grading_results.exists())
        parent.refresh_from_db()
        self.assertEqual(parent.completed_steps, 2)
        self.run_step(next_student)
        self.drain()
        parent.refresh_from_db()
        self.assertEqual(parent.state, "succeeded")
        self.assertEqual(parent.completed_steps, 4)

    def test_failed_student_does_not_block_others(self):
        self.make_submission("Student Two")
        parent = self.enqueue("grade_batch")

        def disconnect(kwargs):
            return ProviderResult(outcome="uncertain")

        self.callback = disconnect
        self.run_step()
        self.callback = None
        self.drain()
        self.assertEqual(parent.children.filter(state="succeeded").count(), 1)
        self.assertEqual(parent.children.filter(state="needs_attention").count(), 1)

    def test_interactive_priority_and_aging(self):
        grade = self.enqueue()
        interactive = self.enqueue("reference_answers", options={"replace_existing": True})
        claim = claim_next()
        self.assertEqual(AIJobStep.objects.get(pk=claim[0]).job_id, interactive.id)
        AIJob.objects.filter(pk=grade.id).update(updated_at=timezone.now() - timedelta(seconds=100))
        claim = claim_next()
        self.assertEqual(AIJobStep.objects.get(pk=claim[0]).job_id, grade.id)

    @override_settings(GRAIDER_AI_CONCURRENCY=1)
    def test_concurrent_schedulers_share_global_capacity(self):
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL row locking required")
        self.enqueue()
        self.enqueue("reference_answers", options={"replace_existing": True})
        barrier = threading.Barrier(2)

        def claim():
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return claim_next()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim(), range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_unsupported_version_and_disabled_mode_do_not_call_provider(self):
        job = self.enqueue()
        with override_settings(GRAIDER_AI_JOBS_ENABLED=False):
            self.assertIsNone(claim_next())
            self.assertFalse(notify_worker())
        AIJob.objects.filter(pk=job.id).update(version=999)
        self.assertIsNone(claim_next())
        job.refresh_from_db()
        self.assertEqual(job.error_code, "unsupported_version")
        self.assertFalse(self.calls)

    def test_retry_api_requires_ready_worker_and_csrf(self):
        job = self.enqueue()
        job.state = JobState.PAUSED_QUOTA
        job.save()
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.owner)
        client.get("/api/docs/")
        token = client.cookies["csrftoken"].value
        with patch("apps.ai_jobs.views.notify_worker", return_value=True):
            response = client.post(
                f"/api/ai/jobs/{job.id}/retry", {}, format="json", HTTP_X_CSRFTOKEN=token
            )
        self.assertEqual(response.status_code, 202)

    def test_idle_worker_waits_without_db_scans_and_socket_wakes_it(self):
        if connection.vendor != "postgresql":
            self.skipTest("Cross-thread database test uses PostgreSQL")
        with (
            tempfile.TemporaryDirectory() as directory,
            override_settings(
                GRAIDER_AI_WAKE_SOCKET=f"{directory}/wake.sock", GRAIDER_AI_SCAN_SECONDS=0.05
            ),
        ):
            worker, errors = Worker(), []

            def run():
                try:
                    worker.run()
                except Exception as exc:
                    errors.append(exc)

            with patch("apps.ai_jobs.worker.claim_next", wraps=claim_next) as scan:
                thread = threading.Thread(target=run)
                thread.start()
                try:
                    deadline = time.monotonic() + 5
                    while not worker.ready and time.monotonic() < deadline:
                        time.sleep(0.01)
                    before = scan.call_count
                    time.sleep(0.15)
                    self.assertEqual(scan.call_count, before)
                    self.assertEqual(
                        os.stat(settings.GRAIDER_AI_WAKE_SOCKET).st_mode & 0o777, 0o600
                    )
                    self.assertTrue(notify_worker())
                    deadline = time.monotonic() + 5
                    while scan.call_count == before and time.monotonic() < deadline:
                        time.sleep(0.01)
                    self.assertGreater(scan.call_count, before)
                finally:
                    worker.stop()
                    thread.join(timeout=5)
                self.assertFalse(thread.is_alive())
                self.assertFalse(errors)

    def test_stale_socket_replaced_but_live_socket_preserved(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            override_settings(GRAIDER_AI_WAKE_SOCKET=f"{directory}/wake.sock"),
        ):
            old = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            old.bind(settings.GRAIDER_AI_WAKE_SOCKET)
            old.close()
            worker = Worker()
            try:
                worker.listen()
                with self.assertRaises(RuntimeError):
                    Worker().listen()
                self.assertTrue(Path(settings.GRAIDER_AI_WAKE_SOCKET).exists())
            finally:
                worker.stop()
                worker.listener.close()

    def test_supervisor_stops_survivor_when_sibling_exits(self):
        import supervisor

        commands = [
            [sys.executable, "-c", "import time;time.sleep(0.2);raise SystemExit(2)"],
            [sys.executable, "-c", "import time;time.sleep(60)"],
        ]
        started = time.monotonic()
        self.assertEqual(supervisor.supervise(commands, 1), 2)
        self.assertLess(time.monotonic() - started, 3)

    def test_worker_runs_rolling_concurrent_students_and_publishes_before_slowest_finishes(self):
        if connection.vendor != "postgresql":
            self.skipTest("Cross-thread execution uses PostgreSQL")
        self.submission.raw_response_text = "slowly solving 2+2=4"
        self.submission.save()
        for index in range(3):
            self.make_submission(f"Quick student {index}")
        parent = self.enqueue("grade_batch")
        mutex = threading.Lock()
        inflight, peak, observed_early = 0, 0, []
        first_three = threading.Barrier(3)
        faster_published = threading.Event()
        observing = threading.Event()
        observing.set()
        entered = 0

        def observe():
            close_old_connections()
            try:
                while observing.is_set():
                    if self.assignment.submissions.filter(grading_status="graded").exists():
                        faster_published.set()
                        return
                    time.sleep(0.01)
            finally:
                connections.close_all()

        def delayed(kwargs):
            nonlocal inflight, peak, entered
            slow = "slowly" in kwargs.user_prompt
            with mutex:
                inflight += 1
                peak = max(peak, inflight)
                entered += 1
                position = entered
            if position <= 3:
                first_three.wait(timeout=10)
            if slow:
                observed_early.append(faster_published.wait(timeout=10))
            else:
                time.sleep(0.01)
            with mutex:
                inflight -= 1

        self.callback = delayed
        worker = Worker(runner=lambda *claim: run_claim(*claim, client=self.provider_client))
        observer = threading.Thread(target=observe)
        observer.start()
        try:
            with override_settings(GRAIDER_AI_SCAN_SECONDS=0.01):
                worker.run(once=True)
        finally:
            observing.clear()
            observer.join(timeout=5)
        parent.refresh_from_db()
        self.assertEqual(parent.state, "succeeded")
        self.assertEqual(peak, 3)
        self.assertEqual(observed_early, [True])
        self.assertEqual(len(self.calls), 8)

    def test_bulk_reference_outputs_remain_private_until_all_steps_succeed(self):
        self.make_question("Q2")
        job = self.enqueue("reference_answers", options={"replace_existing": True})
        self.run_step()
        self.question.refresh_from_db()
        self.assertEqual(self.question.reference_answer.answer_text, "4")
        self.run_step()
        self.question.refresh_from_db()
        self.assertEqual(self.question.reference_answer.answer_text, "4")
        self.assertIsNone(claim_next())
        self.question.refresh_from_db()
        self.assertEqual(self.question.reference_answer.answer_text, "New model answer")
        job.refresh_from_db()
        self.assertEqual(job.state, "succeeded")

    def test_database_failure_after_provider_response_requires_billing_acknowledgement(self):
        from django.db import DatabaseError

        job = self.enqueue()
        claim = claim_next()
        with (
            patch(
                "apps.ai_jobs.usage.AttemptAccounting.finish",
                side_effect=DatabaseError("simulated outage"),
            ),
            self.assertRaises(DatabaseError),
        ):
            self.run_step(claim)
        AIJobStep.objects.filter(pk=claim[0]).update(
            lease_expires_at=timezone.now() - timedelta(seconds=1)
        )
        self.assertIsNone(claim_next())
        job.refresh_from_db()
        self.assertEqual(job.state, "needs_attention")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(LLMUsage.objects.get().status, "uncertain")

    def test_cancelling_batch_children_does_not_leave_parent_queued_forever(self):
        parent = self.enqueue("grade_batch")
        cancel_job(owner=self.owner, job_id=parent.children.get().id)
        self.assertIsNone(claim_next())
        parent.refresh_from_db()
        self.assertNotIn(parent.state, ("queued", "running", "retry_wait"))

    def test_explicit_regrade_replaces_legacy_teacher_total(self):
        GradingResult.objects.create(
            submission=self.submission,
            question_part=self.question,
            max_score=5,
            score=4,
            feedback="Teacher total",
        )
        SubmissionAnswerPart.objects.create(
            submission=self.submission, question_part=self.question, answer_text="4"
        )
        job = self.enqueue(options={"regrade": True})
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, "succeeded")
        self.assertEqual(GradingResult.objects.get().score, 3)
        self.assertEqual(job.completed_steps, 1)

    def test_deleted_assignment_rejects_late_response_and_keeps_usage(self):
        job = self.enqueue("reference_answers", options={"replace_existing": True})
        self.callback = lambda kwargs: self.assignment.delete()
        self.run_step()
        self.assertIsNone(claim_next())
        self.assertFalse(AIJob.objects.filter(pk=job.pk).exists())
        self.assertFalse(AIJobAttempt.objects.exists())
        self.assertEqual(LLMUsage.objects.get().total_tokens, 130)

    def test_deleted_job_does_not_crash_worker_or_erase_existing_usage(self):
        job = self.enqueue("reference_answers", options={"replace_existing": True})
        self.callback = lambda kwargs: AIJob.objects.filter(pk=job.id).delete()
        self.run_step()
        self.assertFalse(AIJob.objects.filter(pk=job.id).exists())
        self.assertEqual(LLMUsage.objects.get().total_tokens, 130)
        self.assertEqual(LLMUsage.objects.get().status, "succeeded")

    def test_independent_reference_jobs_both_publish(self):
        second = self.make_question("Q2")
        jobs = [
            self.enqueue(
                "reference_answers",
                options={"question_part_id": question.id, "replace_existing": True},
            )
            for question in (self.question, second)
        ]
        self.drain()
        for job in jobs:
            job.refresh_from_db()
            self.assertEqual(job.state, "succeeded")
        self.assertEqual(len(self.calls), 2)
        second.refresh_from_db()
        self.assertEqual(second.reference_answer.answer_text, "New model answer")

    def test_independent_rubric_jobs_both_publish(self):
        second = self.make_question("Q2")
        jobs = [
            self.enqueue(
                "rubric", options={"question_part_id": question.id, "replace_existing": True}
            )
            for question in (self.question, second)
        ]
        self.drain()
        for job in jobs:
            job.refresh_from_db()
            self.assertEqual(job.state, "succeeded")
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(second.rubric_criteria.get().title, "New criterion")

    def test_target_reference_edit_still_supersedes_generation(self):
        job = self.enqueue(
            "reference_answers",
            options={"question_part_id": self.question.id, "replace_existing": True},
        )

        def edit_target(kwargs):
            answer = self.question.reference_answer
            answer.answer_text = "Teacher changed this while AI ran"
            answer.save()

        self.callback = edit_target
        self.drain()
        job.refresh_from_db()
        self.assertEqual(job.state, "superseded")
        self.question.refresh_from_db()
        self.assertEqual(
            self.question.reference_answer.answer_text, "Teacher changed this while AI ran"
        )
