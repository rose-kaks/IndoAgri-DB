
"""
kcc.py — Kisan Call Centre Q&A loader.

Features:
1. Loads an existing local Kaggle CSV.
2. Automatically downloads the dataset if the CSV is missing or invalid.
3. Supports Kaggle's KAGGLE_API_TOKEN authentication.
4. Validates and cleans questions and answers.
5. Preserves the existing KCC JSON schema.
6. Never overwrites valid processed data with empty or invalid data.

Dataset:
https://www.kaggle.com/datasets/daskoushik/farmers-call-query-data-qa
"""

import os
import sys
import zipfile
import tempfile
import subprocess

from pathlib import Path
from io import BytesIO

import pandas as pd

from utils import (
    BASE_DIR,
    PROCESSED_DIR,
    cache_age_days,
    is_cache_fresh,
    log,
    save_json,
    utc_now,
)


# --------------------------------------------------
# CONFIGURATION
# --------------------------------------------------

RAW_DIR = BASE_DIR / "raw" / "kcc"
RAW_CSV = RAW_DIR / "questionsv4.csv"

OUTPUT_FILE = PROCESSED_DIR / "kcc" / "kcc_qa.json"

DATASET = "daskoushik/farmers-call-query-data-qa"

# KCC dataset updates infrequently.
MAX_CACHE_AGE_DAYS = 30


# --------------------------------------------------
# DOWNLOAD KAGGLE DATASET
# --------------------------------------------------

def download_kcc_dataset():
    """
    Download the KCC dataset using Kaggle CLI.

    Authentication:
        KAGGLE_API_TOKEN environment variable.

    Returns:
        CSV bytes if successful, otherwise None.
    """

    token = os.getenv("KAGGLE_API_TOKEN")

    if not token:
        log.error(
            "KAGGLE_API_TOKEN is missing. "
            "Configure it in GitHub Actions Secrets."
        )
        return None

    log.info("Downloading KCC dataset from Kaggle...")

    with tempfile.TemporaryDirectory() as temp_dir:

        command = [
            sys.executable,
            "-m",
            "kaggle",
            "datasets",
            "download",
            "-d",
            DATASET,
            "-p",
            temp_dir,
            "--force",
        ]

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=300,
            )

            if result.returncode != 0:
                log.error(
                    "Kaggle download failed: "
                    f"{result.stderr[-2000:]}"
                )
                return None

        except subprocess.TimeoutExpired:
            log.error("Kaggle dataset download timed out.")
            return None

        except Exception as err:
            log.error(f"Could not execute Kaggle CLI: {err}")
            return None

        # Locate downloaded ZIP.
        zip_files = list(Path(temp_dir).glob("*.zip"))

        if not zip_files:
            log.error("Kaggle download did not produce a ZIP file.")
            return None

        try:
            with zipfile.ZipFile(zip_files[0], "r") as archive:

                # Find questionsv4.csv, including nested directories.
                csv_files = [
                    name
                    for name in archive.namelist()
                    if Path(name).name.lower() == "questionsv4.csv"
                ]

                if not csv_files:
                    log.error(
                        "questionsv4.csv not found in Kaggle archive. "
                        f"Available files: {archive.namelist()[:20]}"
                    )
                    return None

                csv_bytes = archive.read(csv_files[0])

                if not csv_bytes:
                    log.error("Downloaded KCC CSV is empty.")
                    return None

                log.info("KCC CSV downloaded successfully.")

                return csv_bytes

        except zipfile.BadZipFile:
            log.error("Downloaded Kaggle archive is not a valid ZIP.")
            return None

        except Exception as err:
            log.error(f"Failed to extract KCC dataset: {err}")
            return None


# --------------------------------------------------
# VALIDATE AND CLEAN DATASET
# --------------------------------------------------

def validate_and_clean(df):
    """
    Validate the required columns and clean Q&A records.
    """

    # Normalize column names.
    df.columns = [
        str(column).strip().lower().lstrip("\ufeff")
        for column in df.columns
    ]

    required_columns = {"questions", "answers"}

    if not required_columns.issubset(set(df.columns)):
        raise ValueError(
            "CSV must contain 'questions' and 'answers' columns. "
            f"Found: {list(df.columns)}"
        )

    # Remove rows with missing questions or answers.
    df = df.dropna(
        subset=["questions", "answers"]
    ).copy()

    # Normalize text.
    df["questions"] = df["questions"].astype(str).str.strip()
    df["answers"] = df["answers"].astype(str).str.strip()

    # Remove empty records.
    df = df[
        (df["questions"] != "")
        & (df["answers"] != "")
    ]

    if df.empty:
        raise ValueError("No valid KCC question-answer pairs found.")

    return df


# --------------------------------------------------
# LOAD LOCAL DATASET
# --------------------------------------------------

def load_local_dataset():
    """
    Load the locally cached CSV.

    Returns:
        DataFrame if readable, otherwise None.
    """

    if not RAW_CSV.exists():
        log.warning(f"Local KCC CSV not found: {RAW_CSV}")
        return None

    log.info(f"Loading local KCC dataset: {RAW_CSV}")

    try:
        return pd.read_csv(
            RAW_CSV,
            encoding="utf-8-sig"
        )

    except Exception as err:
        log.warning(f"Could not read local KCC CSV: {err}")
        return None


# --------------------------------------------------
# MAIN FETCH FUNCTION
# --------------------------------------------------

def fetch_kcc(force: bool = False):
    """
    Load KCC Q&A dataset and save processed JSON.

    Workflow:
        1. Check processed JSON cache.
        2. Try loading local CSV.
        3. If unavailable or invalid, download from Kaggle.
        4. Validate and clean records.
        5. Cache downloaded CSV.
        6. Save processed JSON.
    """

    # Check existing processed data.
    if not force and is_cache_fresh(
        OUTPUT_FILE,
        MAX_CACHE_AGE_DAYS
    ):
        age = cache_age_days(OUTPUT_FILE)

        log.info(
            f"KCC data is fresh ({age:.1f} days old). "
            "Skipping fetch. Use force=True to override."
        )
        return

    log.info("Starting KCC dataset acquisition...")

    df = None
    downloaded_bytes = None

    # --------------------------------------------------
    # STEP 1: Try local CSV
    # --------------------------------------------------

    local_df = load_local_dataset()

    if local_df is not None:

        try:
            df = validate_and_clean(local_df)

            log.info(
                f"Loaded {len(df)} valid KCC records from local CSV."
            )

        except Exception as err:
            log.warning(
                f"Local KCC dataset validation failed: {err}"
            )
            df = None

    # --------------------------------------------------
    # STEP 2: Download from Kaggle if needed
    # --------------------------------------------------

    if df is None:

        log.info("Attempting automatic KCC dataset download...")

        downloaded_bytes = download_kcc_dataset()

        if downloaded_bytes is None:
            log.error(
                "KCC acquisition failed. "
                "Existing processed JSON will be preserved."
            )
            return

        try:
            downloaded_df = pd.read_csv(
                BytesIO(downloaded_bytes),
                encoding="utf-8-sig"
            )

            df = validate_and_clean(downloaded_df)

        except Exception as err:
            log.error(
                f"Downloaded KCC dataset validation failed: {err}"
            )
            return

    # --------------------------------------------------
    # STEP 3: Verify records
    # --------------------------------------------------

    records = df.to_dict(orient="records")

    if not records:
        log.error(
            "KCC dataset contains zero valid records. "
            "Existing processed JSON will be preserved."
        )
        return

    log.info(f"Validated {len(records)} KCC Q&A pairs.")

    # --------------------------------------------------
    # STEP 4: Cache downloaded CSV
    # --------------------------------------------------

    if downloaded_bytes is not None:

        try:
            RAW_DIR.mkdir(parents=True, exist_ok=True)

            temp_csv = RAW_CSV.with_name(
                RAW_CSV.name + ".tmp"
            )

            temp_csv.write_bytes(downloaded_bytes)
            temp_csv.replace(RAW_CSV)

            log.info(f"KCC CSV cached at: {RAW_CSV}")

        except Exception as err:
            log.warning(
                f"Could not cache downloaded KCC CSV: {err}"
            )

    # --------------------------------------------------
    # STEP 5: Save processed JSON
    # --------------------------------------------------

    output_data = {
        "source": "Kaggle — Farmers Call Query (KCC) Data",
        "data_type": "kcc_qa",
        "fetched_at": utc_now(),
        "total_qa": len(records),
        "kcc_transcripts": records,
    }

    try:
        save_json(OUTPUT_FILE, output_data)

        log.info(
            f"KCC data saved successfully → {OUTPUT_FILE}"
        )
        log.info(
            f"Total KCC question-answer pairs: {len(records)}"
        )

    except Exception as err:
        log.error(f"Failed to save KCC JSON: {err}")


# --------------------------------------------------
# ENTRY POINT
# --------------------------------------------------

if __name__ == "__main__":
    fetch_kcc(force=True)
