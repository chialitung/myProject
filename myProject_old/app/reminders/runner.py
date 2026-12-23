"""Beijing day boundaries for delivery deduplication across ledgers."""

from datetime import datetime, time, timedelta

from .rules import MAIL_TIMEZONE, zone
from .storage import stamp


def _mail_day_bounds(day):
    # An older ledger can label the same instant with a different business date.
    # Preserve that label and also guard the actual accepted instant in Beijing.
    midnight = datetime.combine(day, time.min, zone(MAIL_TIMEZONE))
    return stamp(midnight), stamp(midnight + timedelta(days=1))
