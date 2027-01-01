"""Filter an untouched CEN0402 raw CSV into an analysis-ready CSV."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "csu_cen0402.json"


def load_config(config_path: Path) -> dict[str, Any]:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("The source config must contain a JSON object.")
    return config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Filter a raw housing-price CSV without modifying the raw file."
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument(
        "--input",
        type=Path,
        help="Raw CSV path. By default, use the most recent file in the configured raw folder.",
    )
    parser.add_argument(
        "--property-type",
        default="flats",
        help="Property type key from the config, or 'both' (default: flats).",
    )
    parser.add_argument(
        "--geography",
        choices=("regions", "districts", "all"),
        default="regions",
    )
    parser.add_argument(
        "--size-group",
        default="total",
        help="Size group key from the config (default: total).",
    )
    parser.add_argument("--from-year", type=int, default=2019)
    parser.add_argument("--to-year", type=int, default=2025)
    parser.add_argument("--output", type=Path)
    return parser


def newest_raw_file(raw_dir: Path, dataset_code: str) -> Path:
    candidates = sorted(
        raw_dir.glob(f"{dataset_code}_*.csv"),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise FileNotFoundError(
            f"No raw CSV found in {raw_dir}. Run the source adapter first."
        )
    return candidates[0]


def selected_property_labels(
    property_type: str, property_labels: dict[str, str]
) -> set[str]:
    if property_type == "both":
        return set(property_labels.values())
    if property_type not in property_labels:
        raise ValueError(f"Unsupported property type: {property_type}")
    return {property_labels[property_type]}


def validate_header(fieldnames: Sequence[str] | None, required: set[str]) -> Sequence[str]:
    if not fieldnames:
        raise ValueError("The input CSV has no header.")

    missing = required.difference(fieldnames)
    if missing:
        raise ValueError(
            "The input CSV is missing required columns: "
            + ", ".join(sorted(missing))
        )
    return fieldnames


def matches_geography(
    row: dict[str, str], geography: str, region_column: str, district_column: str
) -> bool:
    region = row.get(region_column, "").strip()
    district = row.get(district_column, "").strip()
    if geography == "regions":
        return bool(region) and not district
    if geography == "districts":
        return bool(district)
    return True


def is_selected_row(
    row: dict[str, str],
    args: argparse.Namespace,
    config: dict[str, Any],
    property_labels: set[str],
) -> bool:
    columns = config["csv_columns"]
    period = row.get(columns["period_code"], "").strip()
    if not period.isdigit():
        return False

    year = int(period)
    return (
        args.from_year <= year <= args.to_year
        and row.get(columns["property_type"], "").strip() in property_labels
        and row.get(columns["size_group"], "").strip()
        == config["labels"]["size_group"][args.size_group]
        and matches_geography(
            row,
            args.geography,
            columns["region"],
            columns["district"],
        )
    )


def prepare_csv(
    input_path: Path,
    output_path: Path,
    args: argparse.Namespace,
    config: dict[str, Any],
) -> int:
    columns = config["csv_columns"]
    required_columns = set(columns.values())
    property_labels = selected_property_labels(
        args.property_type, config["labels"]["property_type"]
    )
    rows_written = 0

    with input_path.open("r", encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        fieldnames = validate_header(reader.fieldnames, required_columns)
        with output_path.open("w", encoding="utf-8", newline="") as target:
            writer = csv.DictWriter(target, fieldnames=fieldnames)
            writer.writeheader()
            for row in reader:
                if is_selected_row(row, args, config, property_labels):
                    writer.writerow(row)
                    rows_written += 1

    return rows_written


def main() -> int:
    args = build_parser().parse_args()
    if args.from_year > args.to_year:
        print("--from-year must be less than or equal to --to-year.", file=sys.stderr)
        return 2

    try:
        config_path = (
            args.config
            if args.config.is_absolute()
            else PROJECT_ROOT / args.config
        )
        config = load_config(config_path)
        storage = config["storage"]
        raw_dir = PROJECT_ROOT / storage["raw_dir"]
        processed_dir = PROJECT_ROOT / storage["processed_dir"]
        input_path = args.input or newest_raw_file(raw_dir, config["dataset_code"])
        output_path = args.output or processed_dir / (
            f"{config['dataset_code']}_{args.property_type}_{args.geography}_"
            f"{args.size_group}_{args.from_year}-{args.to_year}.csv"
        )
        output_path = (
            output_path
            if output_path.is_absolute()
            else PROJECT_ROOT / output_path
        )
        output_path.parent.mkdir(parents=True, exist_ok=True)
        rows_written = prepare_csv(input_path, output_path, args, config)
    except (OSError, ValueError, KeyError) as error:
        print(f"Data preparation failed: {error}", file=sys.stderr)
        return 1

    print(f"Input: {input_path}")
    print(f"Output: {output_path}")
    print(f"Rows written: {rows_written}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
