# Q18 offline regression — 2026-12-19

Source: https://github.com/midea-lan/midea-local/issues/1118#issuecomment-7824356497

Six published responses independently checked: all length 33, checksum and CRC8 valid. Samples decode to 46/49 Hz, 1233 W, session 2 and 23/23 Hz, 444 W, session 7. Input power bytes are zero, not evidence of zero whole-unit consumption.

Carrier protocol 2 uses 18-byte requests; existing q18_read.py uses 33-byte power requests with protocol 0. Both length and protocol are separate variables. Synthetic protocol 0 fixtures only establish parser compatibility, not appliance support.

Session byte increments at observed 60–70 s intervals, mean 65 s, and resets after cooling. Runtime hypothesis remains unverified; do not expose as energy or calibrated duration.

New module is isolated, not wired into HA. Existing code and Probe Guard unchanged. Python regression suite execution and historical Airwell capture comparison remain pending. No live queries performed.
