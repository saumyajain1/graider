from django.test import TestCase
from rest_framework.test import APIClient

from apps.ai_jobs.tests.test_admission import JobFixtures


class SetupContracts(JobFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.owner)

    def test_dashboard_is_lean_and_detail_explains_blockers(self):
        response = self.client.get("/api/assignments")
        self.assertEqual(response.status_code, 200)
        for field in ("description", "raw_assignment_text", "source_file_url", "readiness"):
            self.assertNotIn(field, response.data[0])
        self.question.reference_answer.delete()
        self.question.rubric_criteria.all().delete()
        ready = self.client.get(f"/api/assignments/{self.assignment.id}").json()["readiness"]
        self.assertFalse(ready["can_grade"])
        self.assertEqual(
            [row["code"] for row in ready["issues"]], ["missing_reference", "missing_rubric"]
        )

    def test_repeat_put_does_not_change_version_or_ownership(self):
        url = f"/api/questions/{self.question.id}/reference-answer"
        body = {"answer_text": "Teacher solution"}
        a = self.client.put(url, body, format="json")
        self.assertEqual(a.status_code, 200)
        self.assertEqual(a.data, self.client.put(url, body, format="json").data)
        self.client.force_authenticate(self.other)
        self.assertEqual(self.client.put(url, body, format="json").status_code, 404)
