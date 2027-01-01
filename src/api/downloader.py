"""Generic HTTP API downloader with immutable raw snapshot storage."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4


PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class ApiResponse:
    """HTTP response content and basic metadata."""

    content: bytes
    status_code: int
    content_type: str
    headers: Mapping[str, str] | None = None


class ApiRequestError(OSError):
    """HTTP or transport failure with any response returned by the server."""

    def __init__(
        self,
        url: str,
        method: str,
        message: str,
        response: ApiResponse | None = None,
    ) -> None:
        super().__init__(message)
        self.url = url
        self.method = method.upper()
        self.message = message
        self.response = response

    def __str__(self) -> str:
        lines = [f"API request failed: {self.method} {self.url}", self.message]
        if self.response is None:
            return "\n".join(lines)

        lines.append(f"HTTP status: {self.response.status_code}")
        if self.response.headers:
            lines.append("Response headers:")
            lines.extend(
                f"  {key}: {value}"
                for key, value in self.response.headers.items()
            )
        response_text = self.response.content.decode("utf-8", errors="replace")
        lines.append("Response body:")
        lines.append(response_text if response_text else "<empty>")
        return "\n".join(lines)


@dataclass(frozen=True)
class SnapshotResult:
    """Stored file information returned by the raw snapshot writer."""

    path: Path
    status: str
    sha256: str


def build_url(url: str, query_params: Mapping[str, Any] | None = None) -> str:
    """Append URL-encoded query parameters to an API endpoint."""
    if not query_params:
        return url

    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{urlencode(query_params)}"


def request_bytes(
    url: str,
    method: str = "GET",
    headers: Mapping[str, str] | None = None,
    body: bytes | None = None,
    timeout_seconds: float = 60,
) -> ApiResponse:
    """Send an HTTP request and return the response without modifying its bytes."""
    request_method = method.upper()
    request = Request(
        url,
        data=body,
        method=request_method,
        headers=dict(headers or {}),
    )
    try:
        with urlopen(request, timeout=timeout_seconds) as response:
            return ApiResponse(
                content=response.read(),
                status_code=response.status,
                content_type=response.headers.get("Content-Type", ""),
                headers=dict(response.headers.items()),
            )
    except HTTPError as error:
        response_headers = dict(error.headers.items()) if error.headers else {}
        response = ApiResponse(
            content=error.read(),
            status_code=error.code,
            content_type=response_headers.get("Content-Type", ""),
            headers=response_headers,
        )
        message = f"HTTP {error.code} {error.reason}".strip()
        raise ApiRequestError(url, request_method, message, response) from error
    except URLError as error:
        raise ApiRequestError(
            url, request_method, f"Network error: {error.reason}"
        ) from error
    except OSError as error:
        raise ApiRequestError(
            url, request_method, f"Network error: {error}"
        ) from error


def resolve_project_path(path_value: str | Path) -> Path:
    """Resolve relative paths from the repository root."""
    path = Path(path_value)
    return path if path.is_absolute() else PROJECT_ROOT / path


def safe_name(value: str) -> str:
    """Make a short filesystem-safe name."""
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_")
    return cleaned or "api_download"


def read_manifest_entries(manifest_path: Path) -> list[dict[str, Any]]:
    """Read valid entries from a JSON Lines manifest."""
    if not manifest_path.exists():
        return []

    entries: list[dict[str, Any]] = []
    for line in manifest_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


def append_manifest_entry(manifest_path: Path, entry: dict[str, Any]) -> None:
    """Append one download attempt to a JSON Lines manifest."""
    with manifest_path.open("a", encoding="utf-8", newline="\n") as manifest:
        manifest.write(json.dumps(entry, ensure_ascii=False, sort_keys=True))
        manifest.write("\n")


def append_request_failure(
    raw_dir: Path,
    name: str,
    source_url: str,
    method: str,
    selection: Mapping[str, Any],
    error_message: str,
    request_id: str,
    response: ApiResponse | None = None,
) -> None:
    """Record one failed request, including the complete response body if present."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    response_body = response.content if response else None
    append_manifest_entry(
        raw_dir / "manifest.jsonl",
        {
            "request_id": request_id,
            "name": name,
            "method": method.upper(),
            "source_url": source_url,
            "selection": dict(selection),
            "requested_at_utc": datetime.now(timezone.utc).isoformat(
                timespec="seconds"
            ),
            "status": "failed",
            "error": error_message,
            "http_status": response.status_code if response else None,
            "content_type": response.content_type if response else "",
            "response_headers": dict(response.headers or {}) if response else {},
            "response_body_text": (
                response_body.decode("utf-8", errors="replace")
                if response_body is not None
                else None
            ),
            "response_body_base64": (
                base64.b64encode(response_body).decode("ascii")
                if response_body is not None
                else None
            ),
        },
    )


def request_and_record_failures(
    *,
    raw_dir: Path,
    name: str,
    url: str,
    method: str,
    headers: Mapping[str, str] | None,
    body: bytes | None,
    selection: Mapping[str, Any],
    timeout_seconds: float,
) -> tuple[ApiResponse, str]:
    """Run an HTTP request and record transport or HTTP failures in the manifest."""
    request_id = uuid4().hex
    try:
        response = request_bytes(
            url=url,
            method=method,
            headers=headers,
            body=body,
            timeout_seconds=timeout_seconds,
        )
    except ApiRequestError as error:
        append_request_failure(
            raw_dir=raw_dir,
            name=name,
            source_url=url,
            method=method,
            selection=selection,
            error_message=error.message,
            request_id=request_id,
            response=error.response,
        )
        raise
    return response, request_id


def store_snapshot(
    raw_dir: Path,
    name: str,
    source_url: str,
    method: str,
    selection: Mapping[str, Any],
    response: ApiResponse,
    file_extension: str = ".bin",
    request_id: str | None = None,
) -> SnapshotResult:
    """Store a response once per request selection and content hash."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = raw_dir / "manifest.jsonl"
    response_hash = hashlib.sha256(response.content).hexdigest()
    request_body_hash = selection.get("request_body_sha256")
    identity = {
        "method": method.upper(),
        "source_url": source_url,
        "selection": dict(selection),
        "request_body_sha256": request_body_hash,
    }
    identity_json = json.dumps(identity, ensure_ascii=False, sort_keys=True)
    selection_key = hashlib.sha256(identity_json.encode("utf-8")).hexdigest()

    previous_path: Path | None = None
    for entry in read_manifest_entries(manifest_path):
        if (
            entry.get("selection_key") == selection_key
            and entry.get("sha256") == response_hash
            and entry.get("file")
        ):
            candidate = raw_dir / str(entry["file"])
            if candidate.is_file():
                previous_path = candidate
                break

    downloaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if previous_path:
        snapshot_path = previous_path
        status = "unchanged"
    else:
        extension = file_extension if file_extension.startswith(".") else f".{file_extension}"
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        filename_stem = (
            f"{safe_name(name)}_{timestamp}_{selection_key[:12]}_"
            f"{response_hash[:12]}"
        )
        filename = f"{filename_stem}{extension}"
        snapshot_path = raw_dir / filename
        suffix = 1
        while snapshot_path.exists():
            snapshot_path = raw_dir / f"{filename_stem}_{suffix}{extension}"
            suffix += 1
        with snapshot_path.open("xb") as raw_file:
            raw_file.write(response.content)
        status = "downloaded"

    append_manifest_entry(
        manifest_path,
        {
            "request_id": request_id or uuid4().hex,
            "name": name,
            "method": method.upper(),
            "source_url": source_url,
            "selection": dict(selection),
            "selection_key": selection_key,
            "requested_at_utc": downloaded_at,
            "downloaded_at_utc": downloaded_at,
            "http_status": response.status_code,
            "content_type": response.content_type,
            "response_headers": dict(response.headers or {}),
            "byte_length": len(response.content),
            "sha256": response_hash,
            "file": snapshot_path.name,
            "status": status,
        },
    )
    return SnapshotResult(snapshot_path, status, response_hash)


def generic_request_from_config(config_path: Path) -> SnapshotResult:
    """Run and store a generic API request described by a JSON config."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("The request config must contain a JSON object.")

    name = str(config["name"])
    method = str(config.get("method", "GET")).upper()
    url = str(config["url"])
    url = build_url(url, config.get("query_params"))
    headers = config.get("headers", {})
    if not isinstance(headers, dict):
        raise ValueError("The 'headers' value must be a JSON object.")

    body: bytes | None = None
    if "json_body" in config:
        body = json.dumps(config["json_body"], ensure_ascii=False).encode("utf-8")
    elif config.get("body_file"):
        body = resolve_project_path(str(config["body_file"])).read_bytes()

    selection = config.get("selection", {})
    if not isinstance(selection, dict):
        raise ValueError("The 'selection' value must be a JSON object.")
    if body is not None:
        selection = {
            **selection,
            "request_body_sha256": hashlib.sha256(body).hexdigest(),
        }
    raw_dir = resolve_project_path(str(config["raw_dir"]))
    response, request_id = request_and_record_failures(
        raw_dir=raw_dir,
        name=name,
        url=url,
        method=method,
        headers=headers,
        body=body,
        selection=selection,
        timeout_seconds=float(config.get("timeout_seconds", 60)),
    )

    return store_snapshot(
        raw_dir=raw_dir,
        name=name,
        source_url=url,
        method=method,
        selection=selection,
        response=response,
        file_extension=str(config.get("file_extension", ".bin")),
        request_id=request_id,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download an API response described by a JSON request config."
    )
    parser.add_argument(
        "--config",
        type=Path,
        required=True,
        help="Path to the generic API request JSON config.",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        result = generic_request_from_config(resolve_project_path(args.config))
    except (OSError, ValueError, KeyError) as error:
        print(f"API download failed: {error}", file=sys.stderr)
        return 1

    print(f"Status: {result.status}")
    print(f"Raw file: {result.path}")
    print(f"SHA-256: {result.sha256}")
    print(f"Manifest: {result.path.parent / 'manifest.jsonl'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
