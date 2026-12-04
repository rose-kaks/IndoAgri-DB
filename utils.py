
import os
import json
import time
import hashlib
import logging

from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Dict, Any

import requests


# ============================================================
# DIRECTORIES
# ============================================================

BASE_DIR = Path("./data")
RAW_DIR = BASE_DIR / "raw"
PROCESSED_DIR = BASE_DIR / "processed"
METADATA_DIR = BASE_DIR / "metadata"

FETCH_STATUS_FILE = METADATA_DIR / "fetch_status.json"
CONFIG_FILE = Path("./config.json")


# ============================================================
# HTTP CONFIGURATION
# ============================================================

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    )
}

RETRYABLE_STATUS_CODES = {
    408, 429, 500, 502, 503, 504
}


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(message)s",
    datefmt="%H:%M:%S"
)

log = logging.getLogger("agri_rag")


# ============================================================
# API KEY MANAGEMENT
# ============================================================

def load_api_key(
    key_name: str = "AGMARKNET_API_KEY"
) -> str:

    env_key = os.getenv(key_name)

    if env_key:
        return env_key.strip()

    if CONFIG_FILE.exists():
        try:
            cfg = json.loads(
                CONFIG_FILE.read_text(encoding="utf-8")
            )

            return cfg.get(key_name, "").strip()

        except Exception as err:
            log.warning(
                f"Failed to read config.json: {err}"
            )

    return ""


# ============================================================
# TIME UTILITIES
# ============================================================

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def content_hash(text: str) -> str:
    return hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()[:12]


# ============================================================
# DIRECTORY MANAGEMENT
# ============================================================

def ensure_dirs():

    RAW_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    METADATA_DIR.mkdir(parents=True, exist_ok=True)


# ============================================================
# ATOMIC FILE WRITING
# ============================================================

def _atomic_write_text(path: Path, content: str):

    path.parent.mkdir(parents=True, exist_ok=True)

    temp_path = path.with_name(path.name + ".tmp")

    try:
        temp_path.write_text(
            content,
            encoding="utf-8"
        )

        temp_path.replace(path)

    finally:
        if temp_path.exists():
            temp_path.unlink()


# ============================================================
# HTTP REQUEST WITH RETRIES
# ============================================================

def safe_get(
    url: str,
    params: Optional[Dict] = None,
    timeout: int = 30,
    retries: int = 3
) -> Optional[Any]:

    for idx in range(retries + 1):

        attempt = idx + 1

        try:

            response = requests.get(
                url,
                headers=HEADERS,
                params=params,
                timeout=timeout
            )

            # Successful response
            if 200 <= response.status_code < 300:
                return response

            status = response.status_code

            # Non-retryable client errors
            if status not in RETRYABLE_STATUS_CODES:

                log.error(
                    f"Non-retryable HTTP {status} "
                    f"for {url}"
                )

                return None

            log.warning(
                f"Attempt {attempt}/{retries + 1}: "
                f"HTTP {status} for {url}"
            )

            # Respect Retry-After for rate limiting
            retry_after = response.headers.get(
                "Retry-After"
            )

            try:
                delay = float(retry_after) if retry_after else (
                    1.5 * (2 ** idx)
                )
            except (ValueError, TypeError):
                delay = 1.5 * (2 ** idx)

        except requests.exceptions.Timeout as err:

            log.warning(
                f"Attempt {attempt}/{retries + 1}: "
                f"Request timeout: {err}"
            )

            delay = 1.5 * (2 ** idx)

        except requests.exceptions.ConnectionError as err:

            log.warning(
                f"Attempt {attempt}/{retries + 1}: "
                f"Connection failed: {err}"
            )

            delay = 1.5 * (2 ** idx)

        except requests.exceptions.RequestException as err:

            log.error(
                f"Request error for {url}: {err}"
            )

            return None

        if idx < retries:

            log.info(
                f"Retrying in {delay:.1f} seconds..."
            )

            time.sleep(delay)

    log.error(
        f"All {retries + 1} attempts failed for {url}"
    )

    return None


# ============================================================
# FETCH METADATA
# ============================================================

def _cache_key(path: Path) -> str:

    try:

        return str(
            path.resolve().relative_to(
                BASE_DIR.resolve()
            )
        ).replace("\\", "/")

    except ValueError:

        return str(path).replace("\\", "/")


def _load_fetch_status() -> dict:

    if not FETCH_STATUS_FILE.exists():
        return {}

    try:

        return json.loads(
            FETCH_STATUS_FILE.read_text(
                encoding="utf-8"
            )
        )

    except Exception as err:

        log.warning(
            f"Failed to read fetch metadata: {err}"
        )

        return {}


def _save_fetch_status(status: dict):

    METADATA_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    _atomic_write_text(
        FETCH_STATUS_FILE,
        json.dumps(status, indent=2)
    )


def _record_fetch(path: Path):

    status = _load_fetch_status()

    status[_cache_key(path)] = utc_now()

    _save_fetch_status(status)


# ============================================================
# JSON STORAGE
# ============================================================

def save_json(path: Path, obj: Any):

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    content = json.dumps(
        obj,
        indent=2,
        ensure_ascii=False
    )

    # Write complete JSON before replacing old file
    _atomic_write_text(path, content)

    # Record fetch only after successful file replacement
    _record_fetch(path)

    log.info(f"JSON saved: {path}")


# ============================================================
# CACHE MANAGEMENT
# ============================================================

def cache_age_days(path: Path) -> float:

    if not path.exists():
        return -1.0

    ts = _load_fetch_status().get(
        _cache_key(path)
    )

    # Fallback to JSON timestamp
    if not ts:

        try:

            ts = json.loads(
                path.read_text(
                    encoding="utf-8"
                )
            ).get("fetched_at")

        except Exception:
            ts = None

    if not ts:
        return 1e9

    try:

        dt = datetime.fromisoformat(ts)

        if dt.tzinfo is None:

            dt = dt.replace(
                tzinfo=timezone.utc
            )

        age = (
            datetime.now(timezone.utc) - dt
        ).total_seconds() / 86400

        return age

    except Exception:

        return 1e9


def is_cache_fresh(
    path: Path,
    max_age_days: float
) -> bool:

    age = cache_age_days(path)

    return 0 <= age < max_age_days
