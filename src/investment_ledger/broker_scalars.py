"""Wire format limits for signed, fixed-precision closing statements."""

import re
from datetime import datetime, timezone
from decimal import ROUND_HALF_EVEN, Decimal


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch("[A-Za-z0-9_-][A-Za-z0-9_.:-]{0,79}", value):
        raise ValueError("opaque id required")
    return value


def integer(value, signed=True):
    if not isinstance(value, str) or not re.fullmatch("0|-?[1-9][0-9]{0,21}", value):
        raise ValueError("expected integer minor units")
    result = int(value)
    if not signed and result < 0:
        raise ValueError("nonnegative value required")
    return result


def decimal(value, scale=8):
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"(?:0|[1-9][0-9]{0,13})(?:\.[0-9]{1,%d})?" % scale, value)
        or Decimal(value) <= 0
    ):
        raise ValueError("expected positive decimal string within precision")
    return Decimal(value)


def instant(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
        value,
    ):
        raise ValueError("offset-aware instant required")
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def utc(value):
    return value.isoformat().replace("+00:00", "Z")


def rounded(value):
    return int(value.to_integral_value(rounding=ROUND_HALF_EVEN))
