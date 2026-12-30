import csv
import io
from contextlib import nullcontext
from decimal import Decimal
from unittest.mock import Mock, patch

from ai.operations import grade_question_part
from ai.output_schemas import GeneratedCriterionGradeSchema, GeneratedQuestionGradeSchema
from django.urls import reverse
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
from ..services.scoring import build_rubric_text


class CriterionGradingTests(JobExecutionMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.setup_fixture()

    def setup_fixture(self):
        self.teacher = User.objects.create_user(
            email="criteria@example.com", password="test-password"
        )
        self.client.force_authenticate(self.teacher)
        self.assignment = Assignment.objects.create(teacher=self.teacher, title="Science")
        self.question = QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q1", text="Explain osmosis.", max_marks=5
        )
        ReferenceAnswer.objects.create(
            question_part=self.question,
            answer_text="Teacher reference: water crosses a partially permeable membrane.",
        )
        self.criteria = [
            RubricCriterion.objects.create(
                question_part=self.question,
                title=title,
                description=description,
                max_points=points,
                display_order=index,
            )
            for index, (title, description, points) in enumerate(
                [
                    ("Definition", "Identifies movement of water.", 2),
                    ("Mechanism", "Explains the concentration gradient and membrane.", 3),
                ]
            )
        ]
        self.submission = StudentSubmission.objects.create(
            assignment=self.assignment,
            student_name="Alex",
            student_identifier="2026-01",
            raw_response_text="Water crosses a membrane.",
        )
        self.url = reverse("submission-question-grade", args=[self.submission.pk, self.question.pk])
        self.review_url = reverse("submission-detail", args=[self.submission.pk])

    def grade(self, scores=(1.5, 2)):
        return GeneratedQuestionGradeSchema(
            criteria=[
                GeneratedCriterionGradeSchema(
                    criterion_id=criterion.pk,
                    score=score,
                    feedback=f"Feedback for {criterion.title}.",
                )
                for criterion, score in zip(self.criteria, scores)
            ],
            feedback="Overall feedback.",
            reasoning_summary="Evidence from the answer.",
            confidence_score=0.9,
            needs_review=False,
        )

    def review_payload(self, scores=("1.00", "2.00")):
        return {
            "grade_updated_at": self.submission.grading_results.filter(question_part=self.question)
            .values_list("updated_at", flat=True)
            .first(),
            "criterion_results": [
                {
                    "criterion_id": criterion.pk,
                    "score": score,
                    "feedback": f"Reviewed {criterion.title}.",
                }
                for criterion, score in zip(self.criteria, scores)
            ],
            "feedback": "Teacher summary.",
        }

    def mapping(self):
        self.ai_outputs["answer_mapping"] = {
            "answers": [
                {
                    "part_key": "Q1",
                    "extracted_answer_text": self.submission.raw_response_text,
                    "extraction_status": "readable",
                    "extraction_issue": None,
                    "mapping_issue": None,
                }
            ]
        }
        return nullcontext()

    def test_retired_mapping_confidence_is_absent_from_storage(self):
        from django.db import connection

        with connection.cursor() as cursor:
            columns = connection.introspection.get_table_description(
                cursor, SubmissionAnswerPart._meta.db_table
            )
        self.assertNotIn("mapping_confidence", {column.name for column in columns})

    def check_mapping_roundtrip(self, status, text, issue, placement):
        self.mapping()
        self.ai_outputs["answer_mapping"]["answers"][0].update(
            extracted_answer_text=text,
            extraction_status=status,
            extraction_issue=issue,
            mapping_issue=placement,
        )
        self.ai_outputs["submission_grading"] = self.grade()
        self.run_submission_job(self.submission)
        listing = reverse("submission-list", args=[self.assignment.pk])
        endpoint = reverse("submission-grade", args=[self.submission.pk])
        for attempt in range(3):
            detail = self.client.get(self.review_url).data
            row = detail["answer_parts"][0]
            self.assertNotIn("mapping_confidence", row)
            self.assertNotIn("extraction_reason", row)
            self.assertEqual(
                (
                    row["answer_text"],
                    row["extraction_status"],
                    row["extraction_issue"],
                    row["mapping_issue"],
                    row["revision"],
                ),
                (text, status, issue, placement, 1),
            )
            self.assertEqual(
                self.client.get(listing).data[0]["extraction_count"], int(bool(issue or placement))
            )
            result = detail["grading_results"][0]
            self.assertFalse(result["needs_review"])
            self.assertEqual(self.ai_provider.call_count, 1 + (attempt + 1) * int(bool(text)))
            if not text:
                self.assertIsNone(result["confidence_score"])
                self.assertIn(
                    "readable" if status == "unreadable" else "No answer", result["feedback"]
                )
                for criterion in result["criterion_results"]:
                    self.assertEqual(
                        (criterion["score"], criterion["origin"], criterion["confidence"]),
                        ("0.00", "automatic", 5),
                    )
            if attempt == 0:
                response = self.confirm_replacement(
                    endpoint,
                    {
                        "regrade": True,
                        "question_part_id": self.question.pk,
                        "answer_updated_at": row["updated_at"],
                    },
                )
                self.assertEqual(response.status_code, 202, response.data)
                job = AIJob.objects.get(pk=response.data["id"])
                frozen = job.input_snapshot["submission"]["saved_answers"][str(self.question.pk)]
                for key in ("revision", "mapping_issue", "extraction_issue", "extraction_status"):
                    self.assertEqual(frozen[key], row[key])
                self.drain_jobs()
            elif attempt == 1:
                self.run_submission_job(self.submission, regrade=True)
        return row

    def test_readable_ambiguous_label_regrades_exact_unfinished_work(self):
        self.check_mapping_roundtrip(
            "readable", "  teh ∑ = 5!\n1 − 2 = 3\n→  ", None, "Repeated Q1 label on the last page."
        )

    def test_partial_regrades_and_correction_preserve_independent_mapping_issue(self):
        row = self.check_mapping_roundtrip(
            "partial",
            "x² = 3\n→",
            "Handwriting after the arrow is obscured.",
            "Pages 2 and 3 appear reversed.",
        )
        route = reverse("mapped-answer-edit", args=[self.submission.pk, self.question.pk])
        edited = self.client.patch(
            route,
            {"updated_at": row["updated_at"], "answer_text": "x² = 3\n→ x = 3"},
            format="json",
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.data["revision"], 2)
        self.assertEqual(edited.data["extraction_status"], "readable")
        self.assertIsNone(edited.data["extraction_issue"])
        self.assertEqual(edited.data["mapping_issue"], row["mapping_issue"])
        self.assertEqual(self.ai_provider.call_count, 4)
        self.assertEqual(GradingResult.objects.get().stale_changes, ["Answer changed"])

    def test_unreadable_zero_is_stable_across_both_regrades(self):
        self.check_mapping_roundtrip(
            "unreadable", "", "Page 2 is illegible.", "Page 1 is missing. The label is uncertain."
        )

    def test_genuinely_blank_stays_zero_without_review(self):
        self.check_mapping_roundtrip("blank", "", None, None)

    def test_blank_with_ambiguous_placement_retains_warning(self):
        self.check_mapping_roundtrip("blank", "", None, "The unlabelled work might belong here.")

    def test_prompt_uses_saved_reference_and_every_rubric_criterion(self):
        service = Mock()
        question = live_parts(self.assignment)[-1]
        parse = service.parse
        parse.return_value = self.grade()
        grade_question_part(
            question,
            self.question.reference_answer.answer_text,
            build_rubric_text(question),
            self.submission.raw_response_text,
            service=service,
        )
        prompt = parse.call_args.kwargs["user_prompt"]
        self.assertIn(self.question.reference_answer.answer_text, prompt)
        self.assertIn(self.submission.raw_response_text, prompt)
        for criterion in self.criteria:
            self.assertIn(f"criterion_id={criterion.pk}", prompt)
            self.assertIn(criterion.description, prompt)
            self.assertIn(f"{Decimal(str(criterion.max_points)):.2f} pts", prompt)
        self.assertIn("every supplied criterion_id", parse.call_args.kwargs["system_prompt"])

    @patch("ai.operations.grade_question_part")
    def test_ai_breakdown_persists_and_drives_all_totals(self, grade):
        grade.return_value = self.grade()
        with self.mapping():
            self.run_submission_job(self.submission, regrade=True)
        result = GradingResult.objects.get(submission=self.submission)
        self.assertEqual(result.score, Decimal("3.50"))
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.total_score, Decimal("3.50"))
        self.assertEqual(grade.call_args.args[1], self.question.reference_answer.answer_text)
        self.assertIn(self.criteria[1].description, grade.call_args.args[2])
        response = self.client.get(self.review_url)
        rows = response.data["grading_results"][0]["criterion_results"]
        self.assertEqual(rows[1]["score"], "2.00")
        self.assertEqual(rows[1]["max_points"], "3.00")
        self.assertIn("Mechanism", rows[1]["feedback"])

    @patch("ai.operations.grade_question_part")
    def test_grade_warnings_follow_published_inputs_and_preserve_teacher_edits(self, grade):
        def warnings():
            return self.client.get(self.review_url).data["grading_results"][0]["stale_reasons"]

        grade.return_value = self.grade()
        with self.mapping():
            self.run_submission_job(self.submission)
        self.assertEqual(warnings(), [])
        self.assignment.title = "New title"
        self.assignment.save()
        self.assertEqual(warnings(), [])
        self.client.patch(self.url, self.review_payload(), format="json")
        self.criteria[0].description = "Require one more detail"
        self.criteria[0].save()
        self.assertEqual(warnings(), ["Rubric changed"])
        self.assertEqual(GradingResult.objects.get().feedback, "Teacher summary.")
        self.run_submission_job(self.submission, regrade=True)
        self.assertEqual(warnings(), [])
        with patch.dict("os.environ", OPENAI_GRADING_MODEL="gpt-5.4-mini"):
            self.assertEqual(warnings(), ["Grading model changed"])
        with patch.dict("os.environ", GRAIDER_AI_SUBMISSION_GRADING_PROMPT_VERSION="3"):
            self.assertEqual(warnings(), ["Grading prompt changed"])
        self.assignment.description = "Give credit for equivalent answers"
        self.assignment.save()
        self.assertEqual(warnings(), [])
        self.assignment.grading_preferences["grading_instructions"] = (
            "Give credit for equivalent answers"
        )
        self.assignment.save()
        self.assertEqual(warnings(), ["Grading instructions changed"])
        self.question.reference_answer.answer_text = "Revised answer"
        self.question.reference_answer.save()
        self.submission.grading_status = "finalized"
        self.submission.save()
        self.assertCountEqual(
            warnings(), ["Reference answer changed", "Grading instructions changed"]
        )
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.grading_status, "finalized")
        self.assertEqual(grade.call_count, 2)

    def test_mapping_timeout_and_secret_changes_leave_both_grade_views_current(self):
        self.ai_outputs["submission_grading"] = self.grade()
        with self.mapping():
            self.run_submission_job(self.submission)
        with patch.dict(
            "os.environ",
            OPENAI_API_KEY="",
            OPENAI_MAPPING_MODEL="gpt-5.4-mini",
            OPENAI_TIMEOUT_SECONDS="malformed",
            GRAIDER_AI_SUBMISSION_GRADING_PROFILE="openai_primary",
            OPENAI_REFERENCE_REASONING_EFFORT="invalid",
        ):
            detail = self.client.get(self.review_url).data
            self.assertEqual(detail["grading_results"][0]["stale_reasons"], [])
            roster = self.client.get(reverse("submission-list", args=[self.assignment.pk])).data
            self.assertEqual(roster[0]["stale_count"], 0)

    def test_teacher_only_grade_is_independent_of_the_grading_model(self):
        self.client.patch(self.url, self.review_payload(), format="json")
        with patch.dict("os.environ", OPENAI_GRADING_MODEL="gpt-5.4-mini"):
            result = self.client.get(self.review_url).data["grading_results"][0]
        self.assertEqual(result["stale_reasons"], [])

    @patch("ai.operations.grade_question_part")
    def test_current_grade_round_trip_through_review_regrade_and_csv(self, grade):
        def check_saved(total, feedback):
            result = self.client.get(self.review_url).data["grading_results"][0]
            self.assertEqual(result["score"], total)
            self.assertEqual(result["feedback"], feedback)
            csv_result = self.client.get(
                reverse("assignment-export-csv", args=[self.assignment.pk])
            )
            row = next(csv.DictReader(io.StringIO(csv_result.content.decode())))
            self.assertEqual(row["Q1_score"], total)
            self.assertEqual(row["total_score"], total)
            self.assertEqual(row["Q1_feedback"], feedback)
            return result

        grade.return_value = self.grade((2, 3))
        with self.mapping():
            self.run_submission_job(self.submission)
        original = check_saved("5.00", "Overall feedback.")
        self.assertFalse(original["teacher_edited"])
        edit = self.review_payload(("1", "3"))
        self.assertEqual(self.client.patch(self.url, edit, format="json").status_code, 200)
        self.assertTrue(check_saved("4.00", "Teacher summary.")["teacher_edited"])
        grade.return_value = self.grade((1, 2))
        grade.return_value.feedback = "Regraded work."
        self.run_submission_job(self.submission, regrade=True)
        result = check_saved("3.00", "Regraded work.")
        self.assertFalse(result["teacher_edited"])
        edit = self.review_payload(("0", "0"))
        edit["feedback"] = ""
        edit["criterion_results"][0]["feedback"] = ""
        self.assertEqual(self.client.patch(self.url, edit, format="json").status_code, 200)
        saved = check_saved("0.00", "")
        self.assertEqual(saved["criterion_results"][0]["feedback"], "")
        self.assertEqual(grade.call_count, 2)

    def test_list_only_returns_teacher_owned_summaries_while_review_keeps_original_work(self):
        secret = "DISTINCTIVE private student response 49601"
        self.submission.raw_response_text = secret
        self.submission.response_file = "submissions/secret-student-file.txt"
        self.submission.ingestion_notes = secret
        self.submission.last_error = secret
        self.submission.save()
        SubmissionAnswerPart.objects.create(
            submission=self.submission, question_part=self.question, answer_text=secret
        )
        url = reverse("submission-list", args=[self.assignment.pk])
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200, response.data)
        row = response.json()[0]
        self.assertEqual(
            set(row),
            {
                "id",
                "student_name",
                "student_identifier",
                "upload_source",
                "grading_status",
                "created_at",
                "finalized_at",
                "has_grades",
                "total_score",
                "extraction_count",
                "grading_count",
                "stale_count",
            },
        )
        self.assertNotIn(secret, response.content.decode())
        self.assertNotIn("secret-student-file", response.content.decode())
        self.assertFalse(row["has_grades"])
        self.assertIsNone(row["total_score"])
        self.assertEqual(row["extraction_count"], 0)
        detail = reverse("submission-detail", args=[self.submission.id])
        self.assertEqual(self.client.get(detail).data["submission"]["raw_response_text"], secret)
        review = self.client.get(self.review_url).data
        self.assertEqual(review["submission"]["raw_response_text"], secret)
        self.assertIn("/file", review["submission"]["response_file_url"])
        self.assertEqual(review["answer_parts"][0]["answer_text"], secret)
        self.client.force_authenticate(
            User.objects.create_user(email="second@example.com", password="test-only")
        )
        for path in [url, detail]:
            self.assertEqual(self.client.get(path).status_code, 404)

    @patch("ai.operations.grade_question_part")
    def test_independent_counts_and_current_inputs_use_constant_query_count(self, grade):
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        grade.return_value = self.grade()
        grade.return_value.needs_review = True
        url = reverse("submission-list", args=[self.assignment.pk])
        with self.mapping():
            self.ai_outputs["answer_mapping"]["answers"][0].update(
                extraction_status="partial", extraction_issue="Cannot read the last line"
            )
            self.run_submission_job(self.submission)
        with CaptureQueriesContext(connection) as queries:
            first = self.client.get(url)
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.data[0]["stale_count"], 0)
        self.assertEqual(first.data[0]["extraction_count"], 1)
        self.assertEqual(first.data[0]["grading_count"], 1)
        self.assertTrue(first.data[0]["has_grades"])
        self.assertFalse(
            any("raw_response_text" in q["sql"] or "criterion_results" in q["sql"] for q in queries)
        )
        self.criteria[0].description = "Revised grading instructions"
        self.criteria[0].save()
        self.submission.removed_questions = {"909": "Removed"}
        self.submission.grading_status = "finalized"
        self.submission.save()
        other = StudentSubmission.objects.create(
            assignment=self.assignment, student_name="Bea", raw_response_text="PRIVATE"
        )
        second = QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q2", text="Extra", max_marks=2
        )
        SubmissionAnswerPart.objects.create(
            submission=self.submission, question_part=second, extraction_status="blank"
        )
        GradingResult.objects.create(
            submission=self.submission, question_part=second, max_score=2, score=0
        )
        GradingResult.objects.create(submission=other, question_part=second, max_score=2, score=0)
        with CaptureQueriesContext(connection) as many:
            response = self.client.get(url)
        self.assertEqual(len(queries), len(many))
        self.assertEqual(response.status_code, 200, response.data)
        rows = {item["id"]: item for item in response.data}
        row = rows[self.submission.id]
        self.assertEqual(
            [row["extraction_count"], row["grading_count"], row["stale_count"]], [1, 1, 2]
        )
        self.assertEqual(row["grading_status"], "finalized")
        self.assertEqual(rows[other.id]["stale_count"], 0)
        self.assertEqual(rows[other.id]["extraction_count"], 0)
        changed = self.client.patch(
            self.url, {**self.review_payload(), "needs_review": False}, format="json"
        )
        self.assertEqual(changed.status_code, 200, changed.data)
        updated = next(row for row in self.client.get(url).data if row["id"] == self.submission.pk)
        self.assertEqual(updated["grading_count"], 0)
        self.assertEqual(updated["extraction_count"], 1)
        self.assertEqual(updated["stale_count"], 2)

        # Changing a live reference invalidates the saved grade even when there
        # are no recorded changes on the grade itself.
        self.question.reference_answer.answer_text = "Use the updated reference."
        self.question.reference_answer.save()
        review = self.client.get(self.review_url).data["grading_results"][0]
        self.assertIn("Reference answer changed", review["stale_reasons"])
        latest = next(
            item for item in self.client.get(url).data if item["id"] == self.submission.pk
        )
        self.assertEqual(latest["stale_count"], 2)

    def test_batch_initial_grading_skips_incomplete_teacher_marks(self):
        response = self.client.patch(self.url, self.review_payload((None, "0")), format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.grading_status, "pending")
        path = reverse("class-grade", args=[self.assignment.pk])
        self.assertEqual(self.client.post(path, {"regrade": False}, format="json").status_code, 400)
        self.assertFalse(AIJob.objects.exists())
        self.assertTrue(self.client.get(self.review_url).data["submission"]["has_grades"])

    def test_stale_teacher_draft_cannot_replace_a_newer_grade(self):
        payload = self.review_payload()
        payload["grade_updated_at"] = None
        first = self.client.patch(self.url, payload, format="json")
        self.assertEqual(first.status_code, 200, first.data)
        payload["feedback"] = "Outdated draft"
        self.assertEqual(self.client.patch(self.url, payload, format="json").status_code, 409)
        self.assertEqual(GradingResult.objects.get().feedback, "Teacher summary.")

    def test_preview_counts_questions_and_rejects_newer_edits(self):
        submission_url = reverse("submission-grade", args=[self.submission.pk])
        roster_url = reverse("class-grade", args=[self.assignment.pk])
        self.assertEqual(
            self.client.post(roster_url, {"regrade": True}, format="json").data["teacher_count"], 0
        )
        response = self.client.patch(self.url, self.review_payload(("0", "0")), format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["teacher_edited"])
        SubmissionAnswerPart.objects.create(
            submission=self.submission, question_part=self.question, answer_text="Saved"
        )
        for path in (submission_url, roster_url):
            preview = self.client.post(path, {"regrade": True}, format="json").data
            self.assertEqual(preview["teacher_count"], 1)
            self.assertEqual(preview["grade_count"], 1)
            self.client.patch(self.url, self.review_payload(), format="json")
            queued = self.client.post(
                path, {"regrade": True}, format="json", HTTP_X_CONFIRM_IMPACT=preview["version"]
            )
            self.assertEqual(queued.status_code, 409, queued.data)
        self.assertFalse(AIJob.objects.exists())

    def test_ungraded_review_exposes_questions_without_writing_empty_results(self):
        response = self.client.get(self.review_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data["questions"][0]["criteria"]), 2)
        self.assertIn("Teacher reference", response.data["reference_answers"][0]["answer_text"])
        self.assertEqual(response.data["grading_results"], [])
        self.assertFalse(GradingResult.objects.exists())

    @patch("ai.operations.grade_question_part")
    def test_manual_review_needs_no_ai_and_totals_include_zero(self, grade):
        response = self.client.patch(self.url, self.review_payload(("0", "2.5")), format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["score"], "2.50")
        self.submission.refresh_from_db()
        self.assertEqual(self.submission.total_score, Decimal("2.50"))
        self.assertEqual(self.submission.grading_status, "reviewed")
        self.assertEqual(response.data["criterion_results"][0]["score"], "0.00")
        self.assignment.grading_preferences["mode"] = "strict"
        self.assignment.save()
        self.assertEqual(
            self.client.get(self.review_url).data["grading_results"][0]["stale_reasons"], []
        )
        self.assertEqual(
            self.client.get(reverse("submission-list", args=[self.assignment.pk])).data[0][
                "stale_count"
            ],
            0,
        )
        grade.assert_not_called()

    def test_partial_scores_remain_blank_and_total_is_incomplete(self):
        response = self.client.patch(self.url, self.review_payload((None, "2")), format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data["score"])
        self.submission.refresh_from_db()
        self.assertIsNone(self.submission.total_score)
        self.assertEqual(self.submission.grading_status, "pending")
        self.assertEqual(response.data["criterion_results"][0]["feedback"], "Reviewed Definition.")

    def test_all_questions_need_scores_before_assignment_total_is_complete(self):
        QuestionPart.objects.create(
            assignment=self.assignment, part_key="Q2", text="Second question", max_marks=1
        )
        response = self.client.patch(self.url, self.review_payload(), format="json")
        self.assertEqual(response.status_code, 200)
        self.submission.refresh_from_db()
        self.assertIsNone(self.submission.total_score)

    def test_manual_review_rejects_invalid_criteria_and_totals_without_writes(self):
        payloads = []
        for score in ("-1", "2.01", "1.001"):
            payloads.append(self.review_payload((score, "2")))
        missing = self.review_payload()
        missing["criterion_results"].pop()
        payloads.append(missing)
        duplicate = self.review_payload()
        duplicate["criterion_results"][1]["criterion_id"] = self.criteria[0].pk
        payloads.append(duplicate)
        foreign = self.review_payload()
        foreign["criterion_results"][0]["criterion_id"] = 99999
        payloads.append(foreign)
        total = self.review_payload()
        total["score"] = "5"
        payloads.append(total)
        for payload in payloads:
            with self.subTest(payload=payload):
                self.assertEqual(
                    self.client.patch(self.url, payload, format="json").status_code, 400
                )
                self.assertFalse(GradingResult.objects.exists())

    def test_teacher_scoping_and_active_grading_block_manual_writes(self):
        other = User.objects.create_user(
            email="other-criteria@example.com", password="test-password"
        )
        self.client.force_authenticate(other)
        self.assertEqual(
            self.client.patch(self.url, self.review_payload(), format="json").status_code, 404
        )
        self.client.force_authenticate(self.teacher)
        self.submission.grading_status = "grading"
        self.submission.save()
        self.assertEqual(
            self.client.patch(self.url, self.review_payload(), format="json").status_code, 409
        )
        self.assertFalse(GradingResult.objects.exists())

    @patch("ai.operations.grade_question_part")
    def test_invalid_ai_breakdowns_do_not_replace_existing_results(self, grade):
        existing = GradingResult.objects.create(
            submission=self.submission,
            question_part=self.question,
            score=1,
            feedback="Keep existing feedback.",
            max_score=5,
        )
        SubmissionAnswerPart.objects.create(
            submission=self.submission, question_part=self.question, answer_text="Saved work"
        )
        endpoint = reverse("submission-grade", args=[self.submission.pk])
        options = {"regrade": True}
        for mode in ("missing", "duplicate", "foreign", "over-max", "too-precise"):
            output = self.grade()
            if mode == "missing":
                output.criteria.pop()
            elif mode == "duplicate":
                output.criteria[1].criterion_id = output.criteria[0].criterion_id
            elif mode == "foreign":
                output.criteria[0].criterion_id = 99999
            elif mode == "over-max":
                output.criteria[0].score = 3
            else:
                output.criteria[0].score = 1.001
            grade.return_value = output
            with self.mapping():
                response = self.confirm_replacement(endpoint, options)
            self.assertEqual(response.status_code, 202, response.data)
            self.drain_jobs()
            self.assertEqual(AIJob.objects.get(id=response.data["id"]).state, "failed")
            existing.refresh_from_db()
            self.assertEqual(existing.score, Decimal("1"))
            self.assertEqual(existing.feedback, "Keep existing feedback.")
            self.assertEqual(existing.criterion_results, [])

    @patch("ai.operations.grade_question_part")
    def test_missing_answer_has_zero_and_feedback_for_every_criterion(self, grade):
        with self.mapping():
            self.ai_outputs["answer_mapping"]["answers"][0].update(
                extracted_answer_text="", extraction_status="blank"
            )
            self.run_submission_job(self.submission)
        result = GradingResult.objects.get(submission=self.submission)
        self.assertEqual(len(result.criterion_results), 2)
        for row in result.criterion_results:
            self.assertEqual(row["score"], "0")
            self.assertIn("No answer", row["feedback"])
        grade.assert_not_called()

    @patch("ai.operations.grade_question_part")
    def test_mapping_preserves_student_errors_through_grading(self, grade):
        source = "teh sum is 2 + 2 = 5\n-0.25 kg = 25 g"
        self.submission.raw_response_text = source
        self.submission.save()
        grade.return_value = self.grade()
        with self.mapping():
            self.run_submission_job(self.submission)
        prompt = self.ai_provider.call_args.kwargs["system_prompt"]
        self.assertIn("Preserve every student error exactly as written", prompt)
        self.assertIn("spelling, grammar", prompt)
        self.assertIn("Do not solve, correct or summarize", prompt)
        self.assertIn("calculation errors", prompt)
        self.assertEqual(
            SubmissionAnswerPart.objects.get(submission=self.submission).answer_text, source
        )
        self.assertEqual(grade.call_args.args[3], source)

    @patch("ai.operations.grade_question_part")
    def test_partial_work_reaches_grader_and_review_flags_clear_independently(self, grade):
        grade.return_value = self.grade()
        grade.return_value.needs_review = True
        with self.mapping():
            self.ai_outputs["answer_mapping"]["answers"][0].update(
                extracted_answer_text="Value\n42\nx=8",
                extraction_status="partial",
                extraction_issue="Cannot read the final exponent on page 2.",
            )
            self.run_submission_job(self.submission)
        self.assertEqual(grade.call_args.args[3], "Value\n42\nx=8")
        response = self.client.get(self.review_url)
        self.assertTrue(response.data["grading_results"][0]["needs_review"])
        self.assertEqual(response.data["answer_parts"][0]["extraction_status"], "partial")
        self.assertEqual(
            self.client.post(reverse("submission-finalize", args=[self.submission.pk])).status_code,
            400,
        )
        payload = self.review_payload()
        payload["needs_review"] = False
        self.assertEqual(self.client.patch(self.url, payload, format="json").status_code, 200)
        saved = self.client.get(self.review_url).data
        self.assertFalse(saved["grading_results"][0]["needs_review"])
        self.assertIn("exponent", saved["answer_parts"][0]["extraction_issue"])
        self.assertEqual(
            self.client.post(reverse("submission-finalize", args=[self.submission.pk])).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                reverse("assignment-export-csv", args=[self.assignment.id])
            ).status_code,
            200,
        )

    @patch("ai.operations.grade_question_part")
    def test_unreadable_work_keeps_extraction_reason_with_existing_zero_policy(self, grade):
        with self.mapping():
            self.ai_outputs["answer_mapping"]["answers"][0].update(
                extracted_answer_text="",
                extraction_status="unreadable",
                extraction_issue="Page 1 contains only a diagram.",
            )
            self.run_submission_job(self.submission)
        item = self.client.get(self.review_url).data["answer_parts"][0]
        self.assertEqual(item["extraction_status"], "unreadable")
        self.assertIn("diagram", item["extraction_issue"])
        self.assertEqual(GradingResult.objects.get().score, 0)
        self.assertFalse(GradingResult.objects.get().needs_review)
        grade.assert_not_called()

    @patch("ai.operations.grade_question_part")
    def test_invalid_mapping_rejected_before_scoring(self, grade):
        for kind in (
            "missing",
            "duplicate",
            "foreign",
            "missing_text",
            "inconsistent",
            "missing_reason",
        ):
            with self.subTest(kind=kind), self.mapping():
                rows = self.ai_outputs["answer_mapping"]["answers"]
                if kind == "missing":
                    rows.clear()
                elif kind == "duplicate":
                    rows.append(rows[0].copy())
                elif kind == "foreign":
                    rows[0]["part_key"] = "unknown"
                elif kind == "missing_text":
                    del rows[0]["extracted_answer_text"]
                elif kind == "inconsistent":
                    rows[0]["extraction_status"] = "blank"
                else:
                    rows[0]["extraction_status"] = "partial"
                job = self.run_submission_job(self.submission)
                self.assertEqual(job.state, "failed")
                self.assertFalse(GradingResult.objects.exists())
                grade.assert_not_called()

    @patch("ai.operations.grade_question_part")
    def test_edit_replaces_answer_and_requires_current_version(self, grade):
        grade.return_value = self.grade()
        with self.mapping():
            self.run_submission_job(self.submission)
        mapped = self.client.get(self.review_url).data["answer_parts"][0]
        route = reverse("mapped-answer-edit", args=[self.submission.id, self.question.pk])
        payload = {"updated_at": mapped["updated_at"], "answer_text": "Working\n42"}
        response = self.client.patch(route, payload, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["answer_text"], "Working\n42")
        self.assertNotIn("extracted_answer_text", response.data)
        self.assertNotIn("teacher_correction", response.data)
        listing = reverse("submission-list", args=[self.assignment.pk])
        result = self.client.get(self.review_url).data["grading_results"][0]
        self.assertEqual(result["stale_reasons"], ["Answer changed"])
        self.assertEqual(result["score"], "3.50")
        self.assertFalse(result["needs_review"])
        self.assertEqual(self.client.get(listing).data[0]["stale_count"], 1)
        self.assertEqual(self.client.patch(route, payload, format="json").status_code, 409)
        self.assertEqual(grade.call_count, 1)
        self.assertEqual(AIJob.objects.count(), 1)
        endpoint = reverse("submission-grade", args=[self.submission.pk])
        options = {
            "regrade": True,
            "question_part_id": self.question.pk,
            "answer_updated_at": mapped["updated_at"],
        }
        self.assertEqual(self.client.post(endpoint, options, format="json").status_code, 400)
        options["answer_updated_at"] = response.data["updated_at"]
        self.ai_provider.reset_mock()
        grade.return_value = self.grade((2, 3))
        queued = self.confirm_replacement(endpoint, options)
        self.assertEqual(queued.status_code, 202, queued.data)
        job = AIJob.objects.get(pk=queued.data["id"])
        self.assertEqual(
            list(job.steps.values_list("key", flat=True)), [f"grade:{self.question.pk}"]
        )
        self.assertEqual(
            self.client.patch(
                route,
                {"updated_at": response.data["updated_at"], "answer_text": "Late edit"},
                format="json",
            ).status_code,
            400,
        )
        self.drain_jobs()
        self.ai_provider.assert_not_called()
        self.assertEqual(grade.call_count, 2)
        self.assertEqual(grade.call_args.args[3], "Working\n42")
        saved = self.client.get(self.review_url).data["answer_parts"][0]
        self.assertEqual(saved, response.data)
        self.assertEqual(self.client.get(listing).data[0]["stale_count"], 0)
        self.assertEqual(GradingResult.objects.get().score, Decimal("5.00"))

    @patch("ai.operations.grade_question_part")
    def test_clearing_mapped_work_stays_empty_across_whole_regrade(self, grade):
        grade.return_value = self.grade()
        with self.mapping():
            self.run_submission_job(self.submission)
        mapped = self.client.get(self.review_url).data["answer_parts"][0]
        route = reverse("mapped-answer-edit", args=[self.submission.pk, self.question.pk])
        edited = self.client.patch(
            route, {"answer_text": "", "updated_at": mapped["updated_at"]}, format="json"
        )
        self.assertEqual(edited.status_code, 200, edited.data)
        self.ai_provider.reset_mock()
        grade.reset_mock()
        self.run_submission_job(self.submission, regrade=True)
        grade.assert_not_called()
        self.ai_provider.assert_not_called()
        self.assertEqual(
            self.client.get(self.review_url).data["answer_parts"][0]["answer_text"], ""
        )
        self.assertEqual(GradingResult.objects.get().score, 0)

    def test_legacy_aggregate_is_not_fabricated_into_criterion_marks(self):
        GradingResult.objects.create(
            submission=self.submission,
            question_part=self.question,
            score=4,
            max_score=5,
        )
        response = self.client.get(self.review_url)
        self.assertEqual(response.data["grading_results"][0]["score"], "4.00")
        self.assertEqual(response.data["grading_results"][0]["criterion_results"], [])
        self.assertEqual(len(response.data["questions"][0]["criteria"]), 2)

    @patch("ai.operations.grade_question_part")
    def test_explicit_regrading_replaces_teacher_marks(self, grade):
        grade.return_value = self.grade()
        with self.mapping():
            self.run_submission_job(self.submission, regrade=True)
        response = self.client.patch(self.url, self.review_payload(("0", "2.5")), format="json")
        self.assertEqual(response.status_code, 200)
        grade.return_value = self.grade((2, 3))
        with self.mapping():
            self.run_submission_job(self.submission, regrade=True)
        result = GradingResult.objects.get(submission=self.submission)
        self.assertEqual(result.score, Decimal("5"))
        self.assertEqual(Decimal(result.criterion_results[0]["score"]), 2)
        self.assertNotEqual(result.criterion_results[0]["feedback"], "Reviewed Definition.")

    @patch("ai.operations.grade_question_part")
    def test_clearing_a_criterion_does_not_export_ai_score_as_final_total(self, grade):
        grade.return_value = self.grade()
        with self.mapping():
            self.run_submission_job(self.submission, regrade=True)
        response = self.client.patch(self.url, self.review_payload((None, "2")), format="json")
        self.assertEqual(response.status_code, 200)
        self.submission.refresh_from_db()
        self.assertIsNone(self.submission.total_score)
        exported = self.client.get(reverse("assignment-export-csv", args=[self.assignment.pk]))
        row = next(csv.DictReader(io.StringIO(exported.content.decode())))
        self.assertEqual(row["total_score"], "")
        self.assertEqual(row["Q1_score"], "")
