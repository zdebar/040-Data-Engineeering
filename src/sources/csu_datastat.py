"""Czech Statistical Office DataStat adapter for the CEN0402 dataset."""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from api.downloader import (  # noqa: E402
    ApiRequestError,
    append_request_failure,
    build_url,
    request_and_record_failures,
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
        description="Download the complete CEN0402 CSV from the DataStat API."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG,
        help="Path to the DataStat dataset config.",
    )
    return parser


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
        api_config = config["api"]
        endpoint = api_config["url_template"].format(
            dataset_code=config["dataset_code"]
        )
        query_params = {
            **api_config.get("query_params", {}),
            "verze": config["dataset_version"],
        }
        url = build_url(endpoint, query_params)
        request_method = api_config.get("method", "GET")
        raw_dir = resolve_project_path(config["storage"]["raw_dir"])
        selection = {
            "source_name": config["source_name"],
            "dataset_code": config["dataset_code"],
            "dataset_version": config["dataset_version"],
            "scope": "complete_dataset",
        }
        response, request_id = request_and_record_failures(
            raw_dir=raw_dir,
            name=config["dataset_code"],
            url=url,
            method=request_method,
            headers=api_config.get("headers", {}),
            body=None,
            selection=selection,
            timeout_seconds=float(api_config.get("timeout_seconds", 60)),
        )
        try:
            validate_csv(response.content, config["csv_columns"]["value"])
        except ValueError as error:
            error_message = f"Response validation failed: {error}"
            append_request_failure(
                raw_dir=raw_dir,
                name=config["dataset_code"],
                source_url=url,
                method=request_method,
                selection=selection,
                error_message=error_message,
                request_id=request_id,
                response=response,
            )
            raise ApiRequestError(
                url, request_method, error_message, response
            ) from error

        snapshot = store_snapshot(
            raw_dir=raw_dir,
            name=config["dataset_code"],
            source_url=url,
            method=request_method,
            selection=selection,
            response=response,
            file_extension=config["storage"].get("file_extension", ".csv"),
            request_id=request_id,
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
