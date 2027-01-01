"""Coverage map:
- UTF-8 BOM in a valid CSV: test_validate_csv_accepts_utf8_bom
- Empty, non-CSV, missing-column, and invalid-encoding responses: test_validate_csv_rejects_invalid_responses
- Complete-dataset GET and raw-storage handoff without network access: test_main_sends_full_dataset_get_and_stores_response
- HTTP error body is printed and recorded in the request manifest: test_main_prints_and_records_http_error_response
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sources import csu_datastat  # noqa: E402
from api import downloader  # noqa: E402


class DataStatCsvValidationTests(unittest.TestCase):
    def test_validate_csv_accepts_utf8_bom(self) -> None:
        csu_datastat.validate_csv(b"\xef\xbb\xbfHodnota,Period\r\n10,2020\r\n", "Hodnota")

    def test_validate_csv_rejects_invalid_responses(self) -> None:
        invalid_responses = [
            (b"", "Hodnota"),
            (b'{"error":"not csv"}', "Hodnota"),
            (b"Period,Area\n2020,Prague\n", "Hodnota"),
            (b"\xff", "Hodnota"),
        ]
        for content, expected_column in invalid_responses:
            with self.subTest(content=content), self.assertRaises(ValueError):
                csu_datastat.validate_csv(content, expected_column)


class DataStatCommandTests(unittest.TestCase):
    def test_main_sends_full_dataset_get_and_stores_response(self) -> None:
        config = json.loads(
            (PROJECT_ROOT / "config" / "csu_cen0402.json").read_text(encoding="utf-8")
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            config["storage"]["raw_dir"] = str(Path(temp_dir) / "raw")
            config_path = Path(temp_dir) / "csu.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            snapshot_path = Path(temp_dir) / "raw" / "result.csv"
            response = downloader.ApiResponse(b"Hodnota\n100\n", 200, "text/csv")
            stored = downloader.SnapshotResult(snapshot_path, "downloaded", "hash")
            arguments = [
                "csu_datastat.py",
                "--config",
                str(config_path),
            ]
            with (
                patch("sys.argv", arguments),
                patch(
                    "sources.csu_datastat.request_and_record_failures",
                    return_value=(response, "request-id"),
                ) as request,
                patch("sources.csu_datastat.store_snapshot", return_value=stored) as store,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                result = csu_datastat.main()

        self.assertEqual(result, 0)
        request_kwargs = request.call_args.kwargs
        self.assertIn("/data/sady/CEN0402?", request_kwargs["url"])
        self.assertIn("format=CSV", request_kwargs["url"])
        self.assertIn("kodZvlast=true", request_kwargs["url"])
        self.assertIn("verze=1", request_kwargs["url"])
        self.assertNotIn("verzeSady", request_kwargs["url"])
        self.assertEqual(request_kwargs["method"], "GET")
        self.assertIsNone(request_kwargs["body"])
        self.assertEqual(store.call_args.kwargs["raw_dir"], Path(temp_dir) / "raw")
        self.assertEqual(store.call_args.kwargs["response"].content, response.content)
        self.assertEqual(store.call_args.kwargs["request_id"], "request-id")
        self.assertEqual(store.call_args.kwargs["selection"]["scope"], "complete_dataset")

    def test_main_prints_and_records_http_error_response(self) -> None:
        config = json.loads(
            (PROJECT_ROOT / "config" / "csu_cen0402.json").read_text(encoding="utf-8")
        )
        body = b'{"error":"missing table route"}'
        response = downloader.ApiResponse(
            body,
            404,
            "application/json",
            {"Content-Type": "application/json"},
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            raw_dir = Path(temp_dir) / "raw"
            config["storage"]["raw_dir"] = str(raw_dir)
            config_path = Path(temp_dir) / "csu.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            arguments = ["csu_datastat.py", "--config", str(config_path)]
            api_error = downloader.ApiRequestError(
                "https://data.csu.gov.cz/api/dotaz/v1/data/sady/CEN0402?format=CSV",
                "GET",
                "HTTP 404 Not Found",
                response,
            )
            error_output = io.StringIO()
            with (
                patch("sys.argv", arguments),
                patch("api.downloader.request_bytes", side_effect=api_error),
                contextlib.redirect_stderr(error_output),
            ):
                result = csu_datastat.main()

            entries = downloader.read_manifest_entries(raw_dir / "manifest.jsonl")

        self.assertEqual(result, 1)
        self.assertIn("HTTP status: 404", error_output.getvalue())
        self.assertIn(body.decode("utf-8"), error_output.getvalue())
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["status"], "failed")
        self.assertEqual(entries[0]["http_status"], 404)
        self.assertEqual(entries[0]["response_body_text"], body.decode("utf-8"))
        self.assertEqual(
            entries[0]["response_body_base64"], "eyJlcnJvciI6Im1pc3NpbmcgdGFibGUgcm91dGUifQ=="
        )


if __name__ == "__main__":
    unittest.main()
