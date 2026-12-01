"""Read-only Q18 query frames derived from Midea Lua 2023072401."""
import secrets

MODES = ("q18_thermal", "q18_icheck", "q18_power", "q18_humidity")

def crc8(data):
    crc = 0
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0x8c if crc & 1 else 0)
    return crc

def build_frame(mode, message_id=None):
    if mode not in MODES:
        raise ValueError("Unsupported Q18 read")
    mid = secrets.randbelow(254) + 1 if message_id is None else message_id
    if not 1 <= mid <= 254:
        raise ValueError("Invalid message ID")
    if mode in MODES[:2]:
        body = bytes((0xb1, 1, 0x90 if mode == MODES[0] else 0x91, 0, mid))
    else:
        body = bytes((0x41, 0x21, 1, 0x44 if mode == MODES[2] else 0x45)) + bytes(16) + bytes((mid,))
    body += bytes((crc8(body),))
    frame = bytes((0xaa, 10 + len(body), 0xac, 0, 0, 0, 0, 0, 0, 3)) + body
    return frame + bytes((-sum(frame[1:]) & 255,))

def inspect_reply(frame):
    if not frame or len(frame) < 13 or frame[0] != 0xaa or frame[1] + 1 != len(frame) or frame[2] != 0xac or sum(frame[1:]) & 255:
        raise ValueError("Invalid Q18 reply envelope")
    body = frame[10:-1]
    return {"body_type": body[0], "body_hex": body.hex(), "crc_valid": crc8(body[:-1]) == body[-1]}
