from django.test import SimpleTestCase
from drf_spectacular.generators import EndpointEnumerator, SchemaGenerator

CONTRACT = {
    "/api/auth/options": ["get"],
    "/api/auth/me": ["get", "patch"],
    "/api/auth/register": ["post"],
    "/api/auth/login": ["post"],
    "/api/auth/logout": ["post"],
    "/api/auth/google": ["post"],
    "/api/auth/accounts/disconnect": ["post"],
    "/api/auth/password/change": ["post"],
    "/api/auth/password/reset": ["post"],
    "/api/auth/password/reset/confirm": ["post"],
    "/api/upload-limits": ["get"],
    "/api/assignments": ["get", "post"],
    "/api/assignments/{assignment_id}": ["get", "patch", "delete"],
    "/api/assignments/{assignment_id}/file": ["get"],
    "/api/assignments/{assignment_id}/source-preview": ["post"],
    "/api/assignments/{assignment_id}/questions": ["get", "post"],
    "/api/assignments/{assignment_id}/questions/generate": ["post"],
    "/api/assignments/{assignment_id}/questions/reorder": ["post"],
    "/api/questions/{question_id}": ["patch", "delete"],
    "/api/assignments/{assignment_id}/reference-answers": ["get"],
    "/api/assignments/{assignment_id}/reference-answers/generate": ["post"],
    "/api/questions/{question_id}/reference-answer": ["put"],
    "/api/assignments/{assignment_id}/rubric": ["get"],
    "/api/assignments/{assignment_id}/rubric/generate": ["post"],
    "/api/questions/{question_id}/rubric-criteria": ["post"],
    "/api/rubric-criteria/{criterion_id}": ["patch", "delete"],
    "/api/assignments/{assignment_id}/submissions": ["get", "post"],
    "/api/submissions/{submission_id}": ["get"],
    "/api/submissions/{submission_id}/file": ["get"],
    "/api/assignments/{assignment_id}/submission-imports": ["get", "post"],
    "/api/submission-imports/{import_id}/file": ["get"],
    "/api/assignments/{assignment_id}/submissions/grade": ["post"],
    "/api/submissions/{submission_id}/grade": ["post"],
    "/api/submissions/{submission_id}/answers/{question_id}": ["patch"],
    "/api/submissions/{submission_id}/grades/{question_id}": ["patch"],
    "/api/submissions/{submission_id}/removed-questions/{question_id}": ["delete"],
    "/api/submissions/{submission_id}/finalize": ["post"],
    "/api/submissions/{submission_id}/reopen": ["post"],
    "/api/assignments/{assignment_id}/export.csv": ["get"],
    "/api/ai/jobs": ["get"],
    "/api/ai/jobs/{job_id}": ["get"],
    "/api/ai/jobs/{job_id}/cancel": ["post"],
    "/api/ai/jobs/{job_id}/retry": ["post"],
}


class RouteContractTests(SimpleTestCase):
    def test_methods_match_resolver_and_schema(self):
        expected = {(p, m) for p, methods in CONTRACT.items() for m in methods}
        actual = {
            (p, m.lower())
            for p, _, m, _ in EndpointEnumerator().get_api_endpoints()
            if p not in ("/api/docs/", "/api/schema/")
        }
        self.assertEqual(actual, expected)
        schema = SchemaGenerator().get_schema(request=None, public=True)["paths"]
        self.assertEqual({(p, m) for p, v in schema.items() for m in v}, expected)
        ids = set()
        for path, method in expected:
            op = schema[path][method]
            self.assertTrue(op["summary"] and op["tags"] and op["description"], path)
            ids.add(op["operationId"])
        self.assertEqual(len(ids), 52)

    def test_retired_paths_never_redirect_or_serve_html(self):
        for path in [
            "/api/assignments/",
            "/api/ai/jobs/",
            "/api/auth/profile",
            "/api/submissions/1/grading",
            "/api/assignments/1/grade-all",
            "/api/assignments/questions/1/approve",
            "/api/grading-results/1",
        ]:
            for method in [self.client.get, self.client.post]:
                response = method(path)
                self.assertEqual(response.status_code, 404, path)
                self.assertEqual(response["Content-Type"], "application/json")
