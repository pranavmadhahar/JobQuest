import json
import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from scripts.jooble_adapter import (
    execute_task,
    get_capabilities,
)


class FakeTransport:
    def __init__(self, status=200, body=None, headers=None):
        self.status = status
        self.body = body if body is not None else {
            "totalCount": 1,
            "jobs": [
                {
                    "id": 123,
                    "title": "Business Development Manager",
                    "company": "Example Ltd",
                    "location": "Delhi NCR",
                    "snippet": "Example job description",
                    "link": "https://example.com/job/123",
                    "salary": "Not disclosed",
                    "source": "Example",
                    "type": "Full-time",
                    "updated": "2026-12-01T10:00:00",
                }
            ],
        }
        self.headers = headers or {}
        self.calls = []

    def __call__(self, url, payload, timeout):
        self.calls.append({
            "url": url,
            "payload": payload,
            "timeout": timeout,
        })

        return (
            self.status,
            self.headers,
            json.dumps(self.body).encode("utf-8"),
        )


def make_task(**overrides):
    task = {
        "task_id": "jooble_test_001",
        "source_id": "jooble",
        "role_family_id": "business_development",
        "action": "search",
        "queries": ["Business Development Manager"],
        "locations": ["Delhi NCR"],
    }
    task.update(overrides)
    return task


class JoobleAdapterTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.quota_state_path = (
            Path(self.temp_dir.name) / "provider-usage.json"
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def execute(self, task, transport=None, **kwargs):
        return execute_task(
            task,
            api_key="test-secret",
            transport=transport,
            quota_state_path=self.quota_state_path,
            **kwargs,
        )

    def test_capabilities(self):
        capabilities = get_capabilities()

        self.assertEqual(capabilities["query_mode"], "single")
        self.assertEqual(capabilities["location_mode"], "single")
        self.assertTrue(capabilities["pagination"])

    def test_search_request_and_normalisation(self):
        transport = FakeTransport()

        result = self.execute(make_task(), transport)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(len(transport.calls), 1)

        self.assertEqual(
            transport.calls[0]["payload"],
            {
                "keywords": "Business Development Manager",
                "location": "Delhi NCR",
                "page": 1,
                "ResultOnPage": 20,
            },
        )

        record = result["records"][0]

        self.assertEqual(record["source_job_id"], "123")
        self.assertEqual(
            record["title"],
            "Business Development Manager",
        )
        self.assertEqual(record["company"], "Example Ltd")
        self.assertEqual(
            record["original_url"],
            "https://example.com/job/123",
        )

    def test_page_size_is_configurable(self):
        transport = FakeTransport()

        self.execute(
            make_task(),
            transport,
            page_size=30,
        )

        self.assertEqual(
            transport.calls[0]["payload"]["ResultOnPage"],
            30,
        )

    def test_pagination_returns_next_page_token(self):
        transport = FakeTransport(body={
            "totalCount": 45,
            "jobs": [],
        })

        result = self.execute(make_task(), transport)

        self.assertTrue(result["pagination"]["has_more"])
        self.assertEqual(
            result["pagination"]["next_page_token"],
            "2",
        )

    def test_continuation_uses_page_token(self):
        transport = FakeTransport(body={
            "totalCount": 45,
            "jobs": [],
        })

        result = self.execute(
            make_task(action="continue", page_token="2"),
            transport,
        )

        self.assertEqual(
            transport.calls[0]["payload"]["page"],
            2,
        )
        self.assertEqual(
            result["pagination"]["next_page_token"],
            "3",
        )

    def test_last_page_has_no_continuation(self):
        transport = FakeTransport(body={
            "totalCount": 20,
            "jobs": [],
        })

        result = self.execute(make_task(), transport)

        self.assertFalse(result["pagination"]["has_more"])
        self.assertIsNone(
            result["pagination"]["next_page_token"]
        )

    def test_empty_results_are_successful(self):
        transport = FakeTransport(body={
            "totalCount": 0,
            "jobs": [],
        })

        result = self.execute(make_task(), transport)

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["records"], [])
        self.assertIsNone(result["error"])

    def test_invalid_task_is_blocked_without_request(self):
        transport = FakeTransport()

        result = self.execute(
            make_task(queries=["one", "two"]),
            transport,
        )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            result["error"]["category"],
            "invalid_request",
        )
        self.assertEqual(len(transport.calls), 0)

    def test_missing_api_key_is_blocked(self):
        transport = FakeTransport()

        with patch.dict(os.environ, {"JOOBLE_API_KEY": ""}):
            result = execute_task(
                make_task(),
                api_key="",
                transport=transport,
                quota_state_path=self.quota_state_path,
            )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            result["error"]["category"],
            "configuration_error",
        )
        self.assertEqual(len(transport.calls), 0)

    def test_network_is_disabled_without_transport(self):
        result = self.execute(make_task())

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(
            result["error"]["category"],
            "configuration_error",
        )

    def test_authentication_error_does_not_expose_key(self):
        transport = FakeTransport(status=403)

        result = self.execute(make_task(), transport)

        self.assertEqual(
            result["error"]["category"],
            "authentication_error",
        )
        self.assertNotIn("test-secret", json.dumps(result))

    def test_rate_limit_is_reported(self):
        transport = FakeTransport(
            status=429,
            headers={"Retry-After": "3600"},
        )

        result = self.execute(make_task(), transport)

        self.assertEqual(
            result["error"]["category"],
            "rate_limited",
        )
        self.assertEqual(
            result["metadata"]["retry_after_seconds"],
            3600,
        )

    def test_malformed_json_is_reported(self):

        def invalid_json_transport(url, payload, timeout):
            return 200, {}, b"not-json"

        result = self.execute(
            make_task(),
            invalid_json_transport,
        )

        self.assertEqual(
            result["error"]["category"],
            "response_error",
        )

    def test_invalid_continuation_token_is_rejected(self):
        transport = FakeTransport()

        result = self.execute(
            make_task(action="continue", page_token="invalid"),
            transport,
        )

        self.assertEqual(result["status"], "blocked")
        self.assertEqual(len(transport.calls), 0)


if __name__ == "__main__":
    unittest.main()
