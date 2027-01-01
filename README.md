# Czech Statistical Office Data Engineering Example

A small Python project demonstrating API extraction, immutable raw storage, duplicate detection, and a separate data preparation step.

## Project layout

- `src/api/` contains reusable HTTP request and raw snapshot utilities.
- `src/sources/` contains source-specific adapters. The DataStat adapter builds the Czech Statistical Office request from a JSON config.
- `src/prepare/` contains transformations for the housing-price dataset.
- `config/csu_cen0402.json` defines the dataset, API endpoint, dimension codes, labels, and storage paths.
- `data/sample/` contains the manually downloaded DataStat example.
- `data/raw/` stores untouched API responses and a JSON Lines manifest.
- `data/processed/` stores filtered files for analysis.

## Download the complete Czech Statistical Office dataset

```powershell
python src/sources/csu_datastat.py --config config/csu_cen0402.json
```

The adapter sends a GET request for the complete CEN0402 CSV and saves the response bytes unchanged under `data/raw/CEN0402/`. It does not filter the API response. One `manifest.jsonl` per raw-data folder records every request attempt, including successes, unchanged responses, HTTP errors, and transport failures. Error entries include the full response headers and body; the body is stored as readable UTF-8 text and lossless Base64. Successful entries record the full-dataset scope, UTC request time, response metadata, and SHA-256 hash. If the same dataset returns identical bytes, the existing raw file is reused and the check is recorded in the manifest.

Czech labels in the configuration are source values used to match the CSV; the code comments and documentation are in English. Geography and other dimensions are retained at all levels in the raw response. Apply filters with command-line arguments in the preparation step.

## Prepare a regional file

```powershell
python src/prepare/housing_prices.py --config config/csu_cen0402.json --property-type flats --geography regions --size-group total --from-year 2019 --to-year 2025
```

The preparation step writes a filtered CSV to `data/processed/` and skips rolling three-year periods. It does not modify raw files.

## Use the generic API downloader

`src/api/downloader.py` can also run a generic request from a JSON config. A config can contain `name`, `url`, `method`, `headers`, `query_params`, `json_body` or `body_file`, `raw_dir`, `file_extension`, and a `selection` object for the manifest.

Example request config:

```json
{
  "name": "example_api",
  "url": "https://api.example.invalid/v1/data",
  "method": "GET",
  "query_params": {"period": "2025"},
  "headers": {"Accept": "application/json"},
  "raw_dir": "data/raw/example_api",
  "file_extension": ".json",
  "selection": {"period": "2025"},
  "timeout_seconds": 60
}
```

```powershell
python src/api/downloader.py --config config/my_api_request.json
```

Save the JSON example as a file such as `config/my_api_request.json` and replace its placeholder endpoint and request settings before running the command.

Both download paths use the Python standard library only.

## Tests

Tests cover module behavior with temporary files and mocked HTTP responses. They do not call the live API or change project data files.

```powershell
python -m unittest discover -s tests -v
```

## Data source and API documentation

- [DataStat](https://data.csu.gov.cz/)
- [DataStat API documentation](https://csu.gov.cz/zakladni-informace-pro-pouziti-api-datastatu)
