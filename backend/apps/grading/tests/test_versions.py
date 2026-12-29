from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.db import connection, connections
from django.test import TestCase, TransactionTestCase, skipUnlessDBFeature
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from apps.ai_jobs.tests.test_admission import JobFixtures
from apps.grading.models import ReferenceAnswer


class VersionTests(JobFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.url = f"/api/submissions/{self.submission.pk}/grades/{self.question.pk}"

    def test_create_only_version_and_feedback_patch(self):
        def save(**data):
            return self.client.patch(self.url, data, format="json")

        self.assertEqual(save(score="1").status_code, 400)
        rows = [
            {"criterion_id": c.pk, "score": "0", "feedback": "Good"}
            for c in self.question.rubric_criteria.all()
        ]
        first = save(grade_updated_at=None, criterion_results=rows)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(save(grade_updated_at=None, criterion_results=rows).status_code, 409)
        changed = save(grade_updated_at=first.data["updated_at"], feedback="Updated")
        self.assertEqual(changed.data["score"], "0.00")
        self.assertEqual(
            save(grade_updated_at=first.data["updated_at"], feedback="Lost").status_code, 409
        )
        self.assertEqual(self.submission.grading_results.get().feedback, "Updated")

    def test_composite_target_must_be_scored_and_owned(self):
        url = self.url.rsplit("/", 1)[0] + f"/{self.context.pk}"
        self.assertEqual(self.client.patch(url, {}, format="json").status_code, 404)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.patch(self.url, {}, format="json").status_code, 404)

    def test_summary_and_review_query_counts_do_not_scale_with_class_size(self):
        paths = [
            "/api/assignments",
            f"/api/assignments/{self.assignment.pk}",
            f"/api/assignments/{self.assignment.pk}/submissions",
            f"/api/submissions/{self.submission.pk}",
        ]

        def counts():
            result = []
            for path in paths:
                with CaptureQueriesContext(connection) as queries:
                    response = self.client.get(path)
                self.assertEqual(response.status_code, 200)
                result.append(len(queries))
            return result

        initial = counts()
        for index in range(9):
            self.make_submission(f"Student {index}")
            self.make_question(f"Extra {index}")
        self.assertEqual(counts(), initial)
        self.assertLessEqual(max(initial), 7)

    def test_legacy_body_targets_cannot_redirect_writes(self):
        url = f"/api/questions/{self.question.pk}/reference-answer"
        data = {"answer_text": "changed", "question_part_id": self.context.pk}
        self.assertEqual(self.client.put(url, data, format="json").status_code, 400)
        self.assertEqual(self.question.reference_answer.answer_text, "4")
        data = {
            "grade_updated_at": None,
            "criterion_results": [
                {"criterion_id": row.pk, "score": "1", "max_points": "100"}
                for row in self.question.rubric_criteria.all()
            ],
        }
        self.assertEqual(self.client.patch(self.url, data, format="json").status_code, 400)
        self.assertFalse(self.submission.grading_results.exists())


@skipUnlessDBFeature("has_select_for_update")
class ConcurrentWrites(JobFixtures, TransactionTestCase):
    def race(self, method, url, payload):
        start = Barrier(2, timeout=10)

        def write():
            try:
                client = APIClient()
                client.force_authenticate(self.owner)
                start.wait()
                return getattr(client, method)(url, payload, format="json").status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(write) for _ in range(2)]
            return sorted(f.result(timeout=15) for f in futures)

    def test_concurrent_manual_creation_has_one_winner(self):
        rows = [{"criterion_id": c.pk, "score": "1"} for c in self.question.rubric_criteria.all()]
        url = f"/api/submissions/{self.submission.pk}/grades/{self.question.pk}"
        self.assertEqual(
            self.race("patch", url, {"grade_updated_at": None, "criterion_results": rows}),
            [200, 409],
        )
        self.assertEqual(self.submission.grading_results.get().score, 2)

    def test_concurrent_identical_reference_puts_create_one_version(self):
        answers = ReferenceAnswer.objects.filter(question_part=self.question)
        answers.delete()
        url = f"/api/questions/{self.question.pk}/reference-answer"
        self.assertEqual(self.race("put", url, {"answer_text": "4"}), [200, 200])
        self.assertEqual(answers.get().version, 1)
