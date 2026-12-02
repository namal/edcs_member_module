"""Shared name and retirement-date calculations for forms and saved members."""

from calendar import monthrange
from datetime import date, timedelta
import re
from django.core.exceptions import ValidationError
from django.utils import timezone


def nic_identity(value):
    """Decode old YYDDD...V/X and new YYYYDDD... Sri Lankan NIC numbers.

    Day codes use a leap-year calendar, with 500 added for female cardholders.
    References: Sri Lanka LIFe personal-information standard and SAP's Sri Lanka
    national-ID validation rules. This does not verify the issuing authority's checksum.
    """
    value = (value or "").strip().upper()
    if re.fullmatch(r"\d{9}[VX]", value):
        year, encoded_day = 1900 + int(value[:2]), int(value[2:5])
    elif re.fullmatch(r"\d{12}", value):
        year, encoded_day = int(value[:4]), int(value[4:7])
    else:
        raise ValidationError(
            "Enter a Sri Lankan NIC: 9 digits followed by V/X, or 12 digits."
        )
    gender = "female" if encoded_day > 500 else "male"
    day = encoded_day - (500 if gender == "female" else 0)
    if not 1 <= day <= 366:
        raise ValidationError("The NIC contains an invalid birth-day code.")
    anchor = date(2000, 1, 1) + timedelta(days=day - 1)
    try:
        birth = date(year, anchor.month, anchor.day)
    except ValueError:
        raise ValidationError("The NIC contains an invalid date of birth.")
    if birth > timezone.localdate():
        raise ValidationError("The NIC contains a future date of birth.")
    return {"nic_no": value, "date_of_birth": birth, "gender": gender}


def short_name(full_name, title=""):
    parts = (full_name or "").split()
    if not parts:
        return ""
    name = " ".join([*(f"{part[0].upper()}." for part in parts[:-1]), parts[-1]])
    return f"{title} {name}".strip()


def retirement_date(birth_date, age=60):
    if birth_date is None:
        return None
    year = birth_date.year + age
    if year > 9999:
        raise ValidationError({"date_of_birth": "Enter a valid date of birth."})
    return birth_date.replace(
        year=year, day=min(birth_date.day, monthrange(year, birth_date.month)[1])
    )


def names_match(left, right):
    """Ignore spacing, punctuation and case when comparing abbreviated names."""
    normalize = lambda value: "".join(
        c for c in (value or "").casefold() if c.isalnum()
    )
    return normalize(left) == normalize(right)
