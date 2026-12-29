# US · AMS report

Market indicators · Python data pipeline for equity research

**Research use** — Align observation dates with fiscal quarters and check source definitions and revisions before comparing the series with company disclosures.

**Sources** — `marsapi.ams.usda.gov`

## Run locally

Use Python 3.11 from the repository root.

```sh
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
```

Copy `.env.example` to `.env` and supply your own provider credentials. Recognized variables are `AMS_API_KEY`. Keep the file private. Environment variables take precedence.

Use an authorized USDA Agricultural Marketing Service API key.

```sh
python run.py --check
python run.py
```

The first command prints the download plan without making requests. The second runs `us_ams_report.py`. It checks for populated files and reports how many were written. A first run may need to backfill historical data.

## Output

Tables go to `datasets/` and maps to `assets/`. The list below includes selected columns where available. Some files depend on source coverage.

- `US_AMS_REPORT_2829.csv` — report_date, sub_Group, commodity, item, yield, yield_unit, wtd_avg_price, price_unit …

## Reproducibility

Review the [source code](extractors/us_ams_report.py) for transformations and the [download plan](source.json) for required files. Preserve a dated local copy when comparing vintages. Source revisions can change prior periods. Generated files, caches and credentials are excluded from Git. Check the provider’s terms before redistributing data.

[Explore the research data portfolio](https://github.com/pedronipalhares/equity-research-data)
