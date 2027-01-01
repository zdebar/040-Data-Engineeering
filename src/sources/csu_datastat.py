"""Czech Statistical Office DataStat adapter for the CEN0402 dataset."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from api.downloader import (  # noqa: E402
    build_url,
    request_bytes,
    resolve_project_path,
    store_snapshot,
)


DEFAULT_CONFIG = PROJECT_ROOT / "config" / "csu_cen0402.json"


def load_config(config_path: Path) -> dict[str, Any]:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("The source config must contain a JSON object.")
    return config


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download a selected CEN0402 CSV from the DataStat API."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Path to the DataStat dataset config.",
    )
    parser.add_argument(
        "--property-type",
        default="flats",
        help="Property type key from the config, or 'both' (default: flats).",
    )
    parser.add_argument("--from-year", type=int, default=2019)
    parser.add_argument("--to-year", type=int, default=2025)
    parser.add_argument(
        "--size-group",
        default="total",
        help="Size group key from the config (default: total).",
    )
    return parser


def selected_dimension(code: str, values: list[str]) -> dict[str, Any]:
    return {"kodDimenze": code, "filtr": [{"zobrazitPolozky": values}]}


def all_dimension_items(code: str) -> dict[str, Any]:
    return {"kodDimenze": code, "filtr": []}


def build_selection(
    config: dict[str, Any], args: argparse.Namespace
) -> tuple[dict[str, Any], dict[str, Any]]:
    if args.from_year > args.to_year:
        raise ValueError("--from-year must be less than or equal to --to-year.")

    selection_config = config["selection"]
    property_codes = selection_config["property_type"]["codes"]
    size_codes = selection_config["size_group"]["codes"]
    if args.property_type not in ("flats", "houses", "both"):
        raise ValueError(f"Unsupported property type: {args.property_type}")
    if args.size_group not in size_codes:
        raise ValueError(f"Unsupported size group: {args.size_group}")

    selected_properties = (
        list(property_codes.values())
        if args.property_type == "both"
        else [property_codes[args.property_type]]
    )
    years = [str(year) for year in range(args.from_year, args.to_year + 1)]
    dimensions = [
        selected_dimension(
            selection_config["indicator"]["dimension"],
            [selection_config["indicator"]["code"]],
        ),
        selected_dimension(
            selection_config["size_group"]["dimension"],
            [size_codes[args.size_group]],
        ),
        selected_dimension(
            selection_config["property_type"]["dimension"], selected_properties
        ),
        selected_dimension(selection_config["period_dimension"], years),
        *[
            all_dimension_items(code)
            for code in selection_config["geography_dimensions"]
        ],
    ]
    request_body = {"sloupce": dimensions, "radky": [], "filtryTabulky": []}
    selected_filters = {
        "property_type": args.property_type,
        "from_year": args.from_year,
        "to_year": args.to_year,
        "size_group": args.size_group,
    }
    return request_body, selected_filters


def validate_csv(content: bytes, value_column: str) -> None:
    if not content:
        raise ValueError("The DataStat API returned an empty response.")

    text = content.decode("utf-8-sig")
    if text.lstrip().startswith(("<", "{")):
        raise ValueError("The API response does not look like a CSV file.")

    header = next(csv.reader(io.StringIO(text)), None)
    if not header or value_column not in header:
        raise ValueError(
            f"The CSV is missing the expected value column {value_column!r}."
        )


def main() -> int:
    args = build_parser().parse_args()
    try:
        config_path = resolve_project_path(args.config)
        config = load_config(config_path)
        request_body, selected_filters = build_selection(config, args)
        api_config = config["api"]
        endpoint = api_config["url_template"].format(
            dataset_code=config["dataset_code"]
        )
        query_params = {
            **api_config.get("query_params", {}),
            "verzeSady": config["dataset_version"],
        }
        url = build_url(endpoint, query_params)
        body = json.dumps(request_body, ensure_ascii=False).encode("utf-8")
        response = request_bytes(
            url=url,
            method=api_config.get("method", "POST"),
            headers=api_config.get("headers", {}),
            body=body,
            timeout_seconds=float(api_config.get("timeout_seconds", 60)),
        )
        validate_csv(response.content, config["csv_columns"]["value"])

        selection = {
            **selected_filters,
            "source_name": config["source_name"],
            "dataset_code": config["dataset_code"],
            "dataset_version": config["dataset_version"],
            "request_body_sha256": hashlib.sha256(body).hexdigest(),
        }
        snapshot = store_snapshot(
            raw_dir=resolve_project_path(config["storage"]["raw_dir"]),
            name=config["dataset_code"],
            source_url=url,
            method=api_config.get("method", "POST"),
            selection=selection,
            response=response,
            file_extension=config["storage"].get("file_extension", ".csv"),
        )
    except (OSError, ValueError, KeyError) as error:
        print(f"DataStat download failed: {error}", file=sys.stderr)
        return 1

    print(f"Status: {snapshot.status}")
    print(f"Raw file: {snapshot.path}")
    print(f"SHA-256: {snapshot.sha256}")
    print(f"Manifest: {snapshot.path.parent / 'manifest.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
