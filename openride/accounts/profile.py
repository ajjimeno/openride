"""Rider profile fields. Measurements are stored in kg and cm. The labels shown are
accounts.profile.* in openride/locales; the English ones here document the fields."""
import re

from ..i18n import tr

NUMBERS = {
    "age": ("Age (years)", 1, 120),
    "weight_kg": ("Weight (kg)", 1, 500),
    "height_cm": ("Height (cm)", 30, 300),
    "ftp_w": ("Functional threshold power (W)", 1, 2500),
    "max_hr": ("Maximum heart rate (bpm)", 30, 300),
}
PLACES = {"country": "Country", "region": "State or region"}
CHOICES = {
    "units": ("Preferred units", {"metric": "Metric", "imperial": "Imperial"}),
    "avatar": ("Avatar", {"bike": "🚲 Bicycle", "mountain": "⛰ Mountain", "bolt": "⚡ Lightning", "flag": "🏁 Finish"}),
}
FIELDS = ("display_name", *NUMBERS, *PLACES, *CHOICES, "jersey_color", "sync_location")


def shared(user):
    """Only these fields may cross the app boundary. Age stays on the website."""
    return {k: user[k] for k in FIELDS if k not in ("age", "sync_location")
            and (k not in PLACES or user["sync_location"])}


def parse(form, clean_name):
    values, errors = {}, {}
    for key in FIELDS:
        raw = str(form.get(key, "")).strip()
        if key == "sync_location":
            values[key] = int(raw in ("yes", "1"))
            continue
        if key == "jersey_color":
            raw = (raw or "#ff6a13").lower()
            if not re.fullmatch(r"#[a-fA-F0-9]{6}", raw):
                errors[key] = tr("accounts.profile.errors.choose")
        elif key in NUMBERS:
            _, low, high = NUMBERS[key]
            if not raw:
                values[key] = None
                continue
            pattern = r"[0-9]{1,4}(?:\.[0-9])?" if key == "weight_kg" else r"[0-9]{1,4}"
            if re.fullmatch(pattern, raw):
                number = float(raw) if key == "weight_kg" else int(raw)
                if low <= number <= high:
                    values[key] = number
                    continue
            errors[key] = tr("accounts.profile.errors.range_decimal" if key == "weight_kg" else "accounts.profile.errors.range_whole",
                             low=low, high=high)
        elif key in CHOICES:
            raw = raw or next(iter(CHOICES[key][1]))
            if raw not in CHOICES[key][1]:
                errors[key] = tr("accounts.profile.errors.choose")
        else:
            raw = clean_name(raw)
            if key == "display_name" and not 2 <= len(raw) <= 40:
                errors[key] = tr("accounts.msg.name_length")
            elif len(raw) > 80:
                errors[key] = tr("accounts.profile.errors.too_long")
        values[key] = raw[:100]
    return values, errors
