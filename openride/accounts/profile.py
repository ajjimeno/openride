"""Rider profile fields. Measurements are stored in kg and cm."""
import re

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
FIELDS = ("display_name", *NUMBERS, *PLACES, *CHOICES)


def parse(form, clean_name):
    values, errors = {}, {}
    for key in FIELDS:
        raw = str(form.get(key, "")).strip()
        if key in NUMBERS:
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
            errors[key] = f"Enter a value from {low} to {high}." + (
                " Use at most one decimal place." if key == "weight_kg" else " Use whole numbers.")
        elif key in CHOICES:
            raw = raw or next(iter(CHOICES[key][1]))
            if raw not in CHOICES[key][1]:
                errors[key] = "Choose one of the listed options."
        else:
            raw = clean_name(raw)
            if key == "display_name" and not 2 <= len(raw) <= 40:
                errors[key] = "Enter a name of 2 to 40 characters."
            elif len(raw) > 80:
                errors[key] = "Use at most 80 characters."
        values[key] = raw[:100]
    return values, errors
