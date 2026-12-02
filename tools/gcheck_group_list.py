"""Offline-only model for the NetHome Plus gcheck group-list request.

Evidence: APK audit runs 46813272617 and 46821031941.
The inner applianceId JSON and BasePath.serviceUrl are established.
The outer transport, proType value, /new route selection and session compatibility
are not yet verified. This module cannot send a cloud request or start a check.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re

from cloud_new_transport import _encrypt_text

GROUP_LIST_ROUTE = "/orac-check/gcheck/gid/list"
MAX_GROUPS = 256


@dataclass(frozen=True, repr=False)
class GroupListParts:
    """The two independent JSON parts before the SDK transport wraps them."""
    service_json: str
    request_json: str

    def __repr__(self):
        return "GroupListParts(<redacted>)"


def group_list_parts(appliance_id: str) -> GroupListParts:
    """Build only the fixed list route; never accept arbitrary diagnostic URLs."""
    if (type(appliance_id) is not str
            or re.fullmatch(r"[1-9][0-9]{0,19}", appliance_id) is None):
        raise ValueError("Invalid appliance ID")
    return GroupListParts(
        json.dumps({"serviceUrl": GROUP_LIST_ROUTE}, separators=(",", ":")),
        json.dumps({"applianceId": appliance_id}, separators=(",", ":")),
    )


def candidate_cbc_data(appliance_id: str, *, key: bytes, iv: bytes) -> str:
    """Offline candidate using the existing /new client's CBC implementation.

    Not a claim that the APK uses this precise cipher or these session keys.
    No session creation, HTTP request, or active diagnostic is implemented.
    """
    if type(key) is not bytes or len(key) not in (16, 24, 32):
        raise ValueError("Invalid AES key length")
    if type(iv) is not bytes or len(iv) != 16:
        raise ValueError("Invalid AES IV length")
    return _encrypt_text(group_list_parts(appliance_id).request_json, key, iv)


def parse_group_list(model: dict) -> tuple[int, ...]:
    """Parse only the confirmed GroupListResponse model, not an outer envelope."""
    if type(model) is not dict:
        raise ValueError("Invalid group list model")
    values = model.get("groupList")
    if type(values) is not list or len(values) > MAX_GROUPS:
        raise ValueError("Invalid group list")
    if any(type(x) is not int or not 0 <= x <= 2**31 - 1 for x in values):
        raise ValueError("Invalid group ID")
    if len(set(values)) != len(values):
        raise ValueError("Duplicate group ID")
    return tuple(values)
