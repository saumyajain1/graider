import csv
from io import BytesIO
from unittest.mock import patch

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from reportlab.pdfgen import canvas
from rest_framework.exceptions import ValidationError
from rest_framework.test import APITestCase

from apps.accounts.models import User
from apps.ai_jobs.models import AIJob
from apps.ai_jobs.snapshots import capture_inputs
from apps.assignments.models import Assignment
from apps.grading.models import StudentSubmission, SubmissionImport

PRIVATE_TEST_STORAGE = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}


def pdf_with_pages(count):
    buffer = BytesIO()
    document = canvas.Canvas(buffer)
    for page in range(count):
        document.drawString(100, 750, f"Page {page + 1}")
        document.showPage()
    document.save()
    return buffer.getvalue()


@override_settings(STORAGES=PRIVATE_TEST_STORAGE)
class PrivateUploadTests(APITestCase):
    def setUp(self):
        self.teacher = User.objects.create_user(
            email="owner@example.com", full_name="Owner", password="StrongPass123!"
        )
        self.other = User.objects.create_user(
            email="stranger@example.com", full_name="Stranger", password="StrongPass123!"
        )
        self.client.force_authenticate(self.teacher)

    def make_assignment(self):
        return Assignment.objects.create(
            teacher=self.teacher, title="Biology", raw_assignment_text="Explain osmosis."
        )

    def test_assignment_file_keeps_original_name_and_requires_owner(self):
        response = self.client.post(
            reverse("assignment-list"),
            {
                "title": "Biology",
                "source_file": SimpleUploadedFile("my questions.txt", b"Explain osmosis."),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        assignment = Assignment.objects.get(pk=response.data["id"])
        self.assertEqual(response.data["source_filename"], "my questions.txt")
        self.assertTrue(default_storage.exists(assignment.source_file.name))
        url = response.data["source_file_url"]
        self.assertEqual(b"".join(self.client.get(url).streaming_content), b"Explain osmosis.")
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self.client.get(f"/media/{assignment.source_file.name}").status_code, 404)

    def test_replacing_assignment_file_removes_old_object_after_commit(self):
        response = self.client.post(
            reverse("assignment-list"),
            {"title": "Biology", "source_file": SimpleUploadedFile("first.txt", b"First question")},
            format="multipart",
        )
        assignment = Assignment.objects.get(pk=response.data["id"])
        old_name = assignment.source_file.name
        with self.captureOnCommitCallbacks(execute=True):
            updated = self.client.patch(
                reverse("assignment-detail", args=[assignment.id]),
                {"source_file": SimpleUploadedFile("second.txt", b"Second question")},
                format="multipart",
            )
        self.assertEqual(updated.status_code, 200)
        assignment.refresh_from_db()
        self.assertFalse(default_storage.exists(old_name))
        self.assertTrue(default_storage.exists(assignment.source_file.name))
        self.assertEqual(updated.data["source_filename"], "second.txt")

    def test_deleting_assignment_removes_all_originals_after_commit(self):
        assignment = self.make_assignment()
        upload = self.client.post(
            reverse("submission-list", args=[assignment.id]),
            {"student_name": "Alex", "response_file": SimpleUploadedFile("alex.txt", b"Answer")},
            format="multipart",
        )
        submission_name = StudentSubmission.objects.get(pk=upload.data["id"]).response_file.name
        self.assertTrue(default_storage.exists(submission_name))
        with self.captureOnCommitCallbacks(execute=True):
            deleted = self.client.delete(reverse("assignment-detail", args=[assignment.id]))
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(default_storage.exists(submission_name))

    def test_submission_and_csv_originals_are_private_and_retrievable(self):
        assignment = self.make_assignment()
        submission_response = self.client.post(
            reverse("submission-list", args=[assignment.id]),
            {
                "student_name": "Alex",
                "response_file": SimpleUploadedFile("alex.txt", b"Water moves."),
            },
            format="multipart",
        )
        self.assertEqual(submission_response.status_code, 201)
        submission = StudentSubmission.objects.get()
        self.assertTrue(default_storage.exists(submission.response_file.name))
        self.assertEqual(submission_response.data["response_filename"], "alex.txt")
        response_url = submission_response.data["response_file_url"]
        self.assertEqual(b"".join(self.client.get(response_url).streaming_content), b"Water moves.")

        csv_response = self.client.post(
            reverse("submission-import-csv", args=[assignment.id]),
            {
                "file": SimpleUploadedFile(
                    "class list.csv", b"student_name,response_text\nBob,Answer two\n"
                )
            },
            format="multipart",
        )
        self.assertEqual(csv_response.status_code, 201)
        csv_import = SubmissionImport.objects.get()
        self.assertEqual(csv_import.original_filename, "class list.csv")
        self.assertTrue(default_storage.exists(csv_import.source_file.name))
        imports = self.client.get(reverse("submission-import-list", args=[assignment.id])).data
        self.assertEqual(imports[0]["row_count"], 1)
        csv_url = imports[0]["source_file_url"]
        self.assertIn(b"Bob,Answer two", b"".join(self.client.get(csv_url).streaming_content))

        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.get(response_url).status_code, 404)
        self.assertEqual(self.client.get(csv_url).status_code, 404)
        self.assertEqual(
            self.client.get(reverse("submission-import-list", args=[assignment.id])).status_code,
            404,
        )

    @override_settings(
        GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES=8, GRAIDER_MAX_SUBMISSION_UPLOAD_BYTES=12
    )
    def test_independent_upload_limits_on_all_entry_points(self):
        assignment = self.make_assignment()
        limits = self.client.get(reverse("upload-limits"))
        self.assertEqual(limits.data, {"assignment_bytes": 8, "submission_bytes": 12})
        for method, route, extra, field, limit, success in [
            ("post", "assignment-list", {"title": "Quiz"}, "source_file", 8, 201),
            ("post", "assignment-source-preview", {}, "source_file", 8, 200),
            ("patch", "assignment-detail", {}, "source_file", 8, 200),
            ("post", "submission-list", {"student_name": "Alex"}, "response_file", 12, 201),
        ]:
            url = reverse(route, args=[] if route == "assignment-list" else [assignment.pk])
            for size in (limit, limit + 1):
                with (
                    self.subTest(route=route, size=size),
                    patch.object(default_storage, "save", wraps=default_storage.save) as save,
                ):
                    response = getattr(self.client, method)(
                        url,
                        {**extra, field: SimpleUploadedFile("test.txt", b"a" * size)},
                        format="multipart",
                    )
                    self.assertEqual(response.status_code, success if size == limit else 413)
                    if size > limit or route == "assignment-source-preview":
                        save.assert_not_called()
        self.assertFalse(AIJob.objects.exists())

    @patch("pypdf._page.PageObject.extract_text", side_effect=AssertionError("No local extraction"))
    def test_assignment_pdf_preview_and_replacement_skip_text_extraction(self, extract):
        assignment = self.make_assignment()
        for route, method in [
            ("assignment-source-preview", "post"),
            ("assignment-detail", "patch"),
        ]:
            response = getattr(self.client, method)(
                reverse(route, args=[assignment.id]),
                {
                    "source_file": SimpleUploadedFile("quiz.pdf", pdf_with_pages(1)),
                    "source_text_mode": "file",
                },
                format="multipart",
            )
            self.assertEqual(response.status_code, 200)
        extract.assert_not_called()
        self.assertTrue(response.data["uses_pdf"])
        self.assertFalse(response.data["raw_assignment_text"])
        self.assertFalse(AIJob.objects.exists())

    def test_original_pdfs_pass_through_storage_without_local_text_when_enabled(self):
        data = pdf_with_pages(1)
        with override_settings(
            GRAIDER_ASSIGNMENT_PDF_ENABLED=True, GRAIDER_SUBMISSION_PDF_ENABLED=True
        ):
            response = self.client.post(
                reverse("assignment-list"),
                {"title": "Quiz", "source_file": SimpleUploadedFile("quiz.pdf", data)},
                format="multipart",
            )
            self.assertEqual(response.status_code, 201)
            assignment = Assignment.objects.get()
            self.assertEqual(assignment.raw_assignment_text, "")
            self.assertEqual(assignment.source_file.read(), data)
            response = self.client.post(
                reverse("submission-list", args=[assignment.id]),
                {"student_name": "Alex", "response_file": SimpleUploadedFile("work.pdf", data)},
                format="multipart",
            )
            self.assertEqual(response.status_code, 201)
            submission = StudentSubmission.objects.get()
            self.assertEqual(submission.raw_response_text, "")
            self.assertEqual(submission.response_file.read(), data)

    @override_settings(GRAIDER_MAX_ASSIGNMENT_UPLOAD_BYTES=10)
    def test_oversized_assignment_file_returns_413_without_storage(self):
        response = self.client.post(
            reverse("assignment-list"),
            {"title": "Too big", "source_file": SimpleUploadedFile("large.txt", b"a" * 11)},
            format="multipart",
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(Assignment.objects.count(), 0)

    def test_scan_without_text_requires_an_explicit_pdf_request(self):
        buffer = BytesIO()
        document = canvas.Canvas(buffer)
        document.rect(100, 500, 100, 100)
        document.showPage()
        document.save()
        response = self.client.post(
            reverse("assignment-list"),
            {"title": "Scan", "source_file": SimpleUploadedFile("scan.pdf", buffer.getvalue())},
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        assignment = Assignment.objects.get()
        self.assertFalse(assignment.raw_assignment_text)
        self.assertEqual(assignment.source_file.read(), buffer.getvalue())
        response = self.client.post(
            reverse("submission-list", args=[assignment.pk]),
            {
                "student_name": "Alex",
                "response_file": SimpleUploadedFile("scan.pdf", buffer.getvalue()),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 201)
        self.assertFalse(StudentSubmission.objects.get().raw_response_text)
        with self.assertRaisesMessage(ValidationError, "Choose Extract from PDF"):
            capture_inputs(assignment, "questions", {})
        job_input = capture_inputs(assignment, "questions", {"use_pdf": True})
        self.assertEqual(job_input["pdf_key"], assignment.source_file.name)

    @override_settings(GRAIDER_MAX_PDF_PAGES=1)
    def test_pdf_page_limit_returns_413(self):
        response = self.client.post(
            reverse("assignment-list"),
            {
                "title": "Too many pages",
                "source_file": SimpleUploadedFile("pages.pdf", pdf_with_pages(2)),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(Assignment.objects.count(), 0)

    @patch("apps.assignments.services.PdfReader", side_effect=ValueError("internal parser detail"))
    def test_pdf_parser_failure_is_safe_for_assignment_and_submission(self, reader):
        assignment = self.make_assignment()
        requests = (
            (reverse("assignment-list"), "source_file", {"title": "Broken PDF"}),
            (
                reverse("submission-list", args=[assignment.id]),
                "response_file",
                {"student_name": "Alex"},
            ),
        )
        for url, field, data in requests:
            with (
                self.subTest(url=url),
                self.assertLogs("apps.assignments.services", level="ERROR"),
                patch.object(default_storage, "save") as save,
            ):
                response = self.client.post(
                    url,
                    {**data, field: SimpleUploadedFile("broken.pdf", b"invalid")},
                    format="multipart",
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn("PDF text could not be read", str(response.data))
                self.assertNotIn("internal parser detail", str(response.data))
                save.assert_not_called()
        self.assertEqual(Assignment.objects.count(), 1)
        self.assertFalse(StudentSubmission.objects.exists())

    def test_csv_parser_errors_in_header_or_rows_are_safe_and_not_stored(self):
        assignment = self.make_assignment()
        oversized_field = b"a" * (csv.field_size_limit() + 1)
        for content in (
            oversized_field + b"\n",
            b"student_name,response_text\nAlex," + oversized_field + b"\n",
        ):
            with (
                self.subTest(content_length=len(content)),
                self.assertLogs("apps.grading.services.submission_io", level="ERROR"),
                patch.object(default_storage, "save") as save,
            ):
                response = self.client.post(
                    reverse("submission-import-csv", args=[assignment.id]),
                    {"file": SimpleUploadedFile("broken.csv", content)},
                    format="multipart",
                )
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.data["detail"],
                    "CSV could not be read. Check its format and try again.",
                )
                save.assert_not_called()
        self.assertFalse(SubmissionImport.objects.exists())
        self.assertFalse(StudentSubmission.objects.exists())

    @override_settings(GRAIDER_MAX_ASSIGNMENT_CHARS=5)
    def test_assignment_text_limit_returns_413(self):
        response = self.client.post(
            reverse("assignment-list"),
            {"title": "Too long", "raw_assignment_text": "123456"},
            format="json",
        )
        self.assertEqual(response.status_code, 413)

    @override_settings(GRAIDER_MAX_RESPONSE_CHARS=5)
    def test_locally_extracted_submission_pdf_text_limit_returns_413(self):
        assignment = self.make_assignment()
        response = self.client.post(
            reverse("submission-list", args=[assignment.pk]),
            {
                "student_name": "Alex",
                "response_file": SimpleUploadedFile("long.pdf", pdf_with_pages(1)),
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 413)
        self.assertFalse(StudentSubmission.objects.exists())

    @override_settings(GRAIDER_MAX_RESPONSE_CHARS=5)
    def test_submission_text_limit_returns_413(self):
        assignment = self.make_assignment()
        response = self.client.post(
            reverse("submission-list", args=[assignment.id]),
            {"student_name": "Alex", "raw_response_text": "123456"},
            format="json",
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(StudentSubmission.objects.count(), 0)

    @override_settings(GRAIDER_MAX_CSV_BYTES=20)
    def test_csv_byte_limit_returns_413(self):
        assignment = self.make_assignment()
        response = self.client.post(
            reverse("submission-import-csv", args=[assignment.id]),
            {
                "file": SimpleUploadedFile(
                    "roster.csv", b"student_name,response_text\nAlex,Answer\n"
                )
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(SubmissionImport.objects.count(), 0)

    @override_settings(GRAIDER_MAX_CSV_ROWS=1)
    def test_csv_row_limit_returns_413(self):
        assignment = self.make_assignment()
        response = self.client.post(
            reverse("submission-import-csv", args=[assignment.id]),
            {
                "file": SimpleUploadedFile(
                    "roster.csv", b"student_name,response_text\nA,One\nB,Two\n"
                )
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(StudentSubmission.objects.count(), 0)

    @override_settings(GRAIDER_MAX_SUBMISSIONS_PER_ASSIGNMENT=1)
    def test_submission_count_limit_returns_413_and_cleans_object(self):
        assignment = self.make_assignment()
        StudentSubmission.objects.create(assignment=assignment, student_name="Existing")
        prefix = f"submissions/{self.teacher.id}/{assignment.id}"
        before = (
            set(default_storage.listdir(prefix)[1]) if default_storage.exists(prefix) else set()
        )
        response = self.client.post(
            reverse("submission-list", args=[assignment.id]),
            {"student_name": "New", "response_file": SimpleUploadedFile("new.txt", b"Answer")},
            format="multipart",
        )
        self.assertEqual(response.status_code, 413)
        self.assertEqual(StudentSubmission.objects.count(), 1)
        self.assertEqual(set(default_storage.listdir(prefix)[1]), before)

    def test_csv_database_failure_cleans_uploaded_object(self):
        assignment = self.make_assignment()
        prefix = f"imports/{self.teacher.id}/{assignment.id}"
        before = (
            set(default_storage.listdir(prefix)[1]) if default_storage.exists(prefix) else set()
        )
        with patch.object(
            StudentSubmission.objects, "bulk_create", side_effect=RuntimeError("DB failure")
        ):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("submission-import-csv", args=[assignment.id]),
                    {
                        "file": SimpleUploadedFile(
                            "roster.csv", b"student_name,response_text\nA,One\n"
                        )
                    },
                    format="multipart",
                )
        self.assertEqual(SubmissionImport.objects.count(), 0)
        self.assertEqual(set(default_storage.listdir(prefix)[1]), before)

    def test_storage_failure_cleans_partially_written_object(self):
        original_save = default_storage.save
        saved_names = []

        def fail_after_save(name, content, **kwargs):
            saved_names.append(original_save(name, content, **kwargs))
            raise RuntimeError("Storage response failed")

        with patch.object(default_storage, "save", side_effect=fail_after_save):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    reverse("assignment-list"),
                    {
                        "title": "Biology",
                        "source_file": SimpleUploadedFile("test.txt", b"Question"),
                    },
                    format="multipart",
                )
        self.assertEqual(Assignment.objects.count(), 0)
        self.assertEqual(len(saved_names), 1)
        self.assertFalse(default_storage.exists(saved_names[0]))

    def test_private_storage_uses_short_lived_signed_redirect(self):
        assignment = self.make_assignment()
        assignment.source_file = "assignments/example.txt"
        assignment.source_original_filename = "original.txt"
        assignment.save()
        storage_settings = {
            **PRIVATE_TEST_STORAGE,
            "default": {
                "BACKEND": "storages.backends.s3.S3Storage",
                "OPTIONS": {
                    "access_key": "test",
                    "secret_key": "test",
                    "bucket_name": "uploads",
                    "endpoint_url": "https://example.invalid",
                    "region_name": "us-east-2",
                    "addressing_style": "path",
                    "signature_version": "s3v4",
                    "querystring_auth": True,
                    "querystring_expire": 60,
                },
            },
        }
        with override_settings(STORAGES=storage_settings):
            with patch(
                "storages.backends.s3.S3Storage.url", return_value="https://signed.example/file"
            ) as url_mock:
                response = self.client.get(reverse("assignment-source-file", args=[assignment.id]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "https://signed.example/file")
        self.assertEqual(url_mock.call_args.args[0], "assignments/example.txt")
        self.assertIn(
            "attachment", url_mock.call_args.kwargs["parameters"]["ResponseContentDisposition"]
        )
