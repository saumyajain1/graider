from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.test import TestCase
from rest_framework.test import APIClient

from apps.ai_jobs.tests.test_admission import JobFixtures
from apps.assignments.models import Assignment
from apps.assignments.serializers import AssignmentSerializer, PreferenceConflict


class PreferenceTests(JobFixtures, TestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(self.owner)
        self.url = f"/api/assignments/{self.assignment.pk}"

    def save(self, changes, version=1, **extras):
        return self.client.patch(
            self.url,
            {"grading_preferences": changes, "preferences_version": version, **extras},
            format="json",
        )

    def test_new_assignment_defaults_and_description_are_independent(self):
        response = self.client.post(
            "/api/assignments",
            {"title": "New", "description": "Summary", "raw_assignment_text": "Test"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.data["grading_preferences"],
            {
                "mode": "balanced",
                "grading_instructions": "",
                "feedback_tone": "supportive_professional",
                "feedback_detail": "concise",
                "improvement_suggestions": True,
                "feedback_instructions": "",
                "policies": [],
            },
        )
        self.assertEqual(response.data["preferences_version"], 1)
        self.assertNotIn("grading_preferences", self.client.get("/api/assignments").data[0])
        self.assertIsNot(
            Assignment().grading_preferences["policies"],
            Assignment().grading_preferences["policies"],
        )

    def test_editor_receives_read_only_defaults_after_customizing(self):
        original = self.client.get(self.url).data["grading_preferences"]
        self.save({"mode": "strict"})
        response = self.client.patch(
            self.url, {"grading_defaults": {"mode": "lenient"}}, format="json"
        )
        self.assertEqual(response.data["grading_defaults"], original)
        self.assertEqual(response.data["grading_preferences"]["mode"], "strict")

    def test_merge_normalization_noop_and_conflict(self):
        first = self.save(
            {
                "mode": "strict",
                "policies": ["require_units", "method_credit"],
                "grading_instructions": "  Δ\r\nsteps  ",
            }
        )
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(first.data["preferences_version"], 2)
        again = self.save(
            {"policies": ["method_credit", "require_units"], "grading_instructions": "Δ\nsteps"}, 2
        )
        self.assertEqual(again.data, first.data)
        second = self.save(
            {
                "improvement_suggestions": False,
                "feedback_tone": "direct",
                "feedback_detail": "detailed",
                "feedback_instructions": "  Explain. ",
            },
            2,
        )
        self.assertEqual(second.data["preferences_version"], 3)
        self.assertEqual(self.save({"mode": "lenient"}, 2, title="stale").status_code, 409)
        self.assertEqual(
            self.client.patch(self.url, {"description": "Metadata"}, format="json").status_code, 200
        )
        saved = self.client.get(self.url).json()
        self.assertEqual(saved["title"], self.assignment.title)
        self.assertEqual(
            saved["grading_preferences"],
            {
                **first.data["grading_preferences"],
                "feedback_tone": "direct",
                "feedback_detail": "detailed",
                "feedback_instructions": "Explain.",
                "improvement_suggestions": False,
            },
        )
        self.assertEqual(saved["grading_preferences"]["mode"], "strict")

    def test_strict_validation_and_ownership(self):
        for invalid in (
            None,
            [],
            {"mode": "loose"},
            {"feedback_detail": "all"},
            {"feedback_tone": "wrong"},
            {"feedback_instructions": "a" * 2001},
            {"grading_instructions": "a" * 4001},
            {"grading_instructions": 1},
            {"feedback_instructions": None},
            {"improvement_suggestions": "false"},
            {"improvement_suggestions": 1},
            {"policies": ["unknown"]},
            {"policies": ["require_units", "require_units"]},
            {"policies": "require_units"},
            {"api_key": "x"},
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(self.save(invalid).status_code, 400)
        for version in (None, True, 0, "1"):
            self.assertEqual(self.save({"mode": "strict"}, version).status_code, 400)
        self.assertEqual(
            self.client.patch(
                self.url, {"grading_preferences": {"mode": "strict"}}, format="json"
            ).status_code,
            400,
        )
        self.client.force_authenticate(self.other)
        self.assertEqual(self.save({"mode": "strict"}).status_code, 404)
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.preferences_version, 1)

    def test_interleaved_edits_compare_versions_at_write_time(self):
        stale = AssignmentSerializer(
            self.assignment,
            data={
                "grading_preferences": {"mode": "strict"},
                "preferences_version": 1,
                "title": "stale",
            },
            partial=True,
        )
        metadata = AssignmentSerializer(
            Assignment.objects.get(pk=self.assignment.pk), data={"title": "new title"}, partial=True
        )
        self.assertTrue(stale.is_valid(), stale.errors)
        self.assertTrue(metadata.is_valid(), metadata.errors)
        self.assertEqual(self.save({"mode": "lenient"}).status_code, 200)
        with self.assertRaises(PreferenceConflict):
            stale.save()
        metadata.save()
        saved = self.client.get(self.url).json()
        self.assertEqual(saved["title"], "new title")
        self.assertEqual(saved["grading_preferences"]["mode"], "lenient")
        self.assertEqual(saved["preferences_version"], 2)

    def test_migrated_instructions_keep_exact_v3_text_across_cosmetic_saves(self):
        migration = import_module("apps.assignments.migrations.0002_grading_preferences")
        text = "  π ≈ 3.14\r\n数学  "
        self.assignment.grading_preferences = migration.initial_preferences(text)
        self.assignment.save(update_fields=["grading_preferences"])
        result = self.save({"grading_instructions": "π ≈ 3.14\n数学"})
        self.assertEqual(result.data["grading_preferences"]["grading_instructions"], text)
        self.assertEqual(result.data["preferences_version"], 1)
        result = self.save({"feedback_tone": "direct"})
        self.assertEqual(result.data["grading_preferences"]["grading_instructions"], text)

    def test_migration_preserves_unicode_empty_and_existing_policy(self):
        migration = import_module("apps.assignments.migrations.0002_grading_preferences")
        for text in ("", "Award method credit", "π ≈ 3.14 数学", "a" * 4100):
            self.assertEqual(migration.initial_preferences(text)["grading_instructions"], text)
        self.save({"grading_instructions": "Custom"})
        migration.copy_descriptions(apps, SimpleNamespace(connection=connection))
        self.assignment.refresh_from_db()
        self.assertEqual(self.assignment.grading_preferences["grading_instructions"], "Custom")
