"""Manual profile exchange. Only allowlisted fields can enter or leave local settings."""
from __future__ import annotations

import hashlib
import json
import unicodedata
from dataclasses import replace

import aiohttp

from . import account, zones
from .accounts import profile
from .look import HEIGHT_MAX, HEIGHT_MIN, clean_look

ROAD_NAME = 24   # the longest name shown on the road (group rides, races, pacers)

MAPPING = {
    "display_name": "rider_name", "weight_kg": "rider_weight_kg", "ftp_w": "ftp_w",
    "max_hr": "max_hr", "units": "units",
    "avatar": "rider_avatar", "country": "rider_country", "region": "rider_region",
}


def local_values(settings):
    values = {k: getattr(settings, name) for k, name in MAPPING.items()}
    look = clean_look(settings.look)
    values["jersey_color"] = look["jersey"]["colors"][0]
    # one height: the rider's body in the look editor (metres), which also sizes the 3D rider
    values["height_cm"] = round(look["body"]["height"] * 100)
    values["weight_kg"] = round(values["weight_kg"], 1)
    values["max_hr"] = values["max_hr"] or None
    if values["units"] == "auto":
        values["units"] = None
    return values


def remote_values(online):
    """The online profile as this app would hold it: names cut to the road's length, so a
    longer online name does not show as a difference that pulling can never settle."""
    values = dict(online)
    if isinstance(values.get("display_name"), str):
        values["display_name"] = values["display_name"][:ROAD_NAME].strip()
    return values


def checked(values):
    """Filter settings the receiving app cannot use, including unsupported ranges."""
    def clean(text):
        return " ".join("".join(c for c in text if unicodedata.category(c)[0] != "C").split())

    parsed, errors = profile.parse({k: v for k, v in values.items() if v is not None}, clean)
    result = {}
    for key, value in values.items():
        if key not in MAPPING and key not in ("jersey_color", "height_cm"):
            continue
        if key in errors or value in (None, "") or isinstance(value, (list, dict, bool)):
            continue
        if key == "weight_kg" and not 20 <= parsed[key] <= 250:
            continue
        if key == "ftp_w" and not 30 <= parsed[key] <= 2000:
            continue
        if key == "height_cm" and not HEIGHT_MIN <= parsed[key] / 100 <= HEIGHT_MAX:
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
    if "rider_name" in update:
        update["rider_name"] = str(update["rider_name"])[:ROAD_NAME].strip()
    if "jersey_color" in values or "height_cm" in values:
        look = clean_look(settings.look)
        if "jersey_color" in values:
            look["jersey"]["colors"][0] = values["jersey_color"]
        if "height_cm" in values:
            look["body"]["height"] = round(values["height_cm"] / 100, 2)
        update["look"] = clean_look(look)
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
