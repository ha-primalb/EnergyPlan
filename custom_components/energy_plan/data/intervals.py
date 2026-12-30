"""Pure transformations of cumulative Home Assistant meter readings."""
from datetime import datetime
from decimal import Decimal


def intervals(readings):
    """Return (timestamp, delta_kwh) from sorted (ISO timestamp, cumulative kWh).

    Reset or missing interval is explicitly skipped, never counted as zero cost.
    """
    previous = None
    for timestamp, value in readings:
        current = Decimal(str(value))
        when = datetime.fromisoformat(timestamp)
        if previous is not None:
            old_time, old_value = previous
            if when <= old_time:
                raise ValueError("Meter readings must be strictly chronological")
            if current >= old_value:
                yield timestamp, current - old_value
        previous = (when, current)
