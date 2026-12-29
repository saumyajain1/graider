from django.test import TestCase
from rest_framework.test import APIClient

from apps.ai_jobs.tests.test_admission import JobFixtures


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
