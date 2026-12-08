"""Shared helpers for the Ozonetel CDR -> Google Sheets automation."""
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
# Ozonetel keeps only the latest 15 calendar days (today + 14 previous days).
MAX_API_DAYS_BACK = 14
DEFAULT_CATCHUP_DAYS = 5
TRANSIENT_HTTP_STATUS = {408, 429, 500, 502, 503, 504}

DATE_FORMATS = ("%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y")


def today_ist() -> date:
    """Today's date in India. Single place to patch in tests."""
    return datetime.now(IST).date()


def parse_date(value):
    """Parse the date formats seen in the CDR/sheet. Returns a date or None."""
    value = (value or "").strip().lstrip("'")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value[:10], fmt).date()
        except ValueError:
            pass
    return None


def catchup_days_from_env(raw):
    """CATCHUP_DAYS env value -> int in [0, MAX_API_DAYS_BACK - 1]. Bad values fall back to the default."""
    try:
        n = int(str(raw).strip())
    except (TypeError, ValueError):
        return DEFAULT_CATCHUP_DAYS
    return max(0, min(n, MAX_API_DAYS_BACK - 1))


def is_transient(exc) -> bool:
    """True for failures worth retrying: Google 429/5xx and network-level errors."""
    try:
        import gspread
        if isinstance(exc, gspread.exceptions.APIError):
            code = getattr(getattr(exc, "response", None), "status_code", None)
            return code in TRANSIENT_HTTP_STATUS
    except ImportError:  # pragma: no cover
        pass
    try:
        import requests
        if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
            return True
    except ImportError:  # pragma: no cover
        pass
    try:
        from google.auth.exceptions import TransportError
        if isinstance(exc, TransportError):
            return True
    except ImportError:  # pragma: no cover
        pass
    return isinstance(exc, (ConnectionError, TimeoutError))


def with_retry(fn, what, attempts=6, base=5, cap=60, sleep=None):
    """Run fn(), retrying transient errors with exponential backoff; log every retry."""
    sleep = sleep or time.sleep
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - re-raised unless transient
            if attempt == attempts or not is_transient(exc):
                raise
            wait = min(base * 2 ** (attempt - 1), cap)
            print(f"  ... {what} failed ({type(exc).__name__}: {exc}); "
                  f"retry {attempt}/{attempts - 1} in {wait}s", flush=True)
            sleep(wait)
