"""Execute API test jobs through real recipes with explicitly supplied AI replies."""

from types import SimpleNamespace
from unittest.mock import patch

from common.confirmation import ConfirmationRequired
from django.db import connection

from ..job_management import enqueue_job
from ..models import AIJobCoordinator
from ..scheduler import claim_next, run_claim


class JobExecutionMixin:
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict("os.environ", OPENAI_API_KEY="synthetic-test-key"))
        self.enterContext(self.settings(GRAIDER_AI_JOBS_ENABLED=True))
        self.enterContext(patch("apps.ai_jobs.views.notify_worker", return_value=True))
        AIJobCoordinator.objects.get_or_create(pk=1)
        self.ai_outputs = {}
        self.atomic_depth = len(connection.atomic_blocks)

        def reply(**kwargs):
            # APITestCase itself owns a transaction; execution must not add one.
            self.assertEqual(len(connection.atomic_blocks), self.atomic_depth)
            output = self.ai_outputs[kwargs["operation"]]
            if isinstance(output, Exception):
                raise output
            if callable(output):
                output = output(**kwargs)
            if hasattr(output, "model_dump"):
                output = output.model_dump(mode="json")
            return kwargs["response_format"].model_validate(output)

        self.ai_provider = self.enterContext(
            patch("apps.ai_jobs.usage.RecipeService.parse", side_effect=reply)
        )

    def confirm_replacement(self, url, payload):
        preview = self.client.post(url, payload, format="json")
        self.assertEqual(preview.status_code, 409, preview.data)
        return self.client.post(
            url, payload, format="json", HTTP_X_CONFIRM_IMPACT=preview.data["version"]
        )

    def drain_jobs(self):
        for _ in range(250):
            claim = claim_next()
            if claim is None:
                return
            run_claim(*claim, client=SimpleNamespace())
        self.fail("Test worker did not drain its runnable jobs.")

    def run_submission_job(self, submission, *, regrade=False):
        params = dict(
            owner=submission.assignment.teacher,
            assignment_id=submission.assignment_id,
            submission_id=submission.id,
            operation="grade_submission",
            options={"regrade": regrade},
        )
        try:
            job, _ = enqueue_job(**params)
        except ConfirmationRequired as warning:
            job, _ = enqueue_job(**params, confirmation_version=warning.detail["version"])
        self.drain_jobs()
        job.refresh_from_db()
        return job
