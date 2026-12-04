
from utils import (
    PROCESSED_DIR,
    load_api_key,
    safe_get,
    save_json,
    utc_now,
    is_cache_fresh,
    cache_age_days,
    log
)

# ============================================================
# CONFIGURATION
# ============================================================

OUTPUT_FILE = (
    PROCESSED_DIR
    / "agmarknet"
    / "agmarknet_today.json"
)

MAX_CACHE_AGE_DAYS = 1

API_URL = (
    "https://api.data.gov.in/resource/"
    "9ef84268-d588-465a-a308-a864a43d0070"
)

PAGE_SIZE = 1000


# ============================================================
# FETCH COMPLETE AGMARKNET DATASET
# ============================================================

def fetch_agmarknet_complete(force: bool = False):

    # 1. Check cache
    if not force and is_cache_fresh(
        OUTPUT_FILE,
        MAX_CACHE_AGE_DAYS
    ):

        age = cache_age_days(OUTPUT_FILE)

        log.info(
            f"Agmarknet data is fresh ({age:.1f} days old). "
            "Skipping fetch. Use force=True to override."
        )
        return

    log.info(
        "Fetching complete Agmarknet dataset "
        "via Data.gov.in API..."
    )

    # 2. Load API key
    api_key = load_api_key("AGMARKNET_API_KEY")

    if not api_key:
        log.error(
            "API key missing. Set AGMARKNET_API_KEY "
            "in environment or config.json."
        )
        return

    # 3. Initialize pagination
    curr_offset = 0
    all_records = []
    fetch_failed = False
    total_reported = None

    # 4. Fetch records in batches
    while True:

        params = {
            "api-key": api_key,
            "format": "json",
            "limit": PAGE_SIZE,
            "offset": curr_offset
        }

        log.info(
            f"Fetching records {curr_offset} to "
            f"{curr_offset + PAGE_SIZE - 1}..."
        )

        response = safe_get(
            API_URL,
            params=params,
            timeout=30,
            retries=3
        )

        # Stop if API request fails
        if response is None:

            log.error(
                f"Failed batch at offset {curr_offset}. "
                "Aborting fetch."
            )

            fetch_failed = True
            break

        # 5. Parse API response
        try:

            response.raise_for_status()

            raw_data = response.json()

            if not isinstance(raw_data, dict):
                raise ValueError(
                    "Unexpected API response format."
                )

            if total_reported is None:
                total_reported = raw_data.get("total")

            records = raw_data.get("records")

            if not isinstance(records, list):
                raise ValueError(
                    "API response does not contain "
                    "a valid records list."
                )

            if not records:

                log.info(
                    "No more Agmarknet records found."
                )
                break

            # 6. Normalize records
            batch_fetched_at = utc_now()

            for row in records:

                all_records.append({

                    "state": row.get("state"),

                    "district": row.get("district"),

                    "market": row.get("market"),

                    "commodity": row.get("commodity"),

                    "variety": row.get("variety"),

                    "min_price": row.get("min_price"),

                    "max_price": row.get("max_price"),

                    "modal_price": row.get("modal_price"),

                    "arrival_date": row.get("arrival_date"),

                    "fetched_at": batch_fetched_at

                })

            log.info(
                f"Fetched {len(records)} records. "
                f"Total collected: {len(all_records)}"
            )

            # 7. Move to next page
            curr_offset += len(records)

            if len(records) < PAGE_SIZE:

                log.info(
                    "Last Agmarknet batch reached."
                )
                break

        except Exception as err:

            log.error(
                f"Failed to process batch at "
                f"offset {curr_offset}: {err}"
            )

            fetch_failed = True
            break

    # ========================================================
    # 8. VALIDATE BEFORE SAVING
    # ========================================================

    if fetch_failed:

        log.error(
            f"Agmarknet fetch incomplete. "
            f"Collected {len(all_records)} records. "
            "Previous dataset preserved."
        )
        return

    if not all_records:

        log.warning(
            "No Agmarknet records fetched. "
            "Previous dataset preserved."
        )
        return

    # ========================================================
    # 9. SAVE COMPLETE DATASET
    # ========================================================

    rec_data = {

        "source": "Data.gov.in (Agmarknet API)",

        "data_type": "mandi_prices",

        "fetched_at": utc_now(),

        "total_count": len(all_records),

        "api_reported_total": total_reported,

        "records": all_records

    }

    save_json(
        OUTPUT_FILE,
        rec_data
    )

    log.info(
        f"Agmarknet saved -> {OUTPUT_FILE} "
        f"({len(all_records)} total records)"
    )
