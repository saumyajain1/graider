from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from reportlab.pdfgen import canvas
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.ai_jobs.models import AIJob
from apps.ai_jobs.tests.helpers import JobExecutionMixin

from ..models import Assignment, QuestionPart


def build_pdf(text):
    buffer = BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.drawString(100, 750, text)
    pdf.save()
    buffer.seek(0)
    return buffer.getvalue()


class AssignmentApiTests(JobExecutionMixin, APITestCase):
    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user(
            email="teacher@example.com",
            full_name="Teacher",
            password="StrongPass123!",
        )
        self.other_user = User.objects.create_user(
            email="other@example.com",
            full_name="Other",
            password="StrongPass123!",
        )
        self.client.force_authenticate(self.user)

    def test_assignment_list_is_scoped_to_teacher(self):
        own_assignment = Assignment.objects.create(
            teacher=self.user,
            title="Owned Assignment",
            raw_assignment_text="Question 1",
        )
        Assignment.objects.create(
            teacher=self.other_user,
            title="Hidden Assignment",
            raw_assignment_text="Question 2",
        )

        response = self.client.get(reverse("assignment-list"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]["id"], own_assignment.id)

    def test_other_teacher_cannot_read_or_change_assignment_and_questions(self):
        other_assignment = Assignment.objects.create(
            teacher=self.other_user,
            title="Private Assignment",
            raw_assignment_text="Private question",
        )
        other_question = QuestionPart.objects.create(
            assignment=other_assignment,
            part_key="Q1",
            text="Private question",
            display_order=0,
        )

        for response in (
            self.client.get(reverse("assignment-detail", args=[other_assignment.id])),
            self.client.patch(
                reverse("assignment-detail", args=[other_assignment.id]),
                {"title": "Changed"},
                format="json",
            ),
            self.client.get(reverse("question-list", args=[other_assignment.id])),
            self.client.patch(
                reverse("question-detail", args=[other_question.id]),
                {"text": "Changed"},
                format="json",
            ),
        ):
            self.assertEqual(response.status_code, 404)

        other_assignment.refresh_from_db()
        other_question.refresh_from_db()
        self.assertEqual(other_assignment.title, "Private Assignment")
        self.assertEqual(other_question.text, "Private question")

    def test_create_assignment_from_raw_text(self):
        response = self.client.post(
            reverse("assignment-list"),
            {
                "title": "Midterm Essay",
                "course_name": "English 101",
                "description": "Short-answer and essay questions.",
                "raw_assignment_text": "1. Compare two themes from the novel.",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        assignment = Assignment.objects.get()
        self.assertEqual(assignment.raw_assignment_text, "1. Compare two themes from the novel.")

    def test_create_assignment_from_txt_upload_extracts_text(self):
        upload = SimpleUploadedFile(
            "assignment.txt",
            b"Question 1: Explain osmosis.",
            content_type="text/plain",
        )

        response = self.client.post(
            reverse("assignment-list"),
            {
                "title": "Biology Quiz",
                "source_file": upload,
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 201)
        assignment = Assignment.objects.get()
        self.assertEqual(assignment.raw_assignment_text, "Question 1: Explain osmosis.")

    def test_pdf_upload_preserves_original_for_explicit_extraction(self):
        upload = SimpleUploadedFile(
            "assignment.pdf",
            build_pdf("Question 1: Define opportunity cost."),
            content_type="application/pdf",
        )

        response = self.client.post(
            reverse("assignment-list"),
            {
                "title": "Economics Quiz",
                "source_file": upload,
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 201)
        assignment = Assignment.objects.get()
        self.assertEqual(assignment.raw_assignment_text, "")
        self.assertTrue(response.data["uses_pdf"])
        self.ai_provider.assert_not_called()

    def test_create_assignment_rejects_unsupported_upload(self):
        upload = SimpleUploadedFile(
            "assignment.docx",
            b"Question 1",
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        response = self.client.post(
            reverse("assignment-list"),
            {
                "title": "Unsupported Upload",
                "source_file": upload,
            },
            format="multipart",
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Assignment.objects.count(), 0)
        self.assertIn("source_file", response.data)

    def test_question_create_update_reorder_and_delete(self):
        assignment = Assignment.objects.create(
            teacher=self.user,
            title="History Paper",
            raw_assignment_text="Question 1",
        )
        question_list_url = reverse("question-list", args=[assignment.id])

        first = self.client.post(
            question_list_url,
            {
                "text": "Explain the main cause of the revolution.",
                "max_marks": "5",
            },
            format="json",
        )
        second = self.client.post(
            question_list_url,
            {
                "text": "Name one major outcome.",
                "max_marks": "3",
            },
            format="json",
        )

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)

        update_response = self.client.patch(
            reverse("question-detail", args=[first.data["id"]]),
            {"text": "Explain two causes of the revolution.", "max_marks": "6"},
            format="json",
        )
        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(update_response.data["text"], "Explain two causes of the revolution.")

        reorder_response = self.client.post(
            reverse("question-reorder", args=[assignment.id]),
            {"question_ids": [second.data["id"], first.data["id"]]},
            format="json",
        )
        self.assertEqual(reorder_response.status_code, 200)
        self.assertEqual(reorder_response.data[0]["id"], second.data["id"])

        delete_response = self.client.delete(reverse("question-detail", args=[first.data["id"]]))
        self.assertEqual(delete_response.status_code, 204)
        self.assertEqual(QuestionPart.objects.count(), 1)
        self.assertEqual(QuestionPart.objects.first().source_label, "Q2")

    def test_assignment_delete_removes_teacher_owned_assignment(self):
        assignment = Assignment.objects.create(
            teacher=self.user,
            title="Delete Me",
            raw_assignment_text="Question 1",
        )

        response = self.client.delete(reverse("assignment-detail", args=[assignment.id]))

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Assignment.objects.filter(id=assignment.id).exists())

    def test_complete_and_approve_in_one_save_requires_the_displayed_version(self):
        assignment = Assignment.objects.create(teacher=self.user, title="Quiz")
        question = QuestionPart.objects.create(
            assignment=assignment,
            part_key="Q1",
            text="Solve.",
            created_by_ai=True,
            uncertainty_reason="Missing marks",
        )
        url = reverse("question-detail", args=[question.pk])
        data = {"max_marks": "4", "approve_version": question.updated_at.isoformat()}
        response = self.client.patch(url, data, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["teacher_approved"])
        self.assertEqual(
            self.client.patch(url, {**data, "max_marks": "3"}, format="json").status_code, 409
        )
        question.refresh_from_db()
        self.assertEqual(question.max_marks, 4)

    def test_flagged_context_and_unmarked_questions_need_separate_saved_approvals(self):
        assignment = Assignment.objects.create(
            teacher=self.user, title="Draft", raw_assignment_text="42"
        )
        self.ai_outputs["question_generation"] = {
            "parts": [
                {
                    "part_type": "context",
                    "text": "Use these values:\n42",
                    "parent_key": "A",
                    "uncertainty_reason": "Check the value.",
                },
                {"text": "Explain the result.", "parent_key": "A", "source_label": "1"},
                {"text": "Explain again.", "max_marks": 2.5, "source_label": "2"},
            ]
        }
        response = self.client.post(
            reverse("question-generate", args=[assignment.id]), {}, format="json"
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        self.ai_provider.assert_called_once()
        context, question, clear = assignment.question_parts.all()
        self.assertEqual(context.text, "Use these values:\n42")
        self.assertIsNone(context.max_marks)
        self.assertIsNone(question.max_marks)
        self.assertTrue(question.uncertainty_reason)
        self.assertEqual(str(clear.max_marks), "2.50")
        self.assertFalse(clear.approval_pending)
        self.assertEqual(assignment.workflow_status, "draft")
        approve = reverse("question-detail", args=[question.pk])
        url = reverse("question-detail", args=[question.pk])
        stamp = {"approve_version": question.updated_at.isoformat()}
        self.assertEqual(self.client.patch(approve, stamp, format="json").status_code, 400)
        response = self.client.patch(
            url,
            {
                "text": "Explain the trend.",
                "max_marks": "3",
                "teacher_approved": True,
                "uncertainty_reason": "",
            },
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["teacher_approved"])
        self.assertTrue(response.data["uncertainty_reason"])
        self.assertEqual(self.client.patch(approve, stamp, format="json").status_code, 409)
        self.assertEqual(
            self.client.patch(
                approve, {"approve_version": response.data["updated_at"]}, format="json"
            ).status_code,
            200,
        )
        for endpoint in ["reference-answer-list", "rubric-list", "submission-list"]:
            self.assertEqual(
                self.client.get(reverse(endpoint, args=[assignment.id])).status_code, 400
            )
        refs = reverse("reference-answer-generate", args=[assignment.id])
        self.assertEqual(self.client.post(refs, {}, format="json").status_code, 400)
        context_url = reverse("question-detail", args=[context.pk])
        self.client.force_authenticate(self.other_user)
        context_stamp = {"approve_version": context.updated_at.isoformat()}
        self.assertEqual(
            self.client.patch(context_url, context_stamp, format="json").status_code, 404
        )
        self.client.force_authenticate(self.user)
        self.assertEqual(
            self.client.patch(context_url, context_stamp, format="json").status_code, 200
        )
        self.assertEqual(assignment.workflow_status, "questions_ready")
        self.ai_outputs["reference_answer"] = {"answer_text": "Sample"}
        self.assertEqual(self.client.post(refs, {}, format="json").status_code, 202)
        self.drain_jobs()
        prompt = self.ai_provider.call_args_list[1].kwargs["user_prompt"]
        self.assertIn("Explain the trend.", prompt)
        self.assertIn("Use these values:\n42", prompt)
        response = self.client.patch(url, {"text": "Changed again."}, format="json")
        self.assertFalse(response.data["teacher_approved"])
        self.assertEqual(
            self.client.get(reverse("assignment-detail", args=[assignment.id])).data[
                "approval_pending"
            ],
            True,
        )

    def test_flagged_items_block_grading_and_student_review_even_with_saved_answers(self):
        from apps.grading.models import StudentSubmission

        assignment = Assignment.objects.create(teacher=self.user, title="Exam")
        QuestionPart.objects.create(
            assignment=assignment,
            part_key="Q1",
            text="Compute x.",
            max_marks=2,
            created_by_ai=True,
            uncertainty_reason="Check the exponent.",
        )
        student = StudentSubmission.objects.create(
            assignment=assignment, student_name="Morgan", raw_response_text="42"
        )
        for route in ("submission-detail", "submission-grading"):
            self.assertEqual(self.client.get(reverse(route, args=[student.pk])).status_code, 400)
        for route in ("submission-grade", "submission-finalize"):
            self.assertEqual(
                self.client.post(reverse(route, args=[student.pk]), {}, format="json").status_code,
                400,
            )
        self.assertFalse(AIJob.objects.exists())

    def test_saved_teacher_text_overrides_pdf_and_existing_drafts_need_confirmation(self):
        assignment = Assignment.objects.create(
            teacher=self.user,
            title="Manual",
            raw_assignment_text="Edited\n12",
            source_file="assignments/saved.pdf",
        )
        part = QuestionPart.objects.create(
            assignment=assignment, part_key="Q1", text="Saved draft", max_marks=1
        )
        url = reverse("question-generate", args=[assignment.id])
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 400)
        self.assertEqual(
            self.client.post(
                url, {"replace_existing": True, "use_pdf": True}, format="json"
            ).status_code,
            400,
        )
        self.assertFalse(AIJob.objects.exists())
        self.ai_outputs["question_generation"] = {"parts": [{"text": "New draft", "max_marks": 2}]}
        self.assertEqual(self.confirm_replacement(url, {"replace_existing": True}).status_code, 202)
        self.assertTrue(assignment.question_parts.filter(id=part.pk).exists())
        self.drain_jobs()
        self.assertIsNone(self.ai_provider.call_args.kwargs["pdf_key"])
        self.assertIn("Edited\n12", self.ai_provider.call_args.kwargs["user_prompt"])
        self.assertEqual(assignment.question_parts.get().text, "New draft")

    def test_approval_requires_an_explicit_action_even_with_a_complete_question(self):
        assignment = Assignment.objects.create(teacher=self.user, title="Unclear")
        question = QuestionPart.objects.create(
            assignment=assignment,
            part_key="Q1",
            text="Check 2x",
            max_marks=5,
            uncertainty_reason="The exponent is unclear.",
            created_by_ai=True,
        )
        updated = self.client.patch(
            reverse("question-detail", args=[question.id]), {"text": "Check 2²."}, format="json"
        )
        self.assertFalse(updated.data["teacher_approved"])
        self.assertEqual(
            self.client.get(reverse("reference-answer-list", args=[assignment.id])).status_code, 400
        )
        stamp = {"approve_version": updated.data["updated_at"]}
        self.assertEqual(
            self.client.patch(
                reverse("question-detail", args=[question.pk]), stamp, format="json"
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("reference-answer-list", args=[assignment.id])).status_code, 200
        )

    def test_context_only_extraction_does_not_replace_saved_questions(self):
        assignment = Assignment.objects.create(
            teacher=self.user, title="Old", raw_assignment_text="Extract."
        )
        part = QuestionPart.objects.create(
            assignment=assignment, part_key="Q1", text="Keep this question", max_marks=3
        )
        self.ai_outputs["question_generation"] = {
            "parts": [{"part_type": "context", "text": "Header only"}]
        }
        response = self.confirm_replacement(
            reverse("question-generate", args=[assignment.pk]), {"replace_existing": True}
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        self.ai_provider.assert_called_once()
        self.assertEqual(assignment.question_parts.get().id, part.id)
        self.assertNotEqual(AIJob.objects.get().state, "succeeded")

    def test_text_upload_preserves_number_lines_and_does_not_extract_on_save(self):
        response = self.client.post(
            reverse("assignment-list"),
            {
                "title": "Numbers",
                "source_file": SimpleUploadedFile("quiz.txt", b"Find\n7\n42\nExplain."),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data["raw_assignment_text"], "Find\n7\n42\nExplain.")
        assignment = Assignment.objects.get()
        self.client.patch(
            reverse("assignment-detail", args=[assignment.id]),
            {"raw_assignment_text": "Updated\n5"},
            format="json",
        )
        self.assertFalse(assignment.question_parts.exists())
        self.ai_provider.assert_not_called()

    def test_generate_questions_with_mocked_llm(self):
        assignment = Assignment.objects.create(
            teacher=self.user,
            title="Generated Questions",
            raw_assignment_text="Explain osmosis and give an example.",
        )
        self.ai_outputs["question_generation"] = {
            "parts": [
                {
                    "part_type": "question",
                    "source_label": "1.1",
                    "text": "Explain osmosis.",
                    "max_marks": 5,
                },
                {
                    "part_type": "question",
                    "source_label": "1.2",
                    "text": "Give an example.",
                    "max_marks": 3,
                },
            ]
        }
        response = self.client.post(
            reverse("question-generate", args=[assignment.id]),
            {"replace_existing": True},
            format="json",
        )
        self.assertEqual(response.status_code, 202)
        self.ai_provider.assert_not_called()
        self.assertFalse(assignment.question_parts.exists())
        self.drain_jobs()
        rows = self.client.get(reverse("question-list", args=[assignment.id])).data
        self.assertEqual([row["source_label"] for row in rows], ["1.1", "1.2"])
        self.assertTrue(all(row["created_by_ai"] for row in rows))

    def test_question_generation_surfaces_llm_failures(self):
        from ai.exceptions import LLMGenerationError

        assignment = Assignment.objects.create(
            teacher=self.user, title="Failure", raw_assignment_text="Explain osmosis."
        )
        self.ai_outputs["question_generation"] = LLMGenerationError("Private provider details")
        response = self.client.post(
            reverse("question-generate", args=[assignment.id]),
            {"replace_existing": True},
            format="json",
        )
        self.assertEqual(response.status_code, 202)
        self.drain_jobs()
        job = AIJob.objects.get(id=response.data["id"])
        self.assertEqual(job.state, "failed")
        self.assertEqual(job.error_message, "AI request failed. Please try again.")
        self.assertNotIn("Private", str(self.client.get(f"/api/ai/jobs/{job.id}/").data))
