"""Shared historical match archive identity and parsing helpers."""

from datetime import datetime, timezone

ARCHIVE = 'https://raw.githubusercontent.com/olbauday/FPL-Core-Insights/main/data'


def kickoff(value):
    timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    # The archive uses UTC without the suffix in some CSVs.
    return timestamp.replace(tzinfo=timezone.utc) if timestamp.tzinfo is None else timestamp


def integral(value):
    number = float(value)
    if not number.is_integer() or number < 0:
        raise ValueError('Expected nonnegative integer')
    return int(number)
