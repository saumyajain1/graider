from ai.output_schemas import GeneratedReferenceAnswerSchema, MappedAnswer
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase
from rest_framework.exceptions import ValidationError

from ..api.review import MappedAnswerEditSerializer
from ..api.submissions import SubmissionCreateSerializer
from ..services.submission_io import parse_submissions_csv


class MathTests(SimpleTestCase):
    def test_pasted_and_mapped_work(self):
        source = "  $5\n" + r"\(1+1=3"
        pasted = SubmissionCreateSerializer(data={"student_name": "A", "raw_response_text": source})
        self.assertTrue(pasted.is_valid(), pasted.errors)
        self.assertEqual(pasted.validated_data["raw_response_text"], source)
        item = MappedAnswer(
            part_key="q1",
            extracted_answer_text=source,
            extraction_status="readable",
            extraction_issue=None,
            mapping_issue=None,
        )
        self.assertEqual(item.extracted_answer_text, source)
        self.assertIn("delimiter", item.extraction_issue)

    def test_mapping_rejects_controls_unknown_fields_and_invalid_issue_combinations(self):
        valid = dict(
            part_key="Q1",
            extracted_answer_text="5",
            extraction_status="readable",
            extraction_issue=None,
            mapping_issue=None,
        )
        for change in (
            {"extracted_answer_text": "a\x00b"},
            {"mapping_issue": "a\x07b"},
            {"extraction_issue": "a\x00b"},
            {"part_key": "a\x00b"},
            {"mapping_confidence": 0.7},
            {"extraction_status": "partial", "extraction_issue": "   "},
            {
                "extraction_status": "unreadable",
                "extracted_answer_text": "",
                "mapping_issue": "Wrong page",
            },
            {
                "extraction_status": "blank",
                "extracted_answer_text": "",
                "extraction_issue": "Unknown",
            },
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                MappedAnswer.model_validate({**valid, **change})

    def test_generated_reference_preserves_bad_span(self):
        source = r"First \(x\), then \[y"
        answer = GeneratedReferenceAnswerSchema(answer_text=source)
        self.assertIn("delimiter", answer.math_issue)
        self.assertEqual(answer.model_dump(), {"answer_text": source})

    def test_csv_keeps_indentation_and_line_breaks(self):
        source = "   first line\n" + r"\[x=3\]" + "  "
        upload = SimpleUploadedFile(
            "work.csv", f'student_name,response_text\nA,"{source}"'.encode()
        )
        rows = parse_submissions_csv(None, upload)
        self.assertEqual(rows[0].raw_response_text, source)

    def test_teacher_edit(self):
        source = "  $5\n" + r"\(1+1=3\)"
        field = MappedAnswerEditSerializer().fields["answer_text"]
        self.assertEqual(field.run_validation(source), source)
        with self.assertRaisesMessage(ValidationError, "delimiter"):
            field.run_validation(source[:-1])
