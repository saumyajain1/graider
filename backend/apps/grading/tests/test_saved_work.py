import csv
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from ai.exceptions import LLMGenerationError
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from rest_framework.test import APITestCase

from apps.ai_jobs.models import AIJob
from apps.ai_jobs.tests.helpers import JobExecutionMixin
from apps.assignments.models import QuestionPart

from ..models import (
    GradingResult,
    LLMUsage,
    ReferenceAnswer,
    RubricCriterion,
    SubmissionAnswerPart,
    SubmissionImport,
)
from . import test_criterion_grading as grading
from .test_uploads import PRIVATE_TEST_STORAGE


class SavedWorkTests(JobExecutionMixin, APITestCase):
    def setUp(self):
        super().setUp()
        grading.CriterionGradingTests.setup_fixture(self)
        self.detail = reverse("question-detail", args=[self.question.id])
        self.rubric = reverse("rubric-criterion-detail", args=[self.criteria[0].id])
        self.payload = grading.CriterionGradingTests.review_payload(self, ("2", "3"))

    def saved_grade(self):
        self.payload["grade_updated_at"] = (
            self.submission.grading_results.filter(question_part=self.question)
            .values_list("updated_at", flat=True)
            .first()
        )
        response = self.client.patch(self.url, self.payload, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        return self.submission.grading_results.get(question_part=self.question)

    def finalized_grade(self):
        result = self.saved_grade()
        response = self.client.post(reverse("submission-finalize", args=[self.submission.id]))
        self.assertEqual(response.status_code, 200, response.data)
        self.submission.refresh_from_db()
        return result

    def test_reopen_keeps_marks_and_feedback_for_regrading(self):
        result = self.finalized_grade()
        url = reverse("submission-reopen", args=[self.submission.pk])
        self.assertEqual(self.client.post(url).status_code, 200)
        self.submission.refresh_from_db()
        self.assertIsNone(self.submission.finalized_at)
        self.assertEqual(self.submission.grading_status, "reviewed")
        self.assertEqual(self.submission.total_score, result.score)
        self.assertEqual(self.submission.grading_results.get().feedback, result.feedback)
        self.assertEqual(self.client.post(url).status_code, 409)
        self.assertFalse(AIJob.objects.exists())

    def export(self):
        response = self.client.get(reverse("assignment-export-csv", args=[self.assignment.id]))
        return next(csv.DictReader(StringIO(response.content.decode())))

    def preview(self, method, url, payload=None):
        response = method(url, payload, format="json")
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(
            response.data["detail"], "Saved work is affected. Review the change and confirm again."
        )
        return {"HTTP_X_CONFIRM_IMPACT": response.data["version"]}

    def approved(self, method, url, payload=None):
        return method(url, payload, format="json", **self.preview(method, url, payload))

    @override_settings(STORAGES=PRIVATE_TEST_STORAGE)
    def test_flagged_work_from_approval_through_retry_export_and_deletion(self):
        assignment_id = self.assignment.pk
        originals = self.upload_synthetic_work(assignment_id)
        extra = self.approve_uncertain_question()
        job = self.interrupt_and_resume_grading()
        self.check_private_listing(assignment_id)
        self.finalize_and_revise(extra)
        self.delete_and_check_retention(assignment_id, originals, job)

    def upload_synthetic_work(self, assignment_id):
        self.assignment.source_file.save("assignment.txt", SimpleUploadedFile("a.txt", b"Exam"))
        self.submission.response_file.save(
            "work.txt", SimpleUploadedFile("work.txt", b"Private student text")
        )
        imports = reverse("submission-import-list", args=[assignment_id])
        response = self.client.post(
            imports,
            {
                "file": SimpleUploadedFile(
                    "group.csv", b"student_name,response_text\nSam,Private CSV\n"
                )
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201, response.data)
        return [
            self.assignment.source_file.name,
            self.submission.response_file.name,
            SubmissionImport.objects.get().source_file.name,
        ]

    def approve_uncertain_question(self):
        extra = QuestionPart.objects.create(
            assignment=self.assignment,
            part_key="Q2",
            text="Check units.",
            max_marks=1,
            display_order=1,
            created_by_ai=True,
            uncertainty_reason="Unclear unit on page 1.",
        )
        endpoint = reverse("submission-grade", args=[self.submission.pk])
        ReferenceAnswer.objects.create(question_part=extra, answer_text="Use grams.")
        RubricCriterion.objects.create(
            question_part=extra, title="Units", description="Uses grams.", max_points=1
        )
        self.assertEqual(
            self.client.post(endpoint, {"regrade": False}, format="json").status_code, 400
        )
        self.assertFalse(AIJob.objects.exists())
        approved = self.client.patch(
            reverse("question-detail", args=[extra.pk]),
            {"approve_version": extra.updated_at.isoformat()},
            format="json",
        )
        self.assertEqual(approved.status_code, 200, approved.data)
        return extra

    def interrupt_and_resume_grading(self):
        endpoint = reverse("submission-grade", args=[self.submission.pk])
        # Fail after mapping so a retry must reuse the uncertain transcription.
        grading.CriterionGradingTests.mapping(self)
        answers = self.ai_outputs["answer_mapping"]["answers"]
        answers[0].update(
            extraction_status="partial",
            extraction_issue="Unclear last word.",
            mapping_issue="Page 2 precedes page 1.",
            extracted_answer_text="Private mapped fragment",
        )
        answers.append(
            dict(
                answers[0],
                part_key="Q2",
                extracted_answer_text="",
                extraction_status="blank",
                extraction_issue=None,
                mapping_issue=None,
            )
        )
        self.ai_outputs["submission_grading"] = LLMGenerationError("Synthetic interruption")
        admitted = self.client.post(endpoint, {"regrade": False}, format="json")
        self.assertEqual(admitted.status_code, 202, admitted.data)
        self.drain_jobs()
        job = AIJob.objects.get(pk=admitted.data["id"])
        self.assertEqual(job.state, "failed")
        self.assertFalse(self.submission.grading_results.exists())
        proposed = grading.CriterionGradingTests.grade(self)
        proposed.needs_review = True
        self.ai_outputs["submission_grading"] = proposed
        with patch("apps.ai_jobs.views.notify_worker", return_value=True):
            resumed = self.client.post(reverse("ai-job-retry", args=[job.pk]), {}, format="json")
        self.assertEqual(resumed.status_code, 202, resumed.data)
        self.drain_jobs()
        operations = [call.kwargs["operation"] for call in self.ai_provider.call_args_list]
        self.assertEqual(operations, ["answer_mapping", "submission_grading", "submission_grading"])
        return job

    def check_private_listing(self, assignment_id):
        listing = self.client.get(reverse("submission-list", args=[assignment_id]))
        self.assertEqual(listing.status_code, 200)
        for secret in (b"Private student text", b"Private CSV", b"Private mapped fragment"):
            self.assertNotIn(secret, listing.content)
        row = next(item for item in listing.data if item["id"] == self.submission.pk)
        self.assertEqual((row["extraction_count"], row["grading_count"]), (1, 1))
        self.assertEqual(row["total_score"], "3.50")

    def finalize_and_revise(self, extra):
        finalize = reverse("submission-finalize", args=[self.submission.pk])
        self.assertEqual(self.client.post(finalize).status_code, 400)
        self.payload["needs_review"] = False
        self.assertEqual(self.saved_grade().score, 5)
        units = extra.rubric_criteria.get()
        revised = self.client.patch(
            reverse("submission-question-grade", args=[self.submission.pk, extra.pk]),
            {
                "grade_updated_at": self.submission.grading_results.get(
                    question_part=extra
                ).updated_at,
                "criterion_results": [{"criterion_id": units.pk, "score": "1", "feedback": "OK"}],
                "feedback": "Reviewed separately.",
            },
            format="json",
        )
        self.assertEqual(revised.status_code, 200, revised.data)
        self.assertEqual(self.client.post(finalize).status_code, 200)
        self.assertEqual(self.export()["Q1_score"], "5.00")
        self.assertEqual(self.export()["total_score"], "6.00")

        change = {"max_marks": "2.50"}
        self.assertEqual(self.approved(self.client.patch, self.detail, change).status_code, 200)
        self.assertEqual(self.export()["total_score"], "3.50")
        edit = {"title": "Updated definition"}
        self.assertEqual(self.approved(self.client.patch, self.rubric, edit).status_code, 200)
        self.assertEqual(self.export()["total_score"], "3.50")
        remove = reverse("question-detail", args=[extra.pk])
        self.assertEqual(self.approved(self.client.delete, remove).status_code, 204)
        review = self.client.get(self.review_url).data
        self.assertEqual(review["submission"]["total_score"], "2.50")
        self.assertEqual(review["grading_results"][0]["feedback"], "Teacher summary.")
        self.assertEqual(review["answer_parts"][0]["extraction_issue"], "Unclear last word.")
        self.assertEqual(review["answer_parts"][0]["mapping_issue"], "Page 2 precedes page 1.")
        result = self.export()
        self.assertEqual(result["total_score"], review["submission"]["total_score"])
        self.assertEqual(result["Q1_feedback"], review["grading_results"][0]["feedback"])
        self.assertEqual(result["grading_status"], "finalized")
        self.assertNotIn("Q2_score", result)
        self.assertNotIn("Q2_feedback", result)
        self.assertIn("Rubric changed", review["grading_results"][0]["stale_reasons"])
        self.assertEqual(list(review["submission"]["removed_questions"].values()), ["Q2"])
        self.assertEqual(len(self.ai_provider.call_args_list), 3)

    def delete_and_check_retention(self, assignment_id, originals, job):
        self.assertTrue(job.steps.exists())
        # The simulated provider bypasses billing. Add a synthetic usage receipt.
        receipt = LLMUsage.objects.create(
            user=self.teacher,
            operation="answer_mapping",
            model="synthetic",
            total_tokens=42,
            status=LLMUsage.Status.SUCCEEDED,
        )
        with self.captureOnCommitCallbacks(execute=True):
            deleted = self.client.delete(reverse("assignment-detail", args=[assignment_id]))
            self.assertEqual(deleted.status_code, 204)
            self.assertTrue(all(default_storage.exists(key) for key in originals))
        self.assertFalse(any(default_storage.exists(key) for key in originals))
        self.assertFalse(AIJob.objects.filter(pk=job.pk).exists())
        receipt.refresh_from_db()
        self.assertEqual(receipt.total_tokens, 42)

    def test_one_notice_survives_question_regrade_and_clears_after_successful_full_regrade(self):
        self.saved_grade()
        self.saved_answer()
        extra = QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q2", text="Remove", max_marks=1
        )
        GradingResult.objects.create(
            submission=self.submission, question_part=extra, max_score=1, score=1
        )
        self.assertEqual(
            self.approved(
                self.client.delete, reverse("question-detail", args=[extra.pk])
            ).status_code,
            204,
        )
        self.ai_outputs["submission_grading"] = grading.CriterionGradingTests.grade(self)
        url = reverse("submission-grade", args=[self.submission.pk])
        answer = self.submission.answer_parts.get()
        payload = {
            "regrade": True,
            "question_part_id": self.question.pk,
            "answer_updated_at": answer.updated_at.isoformat(),
        }
        response = self.confirm_replacement(url, payload)
        self.assertEqual(response.status_code, 202, response.data)
        self.drain_jobs()
        self.submission.refresh_from_db()
        self.assertIn(str(extra.pk), self.submission.removed_questions)
        self.ai_outputs["submission_grading"] = LLMGenerationError("Provider unavailable")
        self.run_submission_job(self.submission, regrade=True)
        self.submission.refresh_from_db()
        self.assertIn(str(extra.pk), self.submission.removed_questions)
        self.ai_outputs["submission_grading"] = grading.CriterionGradingTests.grade(self)
        self.run_submission_job(self.submission, regrade=True)
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.removed_questions, {})
        self.assertEqual(self.submission.grading_results.get().stale_changes, [])

    def test_maximum_change_with_rubric_alone_and_partial_score(self):
        payload = {"max_marks": "6.00"}
        self.preview(self.client.patch, self.detail, payload)
        self.payload["criterion_results"][0]["score"] = None
        result = self.saved_grade()
        result.criterion_results[1]["score"] = "0"
        result.save()
        response = self.approved(self.client.patch, self.detail, payload)
        self.assertEqual(response.status_code, 200, response.data)
        result.refresh_from_db()
        self.assertEqual([row["score"] for row in result.criterion_results], [None, "0.00"])
        self.assertIsNone(result.score)
        self.assertEqual(self.export()["total_score"], "")

    def test_new_saved_work_between_previews_cannot_be_removed_with_an_old_version(self):
        token = self.preview(self.client.delete, self.detail)
        self.saved_answer()
        refused = self.client.delete(self.detail, **token)
        self.assertEqual(refused.status_code, 409)
        self.assertTrue(self.submission.answer_parts.exists())
        self.assertNotEqual(refused.data["version"], token["HTTP_X_CONFIRM_IMPACT"])
        self.assertEqual(
            self.client.delete(self.detail, HTTP_X_CONFIRM_IMPACT="yes").status_code, 409
        )
        self.assertEqual(
            self.client.patch(
                self.detail, {"part_type": "context"}, format="json", **token
            ).status_code,
            409,
        )
        self.assertTrue(self.question.rubric_criteria.exists())

    def test_separate_notices_and_recalculated_totals_are_scoped_to_the_owner(self):
        self.saved_grade()
        self.submission.removed_questions = {"999": "Previously removed"}
        self.submission.save()
        self.assertEqual(self.approved(self.client.delete, self.detail).status_code, 204)
        url = reverse("removed-question-notice", args=[self.submission.pk, self.question.pk])
        self.client.force_authenticate(None)
        self.assertIn(self.client.delete(url).status_code, (401, 403))
        self.client.force_authenticate(self.teacher)
        self.assertEqual(self.client.delete(url).status_code, 204)
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.removed_questions, {"999": "Previously removed"})
        self.assertIsNone(self.submission.total_score)

    def test_saved_snapshot_failure_rolls_back_live_rubric_scaling(self):
        result = self.saved_grade()
        result.max_score = Decimal("1")
        result.criterion_results = [{"max_points": "0.25", "score": "0.10"} for _ in range(4)]
        result.save()
        response = self.approved(self.client.patch, self.detail, {"max_marks": "0.03"})
        self.assertEqual(response.status_code, 400, response.data)
        self.question.refresh_from_db()
        self.assertEqual(self.question.max_marks, 5)
        self.assertEqual(self.question.rubric_criteria.first().max_points, 2)
        result.refresh_from_db()
        self.assertEqual(result.max_score, 1)

    def test_reference_alone_protects_removal_and_mapping_does_not_block_marks(self):
        self.question.rubric_criteria.all().delete()
        key = self.preview(self.client.delete, self.detail)
        self.assertTrue(hasattr(self.question, "reference_answer"))
        self.saved_answer()
        self.assertEqual(
            self.client.patch(self.detail, {"max_marks": "4"}, format="json").status_code, 200
        )
        self.assertEqual(self.client.delete(self.detail, **key).status_code, 409)
        self.assertTrue(self.question.submission_answer_parts.exists())

    def test_rubric_changes_are_scoped_and_criterion_deletion_requires_its_own_approval(self):
        self.saved_grade()
        unrelated = QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q2", text="Other", max_marks=4
        )
        other = GradingResult.objects.create(
            submission=self.submission, question_part=unrelated, score=3, max_score=4
        )
        change = {"title": "Updated title"}
        saved = self.preview(self.client.patch, self.rubric, change)
        self.assertEqual(self.client.delete(self.rubric, **saved).status_code, 409)
        self.assertEqual(
            self.client.patch(self.rubric, change, format="json", **saved).status_code, 200
        )
        other.refresh_from_db()
        self.assertEqual(other.stale_changes, [])
        self.assertEqual(other.score, 3)
        self.assertEqual(self.question.grading_results.get().stale_changes, ["Rubric changed"])

    def test_saving_marks_without_saved_work_needs_no_confirmation(self):
        self.criteria[0].delete()
        self.criteria[1].delete()
        response = self.client.patch(self.detail, {"max_marks": 4}, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.question.refresh_from_db()
        self.assertEqual(self.question.max_marks, 4)

    def test_adding_first_criterion_and_reordering_are_safe(self):
        self.question.rubric_criteria.all().delete()
        url = reverse("rubric-criterion-create", args=[self.question.pk])
        payload = {
            "title": "Test",
            "description": "Check",
            "max_points": 5,
        }
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        row = reverse("rubric-criterion-detail", args=[response.data["id"]])
        self.assertEqual(
            self.client.patch(row, {"display_order": 0}, format="json").status_code, 200
        )

    def test_assignment_wide_rubric_replacement_publishes_once_and_keeps_previous_scores(self):
        result = self.saved_grade()
        original = result.criterion_results
        url = reverse("rubric-generate", args=[self.assignment.pk])
        self.ai_outputs["rubric_generation"] = {
            "criteria": [{"title": "Updated", "description": "Changed", "max_points": 5}]
        }
        response = self.confirm_replacement(url, {"replace_existing": True})
        self.assertEqual(response.status_code, 202, response.data)
        self.drain_jobs()
        self.assertEqual(AIJob.objects.get().state, "succeeded")
        self.assertEqual(self.question.rubric_criteria.get().title, "Updated")
        result.refresh_from_db()
        self.assertEqual(result.criterion_results, original)
        self.assertEqual(result.stale_changes, ["Rubric changed"])
        self.assertEqual(result.score, 5)

    def test_delete_unused_and_rubric_only_questions(self):
        new = QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q2", text="Other", max_marks=1
        )
        self.assertEqual(
            self.client.delete(reverse("question-detail", args=[new.pk])).status_code, 204
        )
        self.question.reference_answer.delete()
        self.preview(self.client.delete, self.detail)
        self.assertEqual(self.question.rubric_criteria.count(), 2)

    def test_mapped_answer_alone_requires_confirmation(self):
        self.question.reference_answer.delete()
        self.question.rubric_criteria.all().delete()
        self.saved_answer()
        old = self.preview(self.client.delete, self.detail)
        self.assertEqual(self.client.delete(self.detail, **old).status_code, 204)
        self.assertFalse(SubmissionAnswerPart.objects.exists())
        self.submission.refresh_from_db()
        self.assertIn(str(self.question.pk), self.submission.removed_questions)
        self.assertIsNone(self.submission.total_score)

    def saved_answer(self):
        return SubmissionAnswerPart.objects.create(
            submission=self.submission, question_part=self.question, answer_text="Teacher corrected"
        )

    def test_delete_rechecks_changed_grades_and_rolls_back_if_reordering_fails(self):
        result = self.saved_grade()
        saved = self.preview(self.client.delete, self.detail)
        result.feedback = "Just revised"
        result.save()
        self.assertEqual(self.client.delete(self.detail, **saved).status_code, 409)
        current = self.preview(self.client.delete, self.detail)
        with patch("apps.assignments.views.normalize_question_order", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.client.delete(self.detail, **current)
        result.refresh_from_db()
        self.assertEqual(result.feedback, "Just revised")
        self.assertTrue(self.question.rubric_criteria.exists())
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.removed_questions, {})

    def test_finalized_delete_recalculates_and_teacher_dismisses_only_that_notice(self):
        first = self.saved_grade()
        second = QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q2", text="Keep", max_marks=5, display_order=1
        )
        other = GradingResult.objects.create(
            question_part=second,
            submission=self.submission,
            score=5,
            max_score=5,
            stale_changes=["Rubric changed"],
        )
        self.submission.grading_status = "finalized"
        self.submission.total_score = 10
        self.submission.save()
        self.assertEqual(self.approved(self.client.delete, self.detail).status_code, 204)
        self.assertFalse(GradingResult.objects.filter(pk=first.pk).exists())
        second.refresh_from_db()
        self.assertEqual(second.display_order, 0)
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.grading_status, "finalized")
        self.assertEqual(self.submission.total_score, 5)
        self.assertEqual(self.submission.removed_questions, {str(self.question.id): "Q1"})
        row = self.export()
        self.assertNotIn("Q1_score", row)
        self.assertEqual(row["total_score"], "5.00")
        self.assertEqual(row["Q2_score"], "5.00")
        review = self.client.get(self.review_url).data
        self.assertEqual(review["submission"]["total_score"], "5.00")
        self.assertEqual(review["grading_results"][0]["score"], "5.00")
        dismiss = reverse("removed-question-notice", args=[self.submission.pk, self.question.pk])
        self.assertEqual(self.client.delete(dismiss).status_code, 204)
        self.submission.refresh_from_db()
        self.assertFalse(self.submission.removed_questions)
        other.refresh_from_db()
        self.assertEqual(other.stale_changes, ["Rubric changed"])

    def test_conversion_preserves_question_text_and_incomplete_total(self):
        self.saved_grade()
        self.saved_answer()
        QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q2", text="Keep", max_marks=3
        )
        change = {"part_type": "context"}
        old = self.preview(self.client.patch, self.detail, change)
        self.assertTrue(self.question.grading_results.exists())
        self.assertEqual(
            self.client.patch(self.detail, change, format="json", **old).status_code, 200
        )
        self.question.refresh_from_db()
        self.assertEqual(self.question.part_type, "context")
        self.assertIsNone(self.question.max_marks)
        self.assertFalse(self.question.grading_results.exists())
        self.assertFalse(self.question.rubric_criteria.exists())
        self.assertFalse(self.question.submission_answer_parts.exists())
        self.assertFalse(hasattr(self.question, "reference_answer"))
        self.assertEqual(self.export()["total_score"], "")

    def test_maximum_change_rescales_saved_scores_and_live_criteria_in_one_transaction(self):
        self.payload["criterion_results"][0]["score"] = "1"
        result = self.finalized_grade()
        original_date = self.submission.finalized_at
        self.assertEqual(
            self.client.patch(self.detail, {"max_marks": "5.00"}, format="json").status_code, 200
        )
        change = {"max_marks": "2.50"}
        token = self.preview(self.client.patch, self.detail, change)
        self.assertEqual(
            self.client.patch(self.detail, {"max_marks": "4"}, format="json", **token).status_code,
            409,
        )
        response = self.client.patch(self.detail, change, format="json", **token)
        self.assertEqual(response.status_code, 200, response.data)
        result.refresh_from_db()
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.finalized_at, original_date)
        self.assertEqual(self.submission.total_score, Decimal("2.00"))
        self.assertEqual(self.export()["Q1_score"], "2.00")
        self.assertEqual(result.feedback, "Teacher summary.")
        self.assertTrue(result.teacher_edited)
        self.assertEqual([row["score"] for row in result.criterion_results], ["0.50", "1.50"])
        self.assertEqual(
            list(self.question.rubric_criteria.values_list("max_points", flat=True)),
            [1, Decimal("1.5")],
        )
        self.assertIn(
            "Maximum marks changed",
            self.client.get(self.review_url).data["grading_results"][0]["stale_reasons"],
        )

    def test_impossible_scaling_is_rejected_and_unchanged_setup_is_preserved(self):
        self.saved_grade()
        response = self.approved(self.client.patch, self.detail, {"max_marks": "0.01"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("0.01", str(response.data))
        self.question.refresh_from_db()
        self.assertEqual(self.question.max_marks, 5)
        self.assertEqual(self.question.rubric_criteria.first().max_points, 2)
        self.assertEqual(self.submission.grading_results.get().score, 5)

    def test_rubric_edit_keeps_published_snapshot_and_finalization(self):
        result = self.finalized_grade()
        original = result.criterion_results
        self.assertEqual(
            self.client.patch(
                self.rubric, {"title": self.criteria[0].title}, format="json"
            ).status_code,
            200,
        )
        response = self.approved(self.client.patch, self.rubric, {"max_points": "1.50"})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.approved(self.client.delete, self.rubric).status_code, 204)
        self.assertEqual(
            self.client.get(self.review_url).data["grading_results"][0]["stale_reasons"],
            ["Rubric changed"],
        )
        result.refresh_from_db()
        self.submission.refresh_from_db()
        self.assertEqual(result.criterion_results, original)
        self.assertEqual(result.score, 5)
        self.assertEqual(self.submission.grading_status, "finalized")
        self.assertEqual(self.export()["Q1_score"], "5.00")
        self.assertEqual(self.saved_grade().score, 5)

    def test_rubric_addition_and_late_edits_to_background_replacements(self):
        self.saved_grade()
        url = reverse("rubric-criterion-create", args=[self.question.pk])
        row = {
            "title": "Detail",
            "description": "Support",
            "max_points": "1",
        }
        self.assertEqual(self.approved(self.client.post, url, row).status_code, 201)
        url = reverse("rubric-generate", args=[self.assignment.pk])
        self.ai_outputs["rubric_generation"] = {
            "criteria": [{"title": "Changed", "description": "Updated", "max_points": 5}]
        }
        job = self.confirm_replacement(url, {"replace_existing": True})
        self.assertEqual(job.status_code, 202)
        self.saved_grade()
        self.drain_jobs()
        self.assertEqual(AIJob.objects.get().state, "superseded")
        self.assertEqual(self.question.rubric_criteria.count(), 3)
        self.assertEqual(self.submission.grading_results.get().score, 5)

    def test_question_replacement_checks_admission_and_publication(self):
        self.assignment.raw_assignment_text = "Explain osmosis."
        self.assignment.save()
        self.finalized_grade()
        self.ai_outputs["question_generation"] = {"parts": [{"text": "New work", "max_marks": 5}]}
        url = reverse("question-generate", args=[self.assignment.id])
        payload = {"replace_existing": True}
        response = self.confirm_replacement(url, payload)
        self.assertEqual(response.status_code, 202, response.data)
        self.saved_answer()
        self.drain_jobs()
        self.assertEqual(AIJob.objects.get().state, "superseded")
        self.assertTrue(self.question.grading_results.exists())
        response = self.confirm_replacement(url, payload)
        self.drain_jobs()
        self.assertEqual(AIJob.objects.get(pk=response.data["id"]).state, "succeeded")
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.grading_status, "finalized")
        self.assertIsNone(self.submission.total_score)
        self.assertIn(str(self.question.id), self.submission.removed_questions)
        self.assertFalse(self.submission.answer_parts.exists())
