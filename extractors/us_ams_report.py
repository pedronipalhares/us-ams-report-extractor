"""
USDA AMS Report Data Extractor

This module fetches and processes USDA Agricultural Marketing Service (AMS) report data.
"""

import os
import sys
import asyncio
import aiohttp
import pandas as pd
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict, Optional
import logging
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from dotenv import load_dotenv
from import_utils import get_datasets_dir

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from offline_io import track_run, record_series  # noqa: E402

load_dotenv(__import__('pathlib').Path(__file__).resolve().parents[1] / '.env')
DATASETS_DIR = str(get_datasets_dir())

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# API Configuration
API_KEY = os.getenv('AMS_API_KEY')
if not API_KEY:
    raise ValueError("AMS_API_KEY environment variable must be set in .env file")
BASE_URL = 'https://marsapi.ams.usda.gov/services/v1.2/reports'

# Output directory configuration
os.makedirs(DATASETS_DIR, exist_ok=True)

async def fetch_report_async(session: aiohttp.ClientSession, 
                           report_number: str = '2829', 
                           start_date: Optional[str] = None, 
                           end_date: Optional[str] = None) -> Optional[Dict]:
    """
    Fetch report from USDA AMS API using a date range asynchronously
    """
    try:
        # Format the date range
        if not start_date or not end_date:
            end_date = datetime.now().strftime('%m/%d/%Y')
            start_date = (datetime.now() - timedelta(days=30)).strftime('%m/%d/%Y')
        
        date_param = f"report_begin_date={start_date}:{end_date}"
        url = f"{BASE_URL}/{report_number}?q={date_param}&allSections=true"
        
        logger.info(f"Fetching reports for date range: {start_date} to {end_date}")
        
        auth = aiohttp.BasicAuth(API_KEY, '')
        async with session.get(url, auth=auth) as response:
            if response.status == 200:
                return await response.json()
            else:
                logger.error(f"Error fetching report: {response.status}")
                logger.error(await response.text())
                return None
    except Exception as e:
        logger.error(f"Exception while fetching report: {e}")
        return None

def process_report_data(report_data: Dict) -> List[Dict]:
    """
    Process the report data into a list of records
    """
    all_results = []
    
    try:
        # Process each section in the report
        for section in report_data:
            if 'results' in section:
                all_results.extend(section['results'])
    except Exception as e:
        logger.error(f"Error processing report data: {e}")
    
    return all_results

def save_to_csv(data: List[Dict], report_number: str) -> None:
    """
    Save the combined data to CSV with proper encoding handling
    """
    if not data:
        logger.warning("No data to save")
        return
    
    try:
        df = pd.DataFrame(data)
        
        # Keep only specific columns
        columns_to_keep = ['report_date', 'sub_Group', 'commodity', 'item', 'yield', 'yield_unit', 'wtd_avg_price', 'price_unit','value']
        df = df[columns_to_keep]
        
        # Filter out rows where commodity is empty, null, or whitespace
        original_rows = len(df)
        df = df[df['commodity'].notna() & (df['commodity'].str.strip() != '')]
        filtered_rows = len(df)
        rows_removed = original_rows - filtered_rows
        
        logger.info(f"\nFiltering Summary:")
        logger.info(f"Original rows: {original_rows}")
        logger.info(f"Rows after filtering: {filtered_rows}")
        logger.info(f"Rows removed (empty commodities): {rows_removed}")
        
        # Sort by report_date
        if 'report_date' in df.columns:
            df['report_date'] = pd.to_datetime(df['report_date'])
            df = df.sort_values('report_date')
            df['report_date'] = df['report_date'].dt.strftime('%m/%d/%Y')
        
        # Save with proper encoding
        output_file = os.path.join(DATASETS_DIR, f'US_AMS_REPORT_{report_number}.csv')
        df.to_csv(output_file, index=False, encoding='utf-8-sig')
        
        logger.info(f"\nReport Summary:")
        logger.info(f"Total records: {len(df)}")
        logger.info(f"Date range: {df['report_date'].min()} to {df['report_date'].max()}")
        logger.info(f"Number of unique dates: {df['report_date'].nunique()}")
        
        logger.info("\nCommodities in the report:")
        logger.info(df['commodity'].value_counts().to_string())
            
        # Add summary by year
        logger.info("\nRecords by year:")
        df['year'] = pd.to_datetime(df['report_date']).dt.year
        logger.info(df.groupby('year').size().to_string())
        
        logger.info(f"\nData saved to {output_file}")
        
    except Exception as e:
        logger.error(f"Error saving data to CSV: {e}")

def _ams_2829_to_long(df: pd.DataFrame) -> pd.DataFrame:
    """Project AMS 2829 (cattle drop value) to long (date, value, dims).

    Emits one Offline row per (upstream-row × metric) so all three numeric
    columns coexist on the same (date, sub_Group, commodity, item) key:
      - metric='credit'  -> byproduct credit ($/cwt of carcass; AMS feed's `value`)
      - metric='price'   -> weighted-average price ($/cwt of byproduct; `wtd_avg_price`)
      - metric='yield'   -> byproduct yield (lbs/cwt of carcass; `yield`)
    Dashboards filter via dims_filter={"metric": "<name>", ...}.
    """
    if "report_date" not in df.columns:
        return pd.DataFrame(columns=["date", "value", "dims"])
    base_dim_cols = [
        c for c in ("sub_Group", "commodity", "item", "yield_unit", "price_unit")
        if c in df.columns
    ]

    base = df.copy()
    base["date"] = pd.to_datetime(base["report_date"], errors="coerce").dt.date
    base = base.dropna(subset=["date"])
    if base.empty:
        return pd.DataFrame(columns=["date", "value", "dims"])

    if base_dim_cols:
        base_dims_series = base[base_dim_cols].astype(str).apply(
            lambda r: {c: (None if v in ("nan", "None") else v) for c, v in r.items()},
            axis=1,
        )
    else:
        base_dims_series = pd.Series([{}] * len(base), index=base.index)

    metrics = {
        "credit": "value",
        "price":  "wtd_avg_price",
        "yield":  "yield",
    }

    frames = []
    for metric_name, src_col in metrics.items():
        if src_col not in base.columns:
            continue
        sub = pd.DataFrame({
            "date":  base["date"].values,
            "value": pd.to_numeric(base[src_col], errors="coerce").values,
            "_dims": base_dims_series.values,
        })
        sub = sub.dropna(subset=["value"])
        if sub.empty:
            continue
        sub["dims"] = sub["_dims"].map(lambda d: {**d, "metric": metric_name})
        frames.append(sub[["date", "value", "dims"]])

    if not frames:
        return pd.DataFrame(columns=["date", "value", "dims"])
    return pd.concat(frames, ignore_index=True)


async def main():
    report_number = '2829'
    start_date = '01/01/2020'
    end_date = datetime.now().strftime('%m/%d/%Y')
    
    # Configure aiohttp session
    async with aiohttp.ClientSession() as session:
        try:
            # Fetch report data with date range
            report_data = await fetch_report_async(
                session,
                report_number=report_number,
                start_date=start_date,
                end_date=end_date
            )
            
            if report_data:
                # Process and save data using ThreadPoolExecutor for CPU-bound tasks
                with ThreadPoolExecutor() as executor:
                    # Process report data
                    all_results = await asyncio.get_event_loop().run_in_executor(
                        executor,
                        process_report_data,
                        report_data
                    )
                    
                    if all_results:
                        # Save to CSV
                        await asyncio.get_event_loop().run_in_executor(
                            executor,
                            partial(save_to_csv, all_results, report_number)
                        )
            
        except Exception as e:
            logger.error(f"Error in main execution: {e}")

def run():
    """Sync entry wrapping the async pipeline with track_run + compatibility conversion."""
    with track_run("us_ams_report") as stats:
        asyncio.run(main())
        csv_path = Path(DATASETS_DIR) / "US_AMS_REPORT_2829.csv"
        if not csv_path.exists():
            logger.warning("US_AMS_REPORT_2829.csv not found after run; skipping offline compatibility")
            return
        df = pd.read_csv(csv_path, low_memory=False)
        long = _ams_2829_to_long(df)
        result = record_series(long, series_id="US_AMS_REPORT_2829", run_id=stats["run_id"])
        stats["rows_written"] += result.rows_written
        stats["rows_added"]   += result.rows_added
        stats["rows_revised"] += result.rows_revised
        logger.info(
            f"Compatibility hook: processed {result.rows_written}, "
            f"added {result.rows_added}, revised {result.rows_revised}"
        )


if __name__ == "__main__":
    run() 