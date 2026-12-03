"""Fixed model-only Lua metadata probe, using an existing authorized session.

The synthetic SN-shaped lookup is the public model lookup implemented by
midea-lan PR #341. It is not a real appliance identity or a token request.
Never use it with device-control or authentication endpoints.
"""
from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import re
from typing import Any

MODE = "q18_lua_metadata"
ENDPOINT = "/v1/appliance/protocol/lua/luaGetCbc"
MODEL = "00000Q18"
ARCHIVED_REVISION = "2023072401"
# Manufacturer 0000 selects the public generic Midea definition, not an
# independently verified Airwell OEM-specific definition.
MANUFACTURER = "0000"


def lookup_fields() -> dict[str, str]:
    """Build the public SN8 lookup key, never reading a real serial."""
    synthetic = "0000AC000" + MODEL + "0" * 15
    return {
        "applianceSn": synthetic,
        "applianceType": "0xac",
        "applianceMFCode": MANUFACTURER,
        "modelNumber": "0",
        "version": "0",
    }


def summarize_metadata(response: Any) -> dict[str, Any]:
    """Return only constrained metadata, never a URL, filename or raw body."""
    result = {
        "status": "empty" if response is None else "unverified_metadata",
        "mode": MODE,
        "session": "integration_shared",
        "lookup_scope": "generic_model_not_device_bound",
        "protocol_model": MODEL,
        "lookup_subtype": 0,
        "manufacturer": MANUFACTURER,
        "protocol_revision": None,
        "same_revision_as_archive": None,
        "download_reference_present": False,
        "physical_measurements": False,
    }
    if not isinstance(response, dict):
        return result
    url = response.get("url")
    result["download_reference_present"] = isinstance(url, str) and bool(url)
    name = response.get("fileName")
    match = re.fullmatch(r"T_0000_AC_00000Q18_([0-9]{10})\.lua", name) if isinstance(name, str) else None
    if not match:
        return result
    revision = match.group(1)
    try:
        datetime.strptime(revision[:8], "%Y%m%d")
    except ValueError:
        return result
    result.update(
        status="model_metadata_returned",
        protocol_revision=revision,
        same_revision_as_archive=(revision == ARCHIVED_REVISION),
    )
    return result


async def read_metadata(cloud: Any) -> dict[str, Any]:
    """One bounded API invocation; no login, download, or appliance frames.

    The library itself may retry transient HTTPS failures. Refuse debug
    logging because older library versions log request/response data.
    """
    if cloud is None:
        raise ValueError("no_existing_session")
    if logging.getLogger("midealocal.cloud").isEnabledFor(logging.DEBUG):
        raise ValueError("cloud_debug_logging_enabled")
    data = cloud._make_general_data()
    if not isinstance(data, dict):
        raise ValueError("unsupported_cloud_client")
    response = await asyncio.wait_for(
        cloud._api_request(
            endpoint=ENDPOINT,
            data={**data, **lookup_fields()},
            raise_for_error=True,
        ),
        timeout=15,
    )
    return summarize_metadata(response)
