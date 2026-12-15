import os
import sys
import tempfile
import unittest
from contextlib import closing


_data_dir = tempfile.TemporaryDirectory()
os.environ["PM_BOARD_DATA_DIR"] = _data_dir.name
sys.path.insert(0, os.path.abspath("board"))

import server  # noqa: E402


class JobBoardApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.init_sqlite_db()
        cls.client = server.app.test_client()

    def setUp(self):
        with closing(server.get_db()) as conn:
            conn.execute("DELETE FROM jobs")
            conn.execute(
                "UPDATE profile SET gemini_api_key = '', llm_api_key = '' WHERE id = 1"
            )
        server.invalidate_jobs_cache()

    @classmethod
    def tearDownClass(cls):
        _data_dir.cleanup()

    def test_profile_api_redacts_secrets_and_reports_configuration(self):
        with closing(server.get_db()) as conn:
            conn.execute(
                "UPDATE profile SET gemini_api_key = ?, llm_api_key = ?, "
                "access_password_hash = ? WHERE id = 1",
                ("gemini-secret", "groq-secret", "password-hash-secret"),
            )

        response = self.client.get("/api/profile")
        payload = response.get_json()

        self.assertEqual(response.status_code, 200)
        self.assertNotIn("gemini_api_key", payload)
        self.assertNotIn("llm_api_key", payload)
        self.assertNotIn("access_password_hash", payload)
        self.assertTrue(payload["gemini_api_key_configured"])
        self.assertTrue(payload["llm_api_key_configured"])
        self.assertNotIn(b"gemini-secret", response.data)
        self.assertNotIn(b"groq-secret", response.data)
        self.assertNotIn(b"password-hash-secret", response.data)

    def test_profile_save_preserves_keys_when_request_omits_them(self):
        with closing(server.get_db()) as conn:
            conn.execute(
                "UPDATE profile SET gemini_api_key = ?, llm_api_key = ? WHERE id = 1",
                ("gemini-secret", "groq-secret"),
            )

        response = self.client.post(
            "/api/profile",
            json={
                "name": "Candidate",
                "locations": [],
                "keywords": [],
                "gemini_api_key": "  ",
                "llm_api_key": "   ",
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["llm_api_key_configured"])
        with closing(server.get_db()) as conn:
            row = conn.execute(
                "SELECT gemini_api_key, llm_api_key FROM profile WHERE id = 1"
            ).fetchone()
        self.assertEqual(row["gemini_api_key"], "gemini-secret")
        self.assertEqual(row["llm_api_key"], "groq-secret")

    def test_profile_save_can_explicitly_clear_keys(self):
        with closing(server.get_db()) as conn:
            conn.execute(
                "UPDATE profile SET gemini_api_key = ?, llm_api_key = ? WHERE id = 1",
                ("gemini-secret", "groq-secret"),
            )

        response = self.client.post(
            "/api/profile",
            json={"name": "Candidate", "clear_api_keys": True},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["llm_api_key_configured"])
        with closing(server.get_db()) as conn:
            row = conn.execute(
                "SELECT gemini_api_key, llm_api_key FROM profile WHERE id = 1"
            ).fetchone()
        self.assertEqual(row["gemini_api_key"], "")
        self.assertEqual(row["llm_api_key"], "")

    def test_jobs_api_supports_bounded_pages_and_legacy_array_response(self):
        with closing(server.get_db()) as conn:
            conn.executemany(
                "INSERT INTO jobs (id, company_name, title, url, relevancy_score) "
                "VALUES (?, ?, ?, ?, ?)",
                [
                    ("job-1", "Acme", "PM 1", "https://example.com/1", 30),
                    ("job-2", "Acme", "PM 2", "https://example.com/2", 20),
                    ("job-3", "Acme", "PM 3", "https://example.com/3", 10),
                ],
            )

        first = self.client.get("/api/jobs?limit=2&offset=0").get_json()
        second = self.client.get("/api/jobs?limit=2&offset=2").get_json()
        legacy = self.client.get("/api/jobs").get_json()

        self.assertEqual(first["total"], 3)
        self.assertEqual(first["limit"], 2)
        self.assertEqual(first["offset"], 0)
        self.assertTrue(first["has_more"])
        self.assertEqual([job["id"] for job in first["jobs"]], ["job-1", "job-2"])
        self.assertFalse(second["has_more"])
        self.assertEqual([job["id"] for job in second["jobs"]], ["job-3"])
        self.assertIsInstance(legacy, list)
        self.assertEqual(len(legacy), 3)

    def test_jobs_api_rejects_invalid_page_bounds(self):
        for query in ("?limit=0", "?limit=201", "?offset=-1", "?limit=nope"):
            with self.subTest(query=query):
                response = self.client.get("/api/jobs" + query)
                self.assertEqual(response.status_code, 400)

    def test_query_indexes_are_created(self):
        with server.get_db() as conn:
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index'"
            ).fetchall()
        index_names = {row["name"] for row in rows}

        self.assertTrue(
            {
                "idx_jobs_status_relevancy",
                "idx_jobs_company_name",
                "idx_jobs_first_seen_at",
                "idx_pipeline_events_job_id",
                "idx_applications_company_role",
                "idx_apply_requests_status_created",
            }.issubset(index_names)
        )


if __name__ == "__main__":
    unittest.main()
