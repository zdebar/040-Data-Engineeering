"""Coverage map:
- Inclusive year selection, configured dimensions, and all geographies: test_build_selection_builds_expected_request
- Both property types: test_build_selection_can_select_both_property_types
- Reversed range and unknown filter keys: test_build_selection_rejects_invalid_selection_values
- UTF-8 BOM in a valid CSV: test_validate_csv_accepts_utf8_bom
- Empty, non-CSV, missing-column, and invalid-encoding responses: test_validate_csv_rejects_invalid_responses
- Configured API request and raw-storage handoff without network access: test_main_sends_configured_request_and_stores_response
"""

from __future__ import annotations

import argparse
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


class DataStatSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = json.loads(
            (PROJECT_ROOT / "config" / "csu_cen0402.json").read_text(encoding="utf-8")
        )

    def test_build_selection_builds_expected_request(self) -> None:
        args = argparse.Namespace(
            property_type="flats",
            from_year=2020,
            to_year=2021,
            size_group="total",
        )

        request_body, selected = csu_datastat.build_selection(self.config, args)

        dimensions = {item["kodDimenze"]: item["filtr"] for item in request_body["sloupce"]}
        self.assertEqual(selected["from_year"], 2020)
        self.assertEqual(selected["to_year"], 2021)
        self.assertEqual(
            dimensions[self.config["selection"]["period_dimension"]],
            [{"zobrazitPolozky": ["2020", "2021"]}],
        )
        self.assertEqual(
            dimensions[self.config["selection"]["property_type"]["dimension"]],
            [{"zobrazitPolozky": ["10602"]}],
        )
        for geography_dimension in self.config["selection"]["geography_dimensions"]:
            self.assertEqual(dimensions[geography_dimension], [])

    def test_build_selection_can_select_both_property_types(self) -> None:
        args = argparse.Namespace(
            property_type="both", from_year=2020, to_year=2020, size_group="total"
        )

        request_body, selected = csu_datastat.build_selection(self.config, args)

        property_dimension = self.config["selection"]["property_type"]["dimension"]
        properties = next(
            item["filtr"] for item in request_body["sloupce"]
            if item["kodDimenze"] == property_dimension
        )
        self.assertEqual(
            properties,
            [{"zobrazitPolozky": list(self.config["selection"]["property_type"]["codes"].values())}],
        )
        self.assertEqual(selected["property_type"], "both")

    def test_build_selection_rejects_invalid_selection_values(self) -> None:
        invalid_args = [
            argparse.Namespace(
                property_type="flats", from_year=2021, to_year=2020, size_group="total"
            ),
            argparse.Namespace(
                property_type="boats", from_year=2020, to_year=2021, size_group="total"
            ),
            argparse.Namespace(
                property_type="flats", from_year=2020, to_year=2021, size_group="unknown"
            ),
        ]
        for args in invalid_args:
            with self.subTest(args=args), self.assertRaises(ValueError):
                csu_datastat.build_selection(self.config, args)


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
    def test_main_sends_configured_request_and_stores_response(self) -> None:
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
                "--property-type",
                "houses",
                "--from-year",
                "2020",
                "--to-year",
                "2021",
            ]
            with (
                patch("sys.argv", arguments),
                patch("sources.csu_datastat.request_bytes", return_value=response) as request,
                patch("sources.csu_datastat.store_snapshot", return_value=stored) as store,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                result = csu_datastat.main()

        self.assertEqual(result, 0)
        request_kwargs = request.call_args.kwargs
        self.assertIn("/sady/CEN0402/vlastni?", request_kwargs["url"])
        self.assertIn("verzeSady=1", request_kwargs["url"])
        self.assertEqual(request_kwargs["method"], "POST")
        request_body = json.loads(request_kwargs["body"])
        selected_property_dimension = config["selection"]["property_type"]["dimension"]
        selected_property = next(
            dimension["filtr"]
            for dimension in request_body["sloupce"]
            if dimension["kodDimenze"] == selected_property_dimension
        )
        self.assertEqual(selected_property, [{"zobrazitPolozky": ["10302"]}])
        self.assertEqual(store.call_args.kwargs["raw_dir"], Path(temp_dir) / "raw")
        self.assertEqual(store.call_args.kwargs["response"].content, response.content)


if __name__ == "__main__":
    unittest.main()
