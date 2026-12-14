"""Manual profile exchange. Only allowlisted fields can enter or leave local settings."""
from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import replace

import aiohttp

from . import account, zones
from .accounts import profile
from .look import clean_look

MAPPING = {
    "display_name": "rider_name", "weight_kg": "rider_weight_kg", "ftp_w": "ftp_w",
    "max_hr": "max_hr", "units": "units", "height_cm": "rider_height_cm",
    "avatar": "rider_avatar", "country": "rider_country", "region": "rider_region",
}


def local_values(settings):
    values = {k: getattr(settings, name) for k, name in MAPPING.items()}
    values["jersey_color"] = clean_look(settings.look)["jersey"]["colors"][0]
    values["weight_kg"] = round(values["weight_kg"], 1)
    for k in ("height_cm", "max_hr"):
        values[k] = values[k] or None
    if values["units"] == "auto":
        values["units"] = None
    return values


def checked(values):
    """Filter settings the receiving app cannot use, including unsupported ranges."""
    def clean(text):
        return " ".join("".join(c for c in text if unicodedata.category(c)[0] != "C").split())

    parsed, errors = profile.parse({k: v for k, v in values.items() if v is not None}, clean)
    result = {}
    for key, value in values.items():
        if key not in MAPPING and key != "jersey_color":
            continue
        if key in errors or value in (None, "") or isinstance(value, (list, dict, bool)):
            continue
        if key == "weight_kg" and not 20 <= parsed[key] <= 250:
            continue
        if key == "ftp_w" and not 30 <= parsed[key] <= 2000:
            continue
        if key == "max_hr" and zones.check_settings({"max_hr": parsed[key]}):
            continue
        result[key] = parsed[key]
    return result


def preview_id(acc, local, remote):
    data = json.dumps([acc["sync_token"], local, remote], sort_keys=True, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def apply_local(settings, values):
    update = {MAPPING[k]: v for k, v in values.items() if k in MAPPING}
    if "jersey_color" in values:
        look = clean_look(settings.look)
        look["jersey"]["colors"][0] = values["jersey_color"]
        update["look"] = look
    candidate = replace(settings)
    candidate.update(update, strict=True)
    candidate.save()
    settings.update(update, strict=True)


async def exchange(acc, body=None):
    token = acc.get("sync_token", "")
    if not account.TOKEN.fullmatch(token):
        raise account.AccountError("Reconnect with profile permission")
    url = acc["url"] + "/api/profile"
    async with aiohttp.ClientSession(timeout=account.TIMEOUT) as http:
        async with http.request("GET" if body is None else "POST", url, json=body, allow_redirects=False,
                                headers={"Authorization": "Bearer " + token}) as r:
            if r.status == 409:
                raise ProfileChanged
            if r.status in (401, 403):
                raise account.AccountError("Reconnect with profile permission")
            r.raise_for_status()
            data = await r.json()
            if (r.status != 200 or not isinstance(data, dict) or data.get("id") != acc["id"]
                    or not isinstance(data.get("profile"), dict) or type(data.get("revision")) is not int):
                raise ValueError("Unexpected profile response")
            return data


class ProfileChanged(Exception):
    pass
