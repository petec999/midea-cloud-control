"""Exact Q18/0 vendor Lua request selection. Pure validation, no I/O.

The subtype is the independently observed LAN discovery value, not a
fallback inferred from missing cloud metadata. Do not log the lookup dict.
"""
import re

LUA_ENDPOINTS = frozenset({
    "/v1/appliance/protocol/lua/luaGetCbc",
    "/v1/appliance/protocol/lua/luaGet",
})


def exact_lookup(device_type, serial, cloud_model_number, manufacturer_code):
    """Use verified Q18/0 identity; reject a contradictory cloud model number."""
    if type(device_type) is not int or device_type != 0xAC:
        raise ValueError("unexpected_device_type")
    if not isinstance(serial, str) or not re.fullmatch(r"[A-Za-z0-9_-]{17,64}", serial):
        raise ValueError("invalid_serial_format")
    if serial[9:17] != "00000Q18":
        raise ValueError("unexpected_protocol_model")
    if cloud_model_number is not None and not (
        (type(cloud_model_number) is int and cloud_model_number == 0)
        or (type(cloud_model_number) is str and cloud_model_number in ("", "0"))
    ):
        raise ValueError("conflicting_cloud_model_number")
    if not isinstance(manufacturer_code, str) or not re.fullmatch(r"[0-9A-Fa-f]{4}", manufacturer_code):
        raise ValueError("missing_or_invalid_manufacturer_code")
    return {
        "applianceSn": serial,
        "applianceType": "0xac",
        "applianceMFCode": manufacturer_code,
        "modelNumber": "0",
    }


def bind_lookup(endpoint, data, expected):
    """Add subtype to a fresh copy of the exact vendor metadata request."""
    if endpoint not in LUA_ENDPOINTS or not isinstance(data, dict):
        raise ValueError("unexpected_lua_request")
    for key in ("applianceSn", "applianceType", "applianceMFCode"):
        if data.get(key) != expected[key]:
            raise ValueError("lua_identity_mismatch")
    if "modelNumber" in data and not (
        (type(data["modelNumber"]) is str and data["modelNumber"] == "0")
        or (type(data["modelNumber"]) is int and data["modelNumber"] == 0)
    ):
        raise ValueError("lua_subtype_mismatch")
    return {**data, "modelNumber": expected["modelNumber"]}
