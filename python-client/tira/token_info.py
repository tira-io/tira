"""Describes an api key for `tira-cli login`."""

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

SCOPE_LABELS = {
    "*": "Everything (a login session)",
    "datasets:read": "Read datasets",
    "datasets:write": "Change datasets",
    "jobs:write": "Report on running jobs",
    "organizations:read": "Read organizations",
    "organizations:write": "Change organizations",
    "reviews:read": "Read reviews",
    "reviews:write": "Write reviews",
    "runs:read": "Read runs",
    "runs:write": "Change runs",
    "software:read": "Read software",
    "software:run": "Run software",
    "software:write": "Change software",
    "tasks:read": "Read tasks",
    "tasks:write": "Change tasks",
    "users:read": "Read your account",
}
EXPIRES_SOON = timedelta(days=7)


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def describe_duration(duration: timedelta) -> str:
    seconds = int(duration.total_seconds())
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size:
            amount = seconds // size
            return f"{amount} {unit}{'' if amount == 1 else 's'}"
    return "less than a minute"


def expires_in(token: Dict[str, Any], now: Optional[datetime] = None) -> timedelta:
    return parse_time(token["expiresAt"]) - (now or datetime.now(timezone.utc))


def token_as_json(server: str, token: Dict[str, Any], now: Optional[datetime] = None) -> str:
    remaining = expires_in(token, now)
    return json.dumps({"server": server, "valid": True, **token, "expiresInSeconds": int(remaining.total_seconds())})


def token_as_text(server: str, token: Dict[str, Any], now: Optional[datetime] = None) -> str:
    """The api key is never part of it: the server does not send it again, and the client must not print it."""
    remaining = expires_in(token, now)
    groups: List[str] = token.get("groups")  # type: ignore[assignment]
    lines = [
        ("Server", server),
        ("Signed in as", token["owner"]),
        ("Key", f'"{token["name"]}" (valid)'),
        ("Permissions", ", ".join(SCOPE_LABELS.get(s, s) for s in token["scopes"])),
        ("Groups", "all of the user" if groups is None else (", ".join(groups) or "none")),
        ("Limited to", ", ".join(token.get("limitedTo") or []) or "nothing"),
        ("Created", parse_time(token["createdAt"]).date().isoformat()),
        ("Expires", f'{parse_time(token["expiresAt"]).date().isoformat()} (in {describe_duration(remaining)})'),
    ]
    text = "\n".join(f"{name + ':':<14}{value}" for name, value in lines)
    if remaining < EXPIRES_SOON:
        text += "\nWarning: this key expires soon. Create a new one at https://www.tira.io/api-keys."
    return text
