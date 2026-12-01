"""Opt-in research view of an already validated C0 response payload.

This is not a decoder for defrost, compressor Hz or actual fan RPM.
Caller must obtain the payload from the normal validated StateResponse.
"""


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
