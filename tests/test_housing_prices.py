"""Coverage map:
- Annual flat prices for regions are selected and raw bytes stay unchanged: test_prepare_csv_filters_rows_and_preserves_input
- Both property types and all geography levels: test_prepare_csv_can_include_both_properties_and_all_geographies
- Empty selection still produces a valid header-only file: test_prepare_csv_writes_header_when_no_rows_match
- Empty input and missing required columns fail clearly: test_prepare_csv_rejects_missing_or_incomplete_header
- Most recent raw file and no-file error: test_newest_raw_file_selects_most_recent_and_reports_missing
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from prepare import housing_prices  # noqa: E402


class HousingPricesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = json.loads(
            (PROJECT_ROOT / "config" / "csu_cen0402.json").read_text(encoding="utf-8")
        )
        cls.columns = cls.config["csv_columns"]
        cls.fieldnames = list(dict.fromkeys(cls.columns.values()))

    def write_input(self, path: Path, rows: list[dict[str, str]]) -> bytes:
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=self.fieldnames)
        writer.writeheader()
        writer.writerows(rows)
        content = output.getvalue().encode("utf-8-sig")
        path.write_bytes(content)
        return content

    def row(
        self,
        *,
        year: str = "2020",
        property_type: str = "flats",
        size_group: str = "total",
        region: str = "Prague",
        district: str = "",
    ) -> dict[str, str]:
        return {
            self.columns["value"]: "100000",
            self.columns["period_code"]: year,
            self.columns["property_type"]: self.config["labels"]["property_type"][property_type],
            self.columns["size_group"]: self.config["labels"]["size_group"][size_group],
            self.columns["region"]: region,
            self.columns["district"]: district,
        }

    def args(self, *extra: str) -> argparse.Namespace:
        return housing_prices.build_parser().parse_args(
            ["--from-year", "2020", "--to-year", "2021", *extra]
        )

    def test_prepare_csv_filters_rows_and_preserves_input(self) -> None:
        rows = [
            self.row(year="2020"),
            self.row(year="2021"),
            self.row(property_type="houses"),
            self.row(district="Prague 1"),
            self.row(year="2022"),
            self.row(size_group="under_2000"),
            self.row(year="2019-2021"),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "raw.csv"
            output_path = Path(temp_dir) / "prepared.csv"
            original_bytes = self.write_input(input_path, rows)

            count = housing_prices.prepare_csv(
                input_path, output_path, self.args(), self.config
            )

            self.assertEqual(count, 2)
            self.assertEqual(input_path.read_bytes(), original_bytes)
            with output_path.open("r", encoding="utf-8-sig", newline="") as output:
                prepared_rows = list(csv.DictReader(output))
            self.assertEqual(
                [row[self.columns["period_code"]] for row in prepared_rows],
                ["2020", "2021"],
            )

    def test_prepare_csv_can_include_both_properties_and_all_geographies(self) -> None:
        rows = [
            self.row(property_type="flats"),
            self.row(property_type="houses"),
            self.row(district="Prague 1"),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "raw.csv"
            output_path = Path(temp_dir) / "prepared.csv"
            self.write_input(input_path, rows)

            count = housing_prices.prepare_csv(
                input_path,
                output_path,
                self.args("--property-type", "both", "--geography", "all"),
                self.config,
            )

            self.assertEqual(count, 3)

    def test_prepare_csv_writes_header_when_no_rows_match(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / "raw.csv"
            output_path = Path(temp_dir) / "prepared.csv"
            self.write_input(input_path, [self.row(year="2022")])

            count = housing_prices.prepare_csv(
                input_path, output_path, self.args(), self.config
            )

            self.assertEqual(count, 0)
            with output_path.open("r", encoding="utf-8-sig", newline="") as output:
                self.assertEqual(list(csv.reader(output)), [self.fieldnames])

    def test_prepare_csv_rejects_missing_or_incomplete_header(self) -> None:
        invalid_csv = [b"", b"Hodnota,Period\n1,2020\n"]
        with tempfile.TemporaryDirectory() as temp_dir:
            for index, content in enumerate(invalid_csv):
                input_path = Path(temp_dir) / f"invalid-{index}.csv"
                output_path = Path(temp_dir) / f"output-{index}.csv"
                args = self.args()
                input_path.write_bytes(content)
                with self.subTest(content=content), self.assertRaises(ValueError):
                    housing_prices.prepare_csv(
                        input_path, output_path, args, self.config
                    )

    def test_newest_raw_file_selects_most_recent_and_reports_missing(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            raw_dir = Path(temp_dir)
            older_file = raw_dir / "CEN0402_older.csv"
            newer_file = raw_dir / "CEN0402_newer.csv"
            older_file.write_text("old", encoding="utf-8")
            newer_file.write_text("new", encoding="utf-8")
            os.utime(older_file, (1, 1))
            os.utime(newer_file, (2, 2))

            self.assertEqual(
                housing_prices.newest_raw_file(raw_dir, "CEN0402"), newer_file
            )

        with tempfile.TemporaryDirectory() as empty_dir:
            with self.assertRaises(FileNotFoundError):
                housing_prices.newest_raw_file(Path(empty_dir), "CEN0402")


if __name__ == "__main__":
    unittest.main()
