"""Offline-only Q18 extended frame helpers; no transport or HA dependencies."""
from .q18_read import crc8, inspect_reply

def build_extended_query(group, protocol, message_id=1):
    if group not in (0x41, 0x44, 0x47) or protocol not in (0, 2):
        raise ValueError("Unsupported group or protocol")
    if not 1 <= message_id <= 254:
        raise ValueError("Invalid message ID")
    body = bytes((0x41, 0x21, 1, group, 0, message_id))
    frame = bytes((0xaa, 0x11, 0xac, 0, 0, 0, 0, 0, protocol, 3)) + body + bytes((crc8(body),))
    return frame + bytes((-sum(frame[1:]) & 255,))

def decode_extended(frame):
    info = inspect_reply(frame)
    if not info["crc_valid"] or len(frame) != 33 or frame[8] not in (0, 2) or frame[9:13] != bytes((3, 0xc1, 0x21, 1)):
        raise ValueError("Invalid extended response")
    group = frame[13]
    result = {"protocol": frame[8], "group": group}
    if group == 0x41:
        result.update(frequency_hz=frame[14], target_frequency_hz=frame[15])
    elif group == 0x47:
        result["compressor_power_w"] = int.from_bytes(frame[20:22], "little")
    elif group == 0x44:
        result.update(session_raw=frame[22:26].hex(), session_byte=frame[23], input_power_raw=frame[26:29].hex())
    else:
        raise ValueError("Unsupported response group")
    return result
