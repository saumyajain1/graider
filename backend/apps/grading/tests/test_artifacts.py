from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

from ai.operations import generate_question_parts
from ai.output_schemas import GeneratedQuestionSetSchema
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from reportlab.pdfgen import canvas
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.ai_jobs.models import AIJob
from apps.ai_jobs.tests.helpers import JobExecutionMixin
from apps.assignments.models import Assignment, QuestionPart
from apps.grading.services.freshness import live_parts

from ..models import (
    GradingResult,
    ReferenceAnswer,
    RubricCriterion,
    StudentSubmission,
    SubmissionAnswerPart,
)


def build_pdf(text):
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.drawString(100, 750, text)
    pdf.save()
    buffer.seek(0)
    return buffer.getvalue()


class GradingArtifactApiTests(JobExecutionMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(
            email="grader@example.com",
            full_name="Grader",
            password="StrongPass123!",
        )
        self.client.force_authenticate(self.user)
        self.assignment = Assignment.objects.create(
            teacher=self.user,
            title="Mocked Artifact Assignment",
            raw_assignment_text="1. Explain osmosis.",
        )
        self.question = QuestionPart.objects.create(
            assignment=self.assignment,
            part_key="Q1",
            text="Explain osmosis.",
            max_marks="5",
            display_order=0,
        )

    def test_generate_reference_answers_with_mocked_llm(self):
        self.ai_outputs["reference_answer"] = {"answer_text": "A strong answer defines osmosis."}
        response = self.client.post(
            reverse("reference-answer-generate", args=[self.assignment.id]), {}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.assertFalse(ReferenceAnswer.objects.exists())
        self.ai_provider.assert_not_called()
        self.drain_jobs()
        self.assertEqual(
            ReferenceAnswer.objects.get().answer_text, "A strong answer defines osmosis."
        )

    def test_other_teacher_cannot_read_or_change_grading_records(self):
        other_teacher = User.objects.create_user(
            email="private@example.com", full_name="Private", password="StrongPass123!"
        )
        other_assignment = Assignment.objects.create(
            teacher=other_teacher, title="Private Assignment", raw_assignment_text="Private"
        )
        other_question = QuestionPart.objects.create(
            assignment=other_assignment, part_key="Q1", text="Private", display_order=0
        )
        other_answer = ReferenceAnswer.objects.create(
            question_part=other_question, answer_text="Private answer"
        )
        other_submission = StudentSubmission.objects.create(
            assignment=other_assignment, student_name="Private Student", raw_response_text="Private"
        )
        other_result = GradingResult.objects.create(
            submission=other_submission, question_part=other_question, max_score="5"
        )

        for response in (
            self.client.get(reverse("reference-answer-list", args=[other_assignment.id])),
            self.client.get(reverse("submission-list", args=[other_assignment.id])),
            self.client.get(reverse("submission-detail", args=[other_submission.id])),
            self.client.put(
                reverse("reference-answer-detail", args=[other_question.id]),
                {"answer_text": "Changed"},
                format="json",
            ),
            self.client.patch(
                reverse("submission-question-grade", args=[other_submission.id, other_question.id]),
                {"score": "4"},
                format="json",
            ),
        ):
            self.assertEqual(response.status_code, 404)

        other_answer.refresh_from_db()
        other_result.refresh_from_db()
        self.assertEqual(other_answer.answer_text, "Private answer")
        self.assertIsNone(other_result.score)

    def test_reference_answer_generation_surfaces_llm_failures(self):
        from ai.exceptions import LLMGenerationError

        self.ai_outputs["reference_answer"] = LLMGenerationError("Malformed model output.")
        response = self.client.post(
            reverse("reference-answer-generate", args=[self.assignment.id]), {}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        job = AIJob.objects.get(id=response.data["id"])
        self.assertEqual(job.state, "failed")
        self.assertEqual(job.error_message, "AI request failed. Please try again.")

    def test_quota_exhaustion_pauses_accepted_job(self):
        from apps.ai_jobs.usage import LLMQuotaExceeded

        self.ai_outputs["reference_answer"] = LLMQuotaExceeded(
            "Your daily AI allowance is used up."
        )
        response = self.client.post(
            reverse("reference-answer-generate", args=[self.assignment.id]), {}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        job = AIJob.objects.get(id=response.data["id"])
        self.assertEqual(job.state, "paused_quota")
        self.assertIn("allowance", job.error_message)

    def test_provider_spend_limit_pauses_job_with_safe_message(self):
        from ai.exceptions import LLMSpendLimitError

        self.ai_outputs["reference_answer"] = LLMSpendLimitError("Sensitive provider details")
        response = self.client.post(
            reverse("reference-answer-generate", args=[self.assignment.id]), {}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        job = AIJob.objects.get(id=response.data["id"])
        self.assertEqual(job.state, "paused_quota")
        self.assertIn("spending limit", job.error_message)
        self.assertNotIn("Sensitive", job.error_message)

    def test_rubric_ai_call_does_not_hold_database_transaction(self):
        ReferenceAnswer.objects.create(question_part=self.question, answer_text="Reference")
        self.ai_outputs["rubric_generation"] = {
            "criteria": [{"title": "Accuracy", "description": "Accurate", "max_points": 5}]
        }
        response = self.client.post(
            reverse("rubric-generate", args=[self.assignment.id]), {}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.ai_provider.assert_not_called()
        self.drain_jobs()  # The test provider asserts no additional transaction is held.
        self.assertEqual(AIJob.objects.get().state, "succeeded")

    def test_manual_reference_answer_create_and_patch(self):
        create_response = self.client.put(
            reverse("reference-answer-detail", args=[self.question.id]),
            {"answer_text": "Manual answer text."},
            format="json",
        )

        self.assertEqual(create_response.status_code, 200)

        patch_response = self.client.put(
            reverse("reference-answer-detail", args=[self.question.id]),
            {"answer_text": "Edited manual answer."},
            format="json",
        )

        self.assertEqual(patch_response.status_code, 200)
        self.assertEqual(patch_response.data["answer_text"], "Edited manual answer.")

    def test_generate_rubric_with_mocked_llm(self):
        ReferenceAnswer.objects.create(question_part=self.question, answer_text="Reference answer")
        self.ai_outputs["rubric_generation"] = {
            "criteria": [
                {
                    "title": "Core concept",
                    "description": "Defines osmosis correctly.",
                    "max_points": 3,
                },
                {"title": "Example", "description": "Gives a sensible example.", "max_points": 2},
            ]
        }
        response = self.client.post(
            reverse("rubric-generate", args=[self.assignment.id]), {}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        self.assertEqual(RubricCriterion.objects.count(), 2)
        self.assertEqual(RubricCriterion.objects.first().title, "Core concept")

    def test_manual_rubric_create_patch_and_delete(self):
        create_response = self.client.post(
            reverse("rubric-criterion-create", args=[self.question.pk]),
            {
                "title": "Accuracy",
                "description": "Matches the scientific definition.",
                "max_points": "5",
            },
            format="json",
        )

        self.assertEqual(create_response.status_code, 201)
        criterion_id = create_response.data["id"]

        url = reverse("rubric-criterion-detail", args=[criterion_id])
        payload = {"description": "Matches the correct scientific definition."}
        preview = self.client.patch(url, payload, format="json")
        self.assertEqual(preview.status_code, 409)
        patch_response = self.client.patch(
            url, payload, format="json", HTTP_X_CONFIRM_IMPACT=preview.data["version"]
        )
        self.assertEqual(patch_response.status_code, 200)
        preview = self.client.delete(url)
        self.assertEqual(preview.status_code, 409)
        delete_response = self.client.delete(url, HTTP_X_CONFIRM_IMPACT=preview.data["version"])
        self.assertEqual(delete_response.status_code, 204)
        self.assertEqual(RubricCriterion.objects.count(), 0)

    def test_csv_import_creates_submissions(self):
        csv_bytes = (
            "student_name,student_id,response_text\nAlice,1001,Answer one\nBob,1002,Answer two\n"
        ).encode("utf-8")
        upload = SimpleUploadedFile("submissions.csv", csv_bytes, content_type="text/csv")

        response = self.client.post(
            reverse("submission-import-list", args=[self.assignment.id]),
            {"file": upload},
            format="multipart",
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(StudentSubmission.objects.count(), 2)

    def test_pdf_upload_preserves_original_for_mapping(self):
        upload = SimpleUploadedFile(
            "submission.pdf",
            build_pdf("Student answer: gradient descent converges."),
            content_type="application/pdf",
        )

        response = self.client.post(
            reverse("submission-list", args=[self.assignment.id]),
            {
                "student_name": "Taylor",
                "student_identifier": "2001",
                "response_file": upload,
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 201)
        submission = StudentSubmission.objects.get(student_name="Taylor")
        self.assertEqual(submission.upload_source, StudentSubmission.UploadSource.FILE)
        self.assertEqual(submission.raw_response_text, "")
        self.assertTrue(submission.response_file)
        self.assertIn("submission", submission.response_file.name)
        self.assertTrue(submission.response_file.name.endswith(".pdf"))

    def prepare_grading(self, score=4):
        ReferenceAnswer.objects.get_or_create(
            question_part=self.question, defaults={"answer_text": "Reference answer"}
        )
        criterion, _ = RubricCriterion.objects.get_or_create(
            question_part=self.question,
            defaults={"title": "Accuracy", "description": "Accurate", "max_points": 5},
        )
        self.ai_outputs["answer_mapping"] = {
            "answers": [
                {
                    "part_key": "Q1",
                    "extracted_answer_text": "Mapped answer",
                    "extraction_status": "readable",
                    "extraction_reason": None,
                    "mapping_confidence": 0.9,
                }
            ]
        }
        self.ai_outputs["submission_grading"] = {
            "criteria": [
                {
                    "criterion_id": criterion.id,
                    "score": score,
                    "feedback": "Correct core definition.",
                }
            ],
            "feedback": "Good",
            "reasoning_summary": "Matches reference",
            "confidence_score": 0.9,
            "needs_review": False,
        }
        return StudentSubmission.objects.create(
            assignment=self.assignment, student_name="Alice", raw_response_text="Answer"
        )

    def test_grade_submission_job_with_mocked_llm(self):
        submission = self.prepare_grading()
        response = self.client.post(
            reverse("submission-grade", args=[submission.id]), {"regrade": False}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.ai_provider.assert_not_called()
        self.drain_jobs()
        submission.refresh_from_db()
        self.assertEqual(submission.grading_status, "graded")
        self.assertEqual(str(submission.total_score), "4.00")
        self.assertEqual(SubmissionAnswerPart.objects.count(), 1)
        self.assertEqual(GradingResult.objects.count(), 1)

    def test_grading_failure_does_not_expose_provider_details(self):
        from ai.exceptions import LLMGenerationError

        submission = self.prepare_grading()
        self.ai_outputs["answer_mapping"] = LLMGenerationError(
            "provider request id and private details"
        )
        response = self.client.post(
            reverse("submission-grade", args=[submission.id]), {"regrade": False}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        job = AIJob.objects.get(id=response.data["id"])
        self.assertEqual(job.state, "failed")
        self.assertEqual(job.error_message, "AI request failed. Please try again.")
        self.assertNotIn("private details", str(self.client.get(f"/api/ai/jobs/{job.id}/").data))
        self.assertNotIn(
            "private details",
            str(self.client.get(reverse("submission-detail", args=[submission.id])).data),
        )

    def test_grade_all_returns_receipt_and_publishes_students(self):
        self.prepare_grading(score=3)
        StudentSubmission.objects.create(
            assignment=self.assignment, student_name="Bob", raw_response_text="Answer two"
        )
        response = self.client.post(
            reverse("class-grade", args=[self.assignment.id]), {"regrade": False}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(len(response.data["children"]), 2)
        self.ai_provider.assert_not_called()
        self.drain_jobs()
        self.assertEqual(AIJob.objects.get(id=response.data["id"]).state, "succeeded")
        self.assertEqual(
            StudentSubmission.objects.filter(grading_status="graded", total_score=3).count(), 2
        )

    @override_settings(GRAIDER_AI_MAX_BATCH_SUBMISSIONS=1)
    def test_grade_all_rejects_too_many_submissions_before_ai_calls(self):
        self.prepare_grading()
        StudentSubmission.objects.create(
            assignment=self.assignment, student_name="Bob", raw_response_text="Answer"
        )
        response = self.client.post(
            reverse("class-grade", args=[self.assignment.id]), {"regrade": False}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("The limit is 1.", str(response.data))
        self.assertFalse(AIJob.objects.exists())
        self.ai_provider.assert_not_called()

    @override_settings(GRAIDER_AI_MAX_GRADING_QUESTIONS=1)
    def test_grade_all_rejects_too_many_questions_before_ai_calls(self):
        self.prepare_grading()
        QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q2", text="Second question", max_marks=1
        )
        response = self.client.post(
            reverse("class-grade", args=[self.assignment.id]), {"regrade": False}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(AIJob.objects.exists())
        self.ai_provider.assert_not_called()

    def test_grade_all_pauses_on_provider_spend_limit(self):
        from ai.exceptions import LLMSpendLimitError

        self.prepare_grading()
        self.ai_outputs["answer_mapping"] = LLMSpendLimitError("Sensitive provider details")
        response = self.client.post(
            reverse("class-grade", args=[self.assignment.id]), {"regrade": False}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        job = AIJob.objects.get(id=response.data["id"])
        self.assertEqual(job.state, "paused_quota")
        self.assertNotIn("Sensitive", str(self.client.get(f"/api/ai/jobs/{job.id}/").data))

    def test_repeat_grading_replays_action_key_without_duplicate_ai_work(self):
        submission = self.prepare_grading()
        route = reverse("submission-grade", args=[submission.id])
        first = self.client.post(
            route, {"regrade": False}, format="json", HTTP_IDEMPOTENCY_KEY="repeat"
        )
        self.assertEqual(first.status_code, 202)
        self.drain_jobs()
        repeated = self.client.post(
            route, {"regrade": False}, format="json", HTTP_IDEMPOTENCY_KEY="repeat"
        )
        self.assertEqual(repeated.status_code, 202)
        self.assertEqual(first.data["id"], repeated.data["id"])
        self.drain_jobs()
        self.assertEqual(self.ai_provider.call_count, 2)
        self.assertEqual(
            self.client.post(route, {"regrade": False}, format="json").status_code, 409
        )

    def test_in_progress_grading_rejects_second_request(self):
        submission = self.prepare_grading()
        submission.grading_status = "grading"
        submission.save()
        response = self.client.post(
            reverse("submission-grade", args=[submission.id]), {"regrade": False}, format="json"
        )
        self.assertEqual(response.status_code, 409)
        self.ai_provider.assert_not_called()

    def test_submission_grading_endpoint_returns_nested_payload(self):
        submission = self.prepare_grading()
        self.assertEqual(
            self.client.post(
                reverse("submission-grade", args=[submission.id]), {"regrade": False}, format="json"
            ).status_code,
            202,
        )
        self.drain_jobs()
        response = self.client.get(reverse("submission-detail", args=[submission.id]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["submission"]["student_name"], "Alice")
        self.assertEqual(len(response.data["answer_parts"]), 1)
        self.assertEqual(len(response.data["grading_results"]), 1)

    def test_review_patch_updates_total_and_marks_submission_reviewed(self):
        submission = StudentSubmission.objects.create(
            assignment=self.assignment,
            student_name="Dana",
            raw_response_text="Answer",
        )
        result = GradingResult.objects.create(
            submission=submission,
            question_part=self.question,
            score="3",
            max_score="5",
            feedback="AI feedback",
        )

        response = self.client.patch(
            reverse("submission-question-grade", args=[submission.id, self.question.id]),
            {
                "grade_updated_at": result.updated_at,
                "score": "4.50",
                "feedback": "Teacher-adjusted feedback.",
                "needs_review": False,
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        submission.refresh_from_db()
        result.refresh_from_db()
        self.assertEqual(str(submission.total_score), "4.50")
        self.assertEqual(submission.grading_status, StudentSubmission.GradingStatus.REVIEWED)
        self.assertEqual(str(result.score), "4.50")
        self.assertEqual(result.feedback, "Teacher-adjusted feedback.")

    def test_finalize_and_export_csv(self):
        submission = StudentSubmission.objects.create(
            assignment=self.assignment,
            student_name="Elliot",
            student_identifier="E-1",
            raw_response_text="Answer",
        )
        GradingResult.objects.create(
            submission=submission,
            question_part=self.question,
            score="4.50",
            max_score="5",
            feedback="Final feedback",
        )

        finalize_response = self.client.post(
            reverse("submission-finalize", args=[submission.id]),
            {},
            format="json",
        )
        export_response = self.client.get(
            reverse("assignment-export-csv", args=[self.assignment.id])
        )

        self.assertEqual(finalize_response.status_code, 200)
        submission.refresh_from_db()
        self.assertEqual(submission.grading_status, StudentSubmission.GradingStatus.FINALIZED)
        self.assertEqual(str(submission.total_score), "4.50")
        self.assertIsNotNone(submission.finalized_at)

        self.assertEqual(export_response.status_code, 200)
        self.assertEqual(export_response["Content-Type"], "text/csv")
        content = export_response.content.decode("utf-8")
        self.assertIn(
            "student_name,student_identifier,grading_status,total_score,finalized_at,Q1_score,Q1_feedback",
            content,
        )
        self.assertIn("Elliot,E-1,finalized,4.50", content)
        self.assertIn("Final feedback", content)


class QuestionGenerationServiceTests(TestCase):
    def test_one_request_includes_all_sections_even_with_a_focus_hint(self):
        source = "1 Matrix notation\n[1.1] Given f(x).\n2 ∥w∥2\n42\n2 Clustering\n[2.1] Explain."
        assignment = SimpleNamespace(
            title="Quiz Q1", course_name="Math", raw_assignment_text=source, teacher=None
        )
        service = Mock()
        parse = service.parse
        parse.return_value = GeneratedQuestionSetSchema(
            parts=[
                {"text": "Given f(x).\n2 ∥w∥2\n42", "max_marks": 2, "source_label": "1.1"},
                {"text": "Explain.", "source_label": "2.1"},
            ]
        )
        result = generate_question_parts(assignment, service=service)
        parse.assert_called_once()
        self.assertIn(source, parse.call_args.kwargs["user_prompt"])
        self.assertEqual([part.source_label for part in result.parts], ["1.1", "2.1"])
        self.assertTrue(result.parts[1].uncertainty_reason)

    def test_build_shared_context_uses_context_parts_and_referenced_siblings(self):
        user = User.objects.create_user(
            email="context@example.com",
            full_name="Context User",
            password="StrongPass123!",
        )
        assignment = Assignment.objects.create(
            teacher=user,
            title="Context Assignment",
            raw_assignment_text="Question 1",
        )
        QuestionPart.objects.create(
            assignment=assignment,
            part_key="Q1",
            source_label="1",
            parent_key="1",
            part_type=QuestionPart.PartType.CONTEXT,
            text="Consider the function f(x) = x^T A x + b^T x + c.",
            max_marks="0",
            display_order=0,
        )
        first_question = QuestionPart.objects.create(
            assignment=assignment,
            part_key="Q2",
            source_label="1.1",
            parent_key="1",
            part_type=QuestionPart.PartType.QUESTION,
            text="Write the function in matrix notation.",
            max_marks="3",
            display_order=1,
        )
        QuestionPart.objects.create(
            assignment=assignment,
            part_key="Q3",
            source_label="1.2",
            parent_key="1",
            part_type=QuestionPart.PartType.QUESTION,
            text="Write the gradient of f from the previous question in matrix notation.",
            max_marks="3",
            display_order=2,
        )

        shared_context = live_parts(assignment)[-1].shared_context

        self.assertIn("Shared context 1", shared_context)
        self.assertIn("Consider the function f(x)", shared_context)
        self.assertIn("Previous part 1.1", shared_context)
        self.assertIn(first_question.text, shared_context)
