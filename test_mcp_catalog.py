import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
import mcp_catalog as catalog


class CatalogTest(unittest.TestCase):
    def test_all_candidates_are_not_connected(self):
        items = catalog.list_platforms()
        self.assertGreaterEqual(len(items), 70)
        self.assertEqual(len(items), len({p["id"] for p in items}))
        for item in items:
            self.assertIn(item["status"], ("candidate_not_connected", "reference_only"))
            self.assertTrue(item["documentation"].startswith("https://"))
            self.assertTrue(item["read_only_use"])
            self.assertTrue(item["requirements"])
            if item["license"]:
                self.assertTrue(item["license_source"].startswith("https://"))

    def test_catalog_counts_distinguish_mcp_api_and_gateway(self):
        counts = catalog.catalog_counts()
        self.assertEqual(counts["total_entries"], len(catalog.list_platforms()))
        self.assertEqual(counts["total_entries"], sum(counts[k] for k in ("mcp_candidates", "api_references", "gateway_references", "sdk_references")))
        for id in ("linkedin", "facebook", "instagram", "tiktok", "youtube", "reddit", "discord", "telegram", "scispace"):
            self.assertEqual(catalog.get_platform(id)["kind"], "api_reference")
        for id in ("x", "linear", "figma", "supabase", "canva", "unity"):
            self.assertEqual(catalog.get_platform(id)["kind"], "hosted_service")
        self.assertEqual(catalog.get_platform("docker")["kind"], "gateway_reference")
        self.assertIn("API-only references", catalog.mcp_context())
        self.assertIn("0", catalog.mcp_context())

    def test_selection(self):
        self.assertEqual(catalog.get_platform("gmail")["status"], "candidate_not_connected")
        self.assertEqual(catalog.get_platform("github")["license"], "MIT")
        self.assertEqual(catalog.list_platforms("protocol")[0]["kind"], "sdk")
        with self.assertRaises(KeyError):
            catalog.get_platform("../.env")

    def test_local_status_is_not_connection_claim(self):
        status = catalog.local_status()
        self.assertEqual(status["third_party_connections"], 0)
        self.assertEqual(status["running"], "not_checked")
        self.assertEqual(len(status["reviewed_tool_allowlist"]), 5)
        with patch.object(Path, "is_file", return_value=False):
            self.assertEqual(catalog.local_status()["status"], "local_server_source_missing")

    def test_context_bound(self):
        for limit in (0, 10, 120, 256, 1000, 4000):
            result = catalog.mcp_context(limit)
            self.assertLessEqual(len(result), limit)
            if result:
                self.assertIn("not connected" if limit < 400 else "0", result)
        for limit in (-1, 4001, True, 1.5):
            with self.assertRaises(ValueError):
                catalog.mcp_context(limit)

    def test_cli(self):
        cli = str(Path(catalog.__file__))
        proc = subprocess.run([sys.executable, cli, "status"], text=True, capture_output=True, timeout=10, check=True)
        self.assertEqual(json.loads(proc.stdout)["third_party_connections"], 0)
        proc = subprocess.run([sys.executable, cli, "show", "slack"], text=True, capture_output=True, timeout=10, check=True)
        self.assertEqual(json.loads(proc.stdout)["status"], "candidate_not_connected")


if __name__ == "__main__":
    unittest.main()
