"""Coverage map:
- URL query encoding and existing queries: test_build_url_encodes_and_appends_query_parameters
- Request method, body, headers, and exact response bytes: test_request_bytes_returns_response_without_changing_content
- Full HTTP error status, headers, and body are surfaced: test_request_bytes_exposes_full_http_error
- New raw snapshot and manifest metadata: test_store_snapshot_preserves_bytes_and_records_source_and_time
- Identical response reuse and repeated manifest entry: test_store_snapshot_reuses_identical_response_for_same_selection
- Changed response or selection creates a separate immutable file: test_store_snapshot_separates_changed_content_and_selection
- Invalid manifest lines do not hide valid entries: test_read_manifest_entries_skips_invalid_lines
- Failed transport attempt gets its own manifest entry: test_request_failure_is_recorded_without_a_response
- Generic config builds a request and records its body identity: test_generic_request_from_config_uses_configured_request
"""

from __future__ import annotations

import hashlib
from email.message import Message
from io import BytesIO
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import MagicMock, patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from api import downloader  # noqa: E402


class BuildUrlTests(unittest.TestCase):
    def test_build_url_encodes_and_appends_query_parameters(self) -> None:
        self.assertEqual(
            downloader.build_url(
                "https://example.test/items?version=1",
                {"period": "2025/26", "include": "a b"},
            ),
            "https://example.test/items?version=1&period=2025%2F26&include=a+b",
        )


class RequestBytesTests(unittest.TestCase):
    @patch("api.downloader.urlopen")
    def test_request_bytes_returns_response_without_changing_content(
        self, mocked_urlopen: MagicMock
    ) -> None:
        response_body = b"\x00raw\r\nbytes\xff"
        http_response = MagicMock()
        http_response.read.return_value = response_body
        http_response.status = 206
        http_response.headers.get.return_value = "application/octet-stream"
        mocked_urlopen.return_value.__enter__.return_value = http_response

        result = downloader.request_bytes(
            "https://example.test/data",
            method="post",
            headers={"Accept": "application/octet-stream"},
            body=b"request-body",
            timeout_seconds=12,
        )

        request = mocked_urlopen.call_args.args[0]
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.data, b"request-body")
        self.assertEqual(request.get_header("Accept"), "application/octet-stream")
        self.assertEqual(mocked_urlopen.call_args.kwargs["timeout"], 12)
        self.assertEqual(result.content, response_body)
        self.assertEqual(result.status_code, 206)
        self.assertEqual(result.content_type, "application/octet-stream")

    @patch("api.downloader.urlopen")
    def test_request_bytes_exposes_full_http_error(
        self, mocked_urlopen: MagicMock
    ) -> None:
        body = b'{"message":"dataset route unavailable"}'
        headers = Message()
        headers["Content-Type"] = "application/json"
        mocked_urlopen.side_effect = HTTPError(
            "https://example.test/data", 404, "Not Found", headers, BytesIO(body)
        )

        with self.assertRaises(downloader.ApiRequestError) as raised:
            downloader.request_bytes("https://example.test/data", method="POST")

        self.assertIn("HTTP status: 404", str(raised.exception))
        self.assertIn(body.decode("utf-8"), str(raised.exception))
        response = raised.exception.response
        if response is None:
            self.fail("The HTTP error should include its response.")
        self.assertEqual(response.content, body)
        response_headers = response.headers or {}
        self.assertEqual(response_headers.get("Content-Type"), "application/json")


class SnapshotStorageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.raw_dir = Path(self.temp_dir.name)
        self.selection = {"period": 2025}

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def store(self, content: bytes, selection: dict[str, object] | None = None):
        return downloader.store_snapshot(
            raw_dir=self.raw_dir,
            name="sample data",
            source_url="https://example.test/data?period=2025",
            method="get",
            selection=selection or self.selection,
            response=downloader.ApiResponse(content, 200, "text/csv"),
            file_extension="csv",
        )

    def test_store_snapshot_preserves_bytes_and_records_source_and_time(self) -> None:
        content = b"header\r\nvalue,1\x00"

        result = self.store(content)

        self.assertEqual(result.status, "downloaded")
        self.assertEqual(result.path.read_bytes(), content)
        self.assertEqual(result.sha256, hashlib.sha256(content).hexdigest())
        entry = downloader.read_manifest_entries(self.raw_dir / "manifest.jsonl")[0]
        self.assertEqual(entry["source_url"], "https://example.test/data?period=2025")
        self.assertEqual(entry["method"], "GET")
        self.assertEqual(entry["byte_length"], len(content))
        self.assertEqual(entry["sha256"], hashlib.sha256(content).hexdigest())
        self.assertEqual(entry["status"], "downloaded")
        self.assertEqual(
            datetime.fromisoformat(entry["downloaded_at_utc"]).utcoffset(),
            timedelta(0),
        )

    def test_store_snapshot_reuses_identical_response_for_same_selection(self) -> None:
        first = self.store(b"same response")
        second = self.store(b"same response")

        self.assertEqual(first.status, "downloaded")
        self.assertEqual(second.status, "unchanged")
        self.assertEqual(first.path, second.path)
        self.assertEqual(len(list(self.raw_dir.glob("*.csv"))), 1)
        entries = downloader.read_manifest_entries(self.raw_dir / "manifest.jsonl")
        self.assertEqual([entry["status"] for entry in entries], ["downloaded", "unchanged"])

    def test_store_snapshot_separates_changed_content_and_selection(self) -> None:
        first = self.store(b"same response")
        changed_content = self.store(b"new response")
        changed_selection = self.store(b"same response", {"period": 2024})

        self.assertEqual(changed_content.status, "downloaded")
        self.assertEqual(changed_selection.status, "downloaded")
        self.assertEqual(len({first.path, changed_content.path, changed_selection.path}), 3)
        self.assertEqual(len(list(self.raw_dir.glob("*.csv"))), 3)
        self.assertTrue(all(path.is_file() for path in (first.path, changed_content.path, changed_selection.path)))

    def test_read_manifest_entries_skips_invalid_lines(self) -> None:
        manifest_path = self.raw_dir / "manifest.jsonl"
        manifest_path.write_text('{"valid": true}\nnot-json\n[]\n', encoding="utf-8")

        self.assertEqual(downloader.read_manifest_entries(manifest_path), [{"valid": True}])

    @patch(
        "api.downloader.request_bytes",
        side_effect=downloader.ApiRequestError(
            "https://example.test/data", "GET", "Network error: timed out"
        ),
    )
    def test_request_failure_is_recorded_without_a_response(
        self, mocked_request: MagicMock
    ) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            raw_dir = Path(temp_dir)
            with self.assertRaises(downloader.ApiRequestError):
                downloader.request_and_record_failures(
                    raw_dir=raw_dir,
                    name="sample",
                    url="https://example.test/data",
                    method="GET",
                    headers=None,
                    body=None,
                    selection={"period": 2025},
                    timeout_seconds=1,
                )

            entries = downloader.read_manifest_entries(raw_dir / "manifest.jsonl")

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["status"], "failed")
        self.assertIsNone(entries[0]["http_status"])
        self.assertIsNone(entries[0]["response_body_text"])
        self.assertTrue(entries[0]["request_id"])
        mocked_request.assert_called_once()


class GenericRequestTests(unittest.TestCase):
    @patch("api.downloader.request_bytes")
    def test_generic_request_from_config_uses_configured_request(
        self, mocked_request: MagicMock
    ) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            request_config = temp_path / "request.json"
            raw_dir = temp_path / "raw"
            body = {"selected": ["A", "B"]}
            config = {
                "name": "sample",
                "url": "https://example.test/data",
                "method": "POST",
                "query_params": {"format": "json"},
                "headers": {"Content-Type": "application/json"},
                "json_body": body,
                "raw_dir": str(raw_dir),
                "file_extension": ".json",
                "selection": {"group": "A-B"},
            }
            request_config.write_text(json.dumps(config), encoding="utf-8")
            mocked_request.return_value = downloader.ApiResponse(b'{"ok":true}', 200, "application/json")

            result = downloader.generic_request_from_config(request_config)

            self.assertEqual(mocked_request.call_args.kwargs["url"], "https://example.test/data?format=json")
            self.assertEqual(mocked_request.call_args.kwargs["method"], "POST")
            self.assertEqual(
                mocked_request.call_args.kwargs["body"],
                json.dumps(body, ensure_ascii=False).encode("utf-8"),
            )
            self.assertTrue(result.path.is_file())
            entry = downloader.read_manifest_entries(raw_dir / "manifest.jsonl")[0]
            self.assertTrue(entry["request_id"])
            self.assertEqual(entry["selection"]["group"], "A-B")
            self.assertEqual(
                entry["selection"]["request_body_sha256"],
                hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest(),
            )


if __name__ == "__main__":
    unittest.main()
