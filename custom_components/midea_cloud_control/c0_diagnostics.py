"""Opt-in research view of an already validated C0 response payload.

This is not a decoder for defrost, compressor Hz or actual fan RPM.
Caller must obtain the payload from the normal validated StateResponse.
"""

import logging

_TRACE_LOGGER = logging.getLogger("custom_components.midea_cloud_control.c0_trace")


def c0_snapshot(payload):
    """Return raw status bytes, never infer telemetry or expose the cloud envelope."""
    if not isinstance(payload, bytes) or not 17 <= len(payload) <= 100:
        return None
    if payload[0] != 0xC0:
        return None
    return {
        "payload_hex": payload.hex(),
        "payload_length": len(payload),
        "byte_16_raw": payload[16],
        "defrost_verified": False,
    }


def log_c0(payload):
    """Emit status payload only when this specific logger is explicitly DEBUG.

    Inheriting DEBUG from the root logger is deliberately insufficient.
    No cloud envelope, account identifier, or appliance identifier is logged.
    For multi-appliance installations, these logs cannot distinguish sources.
    """
    if _TRACE_LOGGER.level != logging.DEBUG:
        return
    snapshot = c0_snapshot(payload)
    if snapshot is not None:
        _TRACE_LOGGER.debug("C0_RESEARCH payload=%s", snapshot["payload_hex"])
