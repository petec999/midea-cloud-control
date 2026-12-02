"""Bounded, appliance-bound LAN reads for the diagnostic worker.

Primary wire reference: mill1000/midea-msmart at
e92efc5166d3bdaad43993cf63828a272dd65616, msmart/{discover,lan}.py.
The two-byte discovery port and preference for the sender's address follow
msmart.discover. midea-local also documents a wider port slot [4:8]; its upper
bytes are not needed for a TCP port and are not used to reject a reply here.
The nonunique model code and subtype offsets follow midea-lan/midea-local
0b8cb623a6c402017ffde1fbf96ba70cfb3da5e5, midealocal/discover.py. Missing or
truncated subtype bytes remain unknown rather than becoming subtype zero.
Only the existing read allowlist is accepted. Discovery never authenticates,
constructs a Device, opens TCP for XML/V1, or retains another appliance's data.
This module does not obtain credentials, publish reports or change settings.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hmac
import ipaddress
import logging
import math
import socket

from msmart.const import DISCOVERY_MSG
from msmart.lan import LAN, Security, AuthenticationError, ProtocolError, _LanProtocolV3, _Packet

from cloud_new_transport import (
    KnownReadCommand, LanCredentials, MAX_LAN_TOKEN_BYTES, NewCloudError,
    _decode_response, _lan_udpid, read_command_frame,
)


_MAX_PACKET_BYTES = 4096
_DISCOVERY_SECONDS = 3
_FIXED_RECEIVE_PORTS = (7083, 15000)
_DISCOVERY_PROOF = object()
_PRIVATE_NETWORKS = tuple(ipaddress.IPv4Network(cidr) for cidr in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_SAFE_STATUSES = frozenset({
    "discovery_timeout", "discovery_ambiguous", "invalid_discovery",
    "missing_lan_credentials", "lan_authentication_failed", "no_reply",
    "unexpected_response", "read_not_allowed", "appliance_not_listed",
    "invalid_frame", "timeout", "network_error", "client_closed",
})
_SAFE_STAGES = frozenset({
    "discovery", "authentication", "request", "protocol", "cleanup", "read_guard",
})


class LanReadError(Exception):
    """Fixed report categories only; no addresses, frames or exception text."""

    def __init__(self, status, *, stage, udp_datagrams_sent=None):
        if status not in _SAFE_STATUSES or stage not in _SAFE_STAGES:
            raise ValueError("Invalid LAN diagnostic category")
        super().__init__(status)
        self.details = {"status": status, "stage": stage}
        if type(udp_datagrams_sent) is int and 0 <= udp_datagrams_sent <= 2:
            self.details["udp_datagrams_sent"] = udp_datagrams_sent


def _canonical_id(value):
    if type(value) not in (str, int):
        raise ValueError("Invalid selected appliance")
    text = str(value)
    if (not text.isascii() or not text.isdecimal() or len(text) > 15
            or not 0 < int(text) < 2**48):
        raise ValueError("Invalid selected appliance")
    return str(int(text))


def _private_ipv4(value):
    try:
        address = ipaddress.IPv4Address(value)
    except (ValueError, TypeError):
        return None
    if not any(address in network for network in _PRIVATE_NETWORKS):
        return None
    return str(address)


@dataclass(frozen=True, slots=True, repr=False)
class DiscoveredAppliance:
    """Private endpoint tied to the selected appliance, not a public report."""

    _host: str
    _port: int
    _appliance_id: str
    version: int
    matching_responses: int
    udp_datagrams_sent: int
    _proof: object = None
    advertised_ip_mismatch: bool = False
    protocol_model_code: str | None = None
    protocol_subtype: int | None = None
    model_metadata_conflict: bool = False
    v3_trailer_relation: str | None = None
    udp_discovery_version: int | None = None
    appliance_protocol_code: int | None = None
    transport_metadata_conflict: bool = False
    fixed_receive_ports_open: tuple[int, ...] | None = None
    matching_receive_channels: tuple[str, ...] | None = None
    advertised_protocol_version: str | None = None
    advertised_server_connected: bool | None = None
    advertised_max_tcp_count: int | None = None
    advertised_current_tcp_count: int | None = None
    connection_metadata_conflict: bool = False

    def __repr__(self):
        return "DiscoveredAppliance(<redacted>)"

    def safe_summary(self):
        result = {
            "status": "discovered", "lan_version": self.version,
            "device_type": 0xAC,
            "udp_datagrams_sent": self.udp_datagrams_sent,
            "matching_responses": self.matching_responses,
            "advertised_ip_mismatch": self.advertised_ip_mismatch,
            "protocol_model_code": self.protocol_model_code,
            "protocol_subtype": self.protocol_subtype,
            "model_metadata_conflict": self.model_metadata_conflict,
        }
        if self.v3_trailer_relation is not None:
            result["v3_trailer_relation"] = self.v3_trailer_relation
        if (self.transport_metadata_conflict or self.udp_discovery_version is not None
                or self.appliance_protocol_code is not None):
            result["transport_metadata_conflict"] = self.transport_metadata_conflict
            if not self.transport_metadata_conflict:
                if self.udp_discovery_version is not None:
                    result["udp_discovery_version"] = self.udp_discovery_version
                if self.appliance_protocol_code is not None:
                    result["appliance_protocol_code"] = self.appliance_protocol_code
        if not self.transport_metadata_conflict and self.advertised_protocol_version is not None:
            result["advertised_protocol_version"] = self.advertised_protocol_version
        connection_fields = ("advertised_server_connected", "advertised_max_tcp_count",
                             "advertised_current_tcp_count")
        if self.connection_metadata_conflict or any(getattr(self, k) is not None for k in connection_fields):
            result["connection_metadata_conflict"] = self.connection_metadata_conflict
            if not self.connection_metadata_conflict:
                for key in connection_fields:
                    value = getattr(self, key)
                    if value is not None:
                        result[key] = value
        if self.fixed_receive_ports_open is not None:
            result["fixed_receive_ports_open"] = list(self.fixed_receive_ports_open)
        if self.matching_receive_channels is not None:
            result["matching_receive_channels"] = list(self.matching_receive_channels)
        return result


def _validated_inner_packet(packet, expected_id):
    """Validate the signed V2 envelope also carried inside V3 packets."""
    if (type(packet) is not bytes or not 72 <= len(packet) <= _MAX_PACKET_BYTES
            or packet[:2] != b"\x5a\x5a"
            or int.from_bytes(packet[4:6], "little") != len(packet)
            or (len(packet) - 56) % 16
            or int.from_bytes(packet[20:26], "little") != int(expected_id)):
        raise LanReadError("invalid_frame", stage="protocol")
    if not hmac.compare_digest(Security.sign(packet[:-16]), packet[-16:]):
        raise LanReadError("invalid_frame", stage="protocol")
    try:
        return Security.decrypt_aes(packet[40:-16])
    except Exception:
        raise LanReadError("invalid_frame", stage="protocol") from None


def _parse_discovery(data, sender_ip, expected_id, *, include_transport_metadata=False):
    """Return a selected AC endpoint and nonunique protocol model metadata.

    The clear inner header permits ID filtering before integrity/decryption.
    V3 discovery carries a V2 envelope at [8:-16], as in both upstream
    discover implementations. The signed inner envelope covers every field
    used here. No semantics are inferred from the outer opaque trailer.
    """
    if type(data) is not bytes or not 26 <= len(data) <= _MAX_PACKET_BYTES:
        return None
    if data[:2] == b"\x5a\x5a":
        version, packet = 2, data
    elif data[:2] == b"\x83\x70" and len(data) >= 50 and data[8:10] == b"\x5a\x5a":
        version, packet = 3, data[8:-16]
    else:
        return None  # Includes XML/V1: no parse, TCP request or Device factory.
    if len(packet) < 26 or int.from_bytes(packet[20:26], "little") != int(expected_id):
        return None
    # From here, a malformed packet belongs to the selected clear-text ID.
    host = _private_ipv4(sender_ip)
    if host is None:
        raise LanReadError("invalid_discovery", stage="discovery")
    if version == 3 and (data[4] != 0x20 or int.from_bytes(data[2:4], "big") + 8 != len(data)):
        raise LanReadError("invalid_discovery", stage="discovery")
    try:
        payload = _validated_inner_packet(packet, expected_id)
        if len(payload) < 42:
            raise ValueError
        reported_ip = str(ipaddress.IPv4Address(payload[3::-1]))
        port = int.from_bytes(payload[4:6], "little")
        name_length = payload[40]
        if (not 1 <= port <= 65535
                or not 1 <= name_length <= len(payload) - 41):
            raise ValueError
        # Inspect the documented type segment without retaining the SSID.
        # Only the nonunique model field [17:25] is extracted from the serial
        # area [8:40]; the full serial and MAC are never decoded or retained.
        name_parts = payload[41:41 + name_length].split(b"_")
        if len(name_parts) < 2 or name_parts[1].lower() != b"ac":
            raise ValueError
        model_bytes = payload[17:25]
        model_code = (model_bytes.decode("ascii") if len(model_bytes) == 8
                      and model_bytes.isascii() and model_bytes.isalnum() else None)
        subtype_offset = 57 + name_length
        subtype = (int.from_bytes(payload[subtype_offset:subtype_offset + 2], "little")
                   if len(payload) >= subtype_offset + 2 else None)
    except (LanReadError, ValueError, TypeError, IndexError):
        raise LanReadError("invalid_discovery", stage="discovery") from None
    result = (host, port, version, reported_ip != host, model_code, subtype)
    if not include_transport_metadata:
        return result
    # wuwentao/midea-lan 534bfed8, discover.py _EXTENDED_FIELDS:
    # offsets relative to the end of the SSID, not the outer envelope version.
    # Report bounded protocol metadata and an optional connection-count snapshot.
    # No random code, raw trailer, serial, MAC or arbitrary tail bytes are retained.
    tail = 41 + name_length
    udp_version = (int.from_bytes(payload[tail + 4:tail + 8], "little")
                   if len(payload) >= tail + 8 else None)
    if udp_version is not None and udp_version > 255:
        udp_version = None
    protocol_code = payload[tail + 8] if len(payload) >= tail + 9 else None
    # The upstream vendor-scanner layout advertises a six-byte protocol version.
    # Keep only a nonzero BCD version label, without interpreting its components.
    label = payload[tail + 28:tail + 34].hex() if len(payload) >= tail + 34 else None
    if label is not None and (not label.isdecimal() or label == "000000000000"):
        label = None
    server = None
    if len(payload) >= tail + 35 and payload[tail + 34] in (0, 1):
        server = payload[tail + 34] == 1
    max_tcp = current_tcp = None
    if len(payload) >= tail + 37:
        maximum, active = payload[tail + 35:tail + 37]
        if maximum > 0 and active <= maximum:
            max_tcp, current_tcp = maximum, active
    return result + (udp_version, protocol_code, label, server, max_tcp, current_tcp)


def _trailer_relation(data, expected_id):
    """Classify an already validated V3 discovery trailer without retaining it.

    Cyborg2017/midea_smart_home commit 6b224fcd interprets the last 16 bytes
    as a factory UDP ID on newer modules. That interpretation is not proven
    on Q18. The outer trailer is outside the validated inner envelope.
    Never use this classification to authenticate or publish the raw ID.
    """
    trailer = data[-16:]
    if not any(trailer):
        return "all_zero"
    little = hmac.compare_digest(trailer, bytes.fromhex(_lan_udpid(expected_id, "little")))
    big = hmac.compare_digest(trailer, bytes.fromhex(_lan_udpid(expected_id, "big")))
    if little and big:
        return "derived_both"
    if little:
        return "derived_little"
    if big:
        return "derived_big"
    return "different"


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, expected_id):
        self.expected_id = expected_id
        self.transport = None
        self.sent = 0
        self.match = None
        self.matching_responses = 0
        self.ambiguous = False
        self.invalid_matching = False
        self.network_error = False
        self.advertised_ip_mismatch = False
        self.protocol_model_code = None
        self.protocol_subtype = None
        self.model_metadata_conflict = False
        self.v3_trailer_relation = None
        self.udp_discovery_version = None
        self.appliance_protocol_code = None
        self.transport_metadata_conflict = False
        self.matching_receive_channels = set()
        self.advertised_protocol_version = None
        self.advertised_server_connected = None
        self.advertised_max_tcp_count = None
        self.advertised_current_tcp_count = None
        self.connection_metadata_conflict = False

    def connection_made(self, transport):
        self.transport = transport
        try:
            for port in (6445, 20086):
                transport.sendto(DISCOVERY_MSG, ("255.255.255.255", port))
                self.sent += 1
        except Exception:
            self.network_error = True

    def datagram_received(self, data, addr, *, channel="ephemeral"):
        try:
            result = _parse_discovery(
                data, addr[0], self.expected_id, include_transport_metadata=True)
        except LanReadError:
            self.invalid_matching = True
            return
        if result is None:
            return
        self.matching_responses += 1
        self.matching_receive_channels.add(channel)
        endpoint = result[:3]
        self.advertised_ip_mismatch |= result[3]
        if self.match is not None and endpoint != self.match:
            self.ambiguous = True
        elif self.match is None:
            self.match = endpoint
        if result[2] == 3:
            relation = _trailer_relation(data, self.expected_id)
            if self.v3_trailer_relation is None:
                self.v3_trailer_relation = relation
            elif self.v3_trailer_relation != relation:
                self.v3_trailer_relation = "mixed_observations"
        if not self.model_metadata_conflict:
            for name, value in zip(("protocol_model_code", "protocol_subtype"), result[4:6]):
                previous = getattr(self, name)
                if value is not None and previous is not None and value != previous:
                    # Conflicting valid metadata must never unlock a decoder
                    # for whichever reply happened to arrive first or last.
                    self.protocol_model_code = self.protocol_subtype = None
                    self.model_metadata_conflict = True
                    break
                if value is not None:
                    setattr(self, name, value)
        if not self.transport_metadata_conflict:
            for name, value in zip(
                    ("udp_discovery_version", "appliance_protocol_code",
                     "advertised_protocol_version"), result[6:9]):
                previous = getattr(self, name)
                if value is not None and previous is not None and value != previous:
                    self.udp_discovery_version = self.appliance_protocol_code = None
                    self.advertised_protocol_version = None
                    self.transport_metadata_conflict = True
                    break
                if value is not None:
                    setattr(self, name, value)
        if not self.connection_metadata_conflict:
            fields = ("advertised_server_connected", "advertised_max_tcp_count",
                      "advertised_current_tcp_count")
            for name, value in zip(fields, result[9:12]):
                previous = getattr(self, name)
                if value is not None and previous is not None and value != previous:
                    # Counts are a point-in-time advertisement, not evidence of
                    # authenticated sessions. Conflicting snapshots are withheld.
                    for field in fields:
                        setattr(self, field, None)
                    self.connection_metadata_conflict = True
                    break
                if value is not None:
                    setattr(self, name, value)

    def error_received(self, exc):
        self.network_error = True


class _FixedDiscoveryReceiver(asyncio.DatagramProtocol):
    """Receive-only adapter sharing the selected-appliance validator."""
    def __init__(self, collector, port):
        self.collector = collector
        self.port = port
        self.transport = None

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        self.collector.datagram_received(data, addr, channel=str(self.port))


async def discover_appliance(expected_appliance_id, timeout=3, *, listen_fixed_ports=False):
    """Two fixed broadcasts; optionally listen on the official app's reply ports.

    Fixed listeners are for discovery-only diagnostics, not authentication.
    Bind exclusively; skip an occupied port rather than competing with its owner.
    All sockets share the original time budget and selected-appliance validator.
    """
    try:
        identifier = _canonical_id(expected_appliance_id)
    except ValueError:
        raise LanReadError("read_not_allowed", stage="discovery", udp_datagrams_sent=0) from None
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= _DISCOVERY_SECONDS:
        raise ValueError("Discovery timeout must be between zero and three seconds")
    if type(listen_fixed_ports) is not bool:
        raise ValueError("Fixed-port option must be Boolean")
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    protocol = _DiscoveryProtocol(identifier)
    receivers = []
    opened = []
    transport = None

    def failure(status):
        error = LanReadError(status, stage="discovery", udp_datagrams_sent=protocol.sent)
        if listen_fixed_ports:
            error.details["fixed_receive_ports_open"] = list(opened)
            error.details["matching_receive_channels"] = sorted(protocol.matching_receive_channels)
        return error

    try:
        # wuwentao/midea-lan ff20599d: official app receives on 7083/15000
        # alongside its ephemeral send socket. These ports never transmit.
        if listen_fixed_ports:
            for port in _FIXED_RECEIVE_PORTS:
                receiver = _FixedDiscoveryReceiver(protocol, port)
                receivers.append(receiver)
                try:
                    fixed_transport, _ = await asyncio.wait_for(
                        loop.create_datagram_endpoint(
                            lambda: receiver, local_addr=("0.0.0.0", port),
                            family=socket.AF_INET, allow_broadcast=True),
                        timeout=max(0, deadline - loop.time()))
                    receiver.transport = fixed_transport
                    opened.append(port)
                except OSError:
                    # An existing listener or unavailable port is non-fatal.
                    continue
        transport, _ = await asyncio.wait_for(loop.create_datagram_endpoint(
            lambda: protocol, local_addr=("0.0.0.0", 0),
            family=socket.AF_INET, allow_broadcast=True), timeout=max(0, deadline - loop.time()))
        await asyncio.sleep(max(0, deadline - loop.time()))
    except asyncio.CancelledError:
        raise
    except (OSError, TimeoutError, RuntimeError):
        raise failure("network_error") from None
    finally:
        # connection_made may run even when endpoint creation is cancelled.
        active = transport or protocol.transport
        if active is not None:
            active.close()
        for receiver in receivers:
            if receiver.transport is not None:
                receiver.transport.close()
    if protocol.network_error:
        raise failure("network_error")
    if protocol.ambiguous:
        raise failure("discovery_ambiguous")
    if protocol.match is None:
        status = "invalid_discovery" if protocol.invalid_matching else "discovery_timeout"
        raise failure(status)
    host, port, version = protocol.match
    return DiscoveredAppliance(host, port, identifier, version,
                               protocol.matching_responses, protocol.sent, _DISCOVERY_PROOF,
                               protocol.advertised_ip_mismatch, protocol.protocol_model_code,
                               protocol.protocol_subtype, protocol.model_metadata_conflict,
                               protocol.v3_trailer_relation,
                               protocol.udp_discovery_version, protocol.appliance_protocol_code,
                               protocol.transport_metadata_conflict,
                               tuple(opened) if listen_fixed_ports else None,
                               tuple(sorted(protocol.matching_receive_channels)) if listen_fixed_ports else None,
                               protocol.advertised_protocol_version,
                               protocol.advertised_server_connected,
                               protocol.advertised_max_tcp_count,
                               protocol.advertised_current_tcp_count,
                               protocol.connection_metadata_conflict)


def _reply_expectation(frame):
    if frame[9] == 0xA0:
        return (0xA0, None, None)
    if frame[9:11] == b"\x03\xb5":
        return (3, 0xB5, None)
    if frame[9:12] == b"\x03\x41\x81":
        return (3, 0xC0, None)
    if frame[9:13] == b"\x03\x41\x21\x01" and len(frame) > 13:
        return (3, 0xC1, frame[13] & 15)
    raise LanReadError("read_not_allowed", stage="read_guard")


def _matches_reply(frame, expectation):
    # Same documented family/type/group matching used by upstream AC queries.
    # Notification types 4/5 never satisfy a query, even with a C0 payload.
    if not isinstance(frame, bytes) or len(frame) < 12 or frame[0] != 0xAA or frame[2] != 0xAC:
        return False
    message_type, body_type, group = expectation
    return (frame[9] == message_type
            and (body_type is None or frame[10] == body_type)
            and (group is None or (len(frame) > 13 and frame[13] & 15 == group)))


class _SingleAttemptLAN(LAN):
    """Disable hidden re-auth/retries and pre-request response harvesting."""

    def __init__(self, discovered, timeout):
        super().__init__(discovered._host, discovered._port, int(discovered._appliance_id))
        self._protocol_version = discovered.version
        self._selected_id = discovered._appliance_id
        self._reply_timeout = timeout
        self._reply_deadline = None
        self._explicit_auth = False
        self._auth_called = False
        self._expectation = None

    def _disconnect(self):
        # Cleanup must not replace the original sanitized failure with a
        # library exception, including during partially completed connections.
        protocol, self._protocol = self._protocol, None
        if protocol is not None:
            try:
                protocol._flush()
                if isinstance(protocol, _LanProtocolV3):
                    protocol._local_key = None
                    protocol._local_key_expiration = None
                    protocol._buffer.clear()
                protocol.disconnect()
            except Exception:
                pass

    async def authenticate(self, token=None, key=None, retries=1):
        if not self._explicit_auth or self._auth_called:
            raise LanReadError("lan_authentication_failed", stage="authentication")
        self._auth_called = True
        await super().authenticate(token, key, retries=1)

    def _discard_pending(self):
        if self._protocol is not None:
            self._protocol._flush()
            # Keep partial stream data: a late C1 may be split across TCP reads.
            # Let the protocol finish framing it, then reject its family below.

    async def _read_available(self):
        # LAN.send calls this before and after sending. Its default implementation
        # returns old/spontaneous frames alongside the solicited reply.
        self._discard_pending()
        if False:
            yield b""  # Keep the upstream async-generator interface.

    async def _read(self, **kwargs):
        if self._expectation is None or self._protocol is None:
            raise LanReadError("unexpected_response", stage="protocol")
        deadline = self._reply_deadline
        if deadline is None:
            raise LanReadError("unexpected_response", stage="protocol")
        for _ in range(16):
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError
            packet = await self._protocol.read(timeout=remaining)
            frame = _validated_inner_packet(packet, self._selected_id)
            if _matches_reply(frame, self._expectation):
                return frame
            # Ignore a different family/notification without resending the read.
        raise LanReadError("unexpected_response", stage="protocol")

    async def send(self, data, retries=1):
        # A single documented encode/write, with no automatic authentication or
        # retransmission. An ordinary reply timeout keeps a live connection for
        # a distinct final C0 control. It does not conceal a lost TCP session.
        loop = asyncio.get_running_loop()
        margin = min(0.25, self._reply_timeout / 4)
        self._reply_deadline = loop.time() + self._reply_timeout - margin
        try:
            if not self._alive:
                if self._protocol_version == 3:
                    raise LanReadError("lan_authentication_failed", stage="authentication")
                self._disconnect()
                await asyncio.wait_for(self._connect(), max(0, self._reply_deadline - loop.time()))
            if self._protocol is None:
                raise LanReadError("network_error", stage="request")
            if self._protocol_version == 3 and (
                    not isinstance(self._protocol, _LanProtocolV3)
                    or not self._protocol.authenticated):
                raise LanReadError("lan_authentication_failed", stage="authentication")
            if loop.time() >= self._reply_deadline:
                raise TimeoutError
            self._discard_pending()
            packet = _Packet.encode(self._device_id, data)
            self._protocol.write(packet)
            response = await self._read()
            self._discard_pending()
            return [response]
        except asyncio.CancelledError:
            self._disconnect()
            raise
        except (TimeoutError, asyncio.TimeoutError):
            if not self._alive:
                self._disconnect()
            raise
        except Exception:
            self._disconnect()
            raise
        finally:
            self._reply_deadline = None


class LanReadClient:
    """Only one discovered appliance and one explicit V3 handshake per client."""

    def __init__(self, discovered, credentials=None, timeout=12):
        if (type(discovered) is not DiscoveredAppliance or discovered._proof is not _DISCOVERY_PROOF
                or discovered.version not in (2, 3) or type(discovered.version) is not int
                or _private_ipv4(discovered._host) != discovered._host
                or type(discovered._port) is not int or not 1 <= discovered._port <= 65535
                or _canonical_id(discovered._appliance_id) != discovered._appliance_id):
            raise LanReadError("read_not_allowed", stage="read_guard")
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 12:
            raise ValueError("LAN timeout must be between zero and twelve seconds")
        self._discovered = discovered
        self._credentials = credentials
        self._timeout = timeout
        self._lan = _SingleAttemptLAN(discovered, timeout)
        self._authenticated = False
        self._auth_attempted = False
        self._closed = False
        self._authentication_attempts = 0
        self._read_attempts = 0
        self._lock = asyncio.Lock()
        # Upstream INFO logs include session keys, DEBUG includes raw packets.
        # This module is used by a dedicated diagnostic subprocess, not HA's
        # production client. No library log records should reach its report.
        logging.getLogger("msmart.lan").disabled = True

    def __repr__(self):
        return "LanReadClient(<redacted>)"

    def safe_summary(self):
        return {"lan_version": self._discovered.version,
                "authentication_attempts": self._authentication_attempts,
                "read_attempts": self._read_attempts}

    def _check_credentials(self):
        credentials = self._credentials
        if (type(credentials) is not LanCredentials
                or credentials.appliance_id != self._discovered._appliance_id
                or type(credentials.token) is not bytes or not 0 < len(credentials.token) <= MAX_LAN_TOKEN_BYTES
                or type(credentials.key) is not bytes or len(credentials.key) != 32
                or credentials.endian not in ("little", "big")):
            raise LanReadError("missing_lan_credentials", stage="authentication")
        return credentials

    async def authenticate(self):
        async with self._lock:
            if self._closed:
                raise LanReadError("client_closed", stage="authentication")
            if self._authenticated:
                return
            if self._auth_attempted:
                raise LanReadError("lan_authentication_failed", stage="authentication")
            self._auth_attempted = True
            if self._discovered.version == 2:
                self._authenticated = True
                return
            credentials = self._check_credentials()
            self._authentication_attempts += 1
            self._lan._explicit_auth = True
            try:
                await asyncio.wait_for(self._lan.authenticate(
                    credentials.token, credentials.key, retries=1), self._timeout)
                if (not isinstance(self._lan._protocol, _LanProtocolV3)
                        or not self._lan._protocol.authenticated):
                    raise LanReadError("lan_authentication_failed", stage="authentication")
                self._authenticated = True
            except asyncio.CancelledError:
                await self.close()
                raise
            except (TimeoutError, asyncio.TimeoutError):
                await self.close()
                raise LanReadError("timeout", stage="authentication") from None
            except Exception:
                await self.close()
                raise LanReadError("lan_authentication_failed", stage="authentication") from None
            finally:
                self._lan._explicit_auth = False
                self._credentials = None
                self._lan._token = self._lan._key = None

    async def send_read(self, appliance_id, command):
        # Enforce the same sealed read allowlist before any connection attempt.
        try:
            frame = read_command_frame(command)
        except (NewCloudError, ValueError, TypeError, AttributeError):
            raise LanReadError("read_not_allowed", stage="read_guard") from None
        try:
            matched = _canonical_id(appliance_id) == self._discovered._appliance_id
        except ValueError:
            matched = False
        if not matched:
            raise LanReadError("appliance_not_listed", stage="read_guard")
        expectation = _reply_expectation(frame)
        async with self._lock:
            if self._closed:
                raise LanReadError("client_closed", stage="request")
            if not self._authenticated:
                status = "missing_lan_credentials" if self._discovered.version == 3 else "read_not_allowed"
                raise LanReadError(status, stage="authentication")
            if self._discovered.version == 3 and (
                    not isinstance(self._lan._protocol, _LanProtocolV3)
                    or not self._lan._alive or not self._lan._protocol.authenticated):
                raise LanReadError("lan_authentication_failed", stage="authentication")
            self._lan._expectation = expectation
            self._read_attempts += 1
            try:
                # The adapter's absolute deadline has a margin inside the
                # worker's hard request timeout. A second equal wait_for here
                # would race a normal no-reply into destructive cancellation.
                replies = await self._lan.send(frame, retries=1)
                if type(replies) is not list or not replies:
                    raise LanReadError("no_reply", stage="request")
                if len(replies) != 1 or not _matches_reply(replies[0], expectation):
                    raise LanReadError("unexpected_response", stage="protocol")
                variant = command.variant if type(command) is KnownReadCommand else None
                return _decode_response(replies[0], expected_variant=variant)
            except asyncio.CancelledError:
                await self.close()
                raise
            except (TimeoutError, asyncio.TimeoutError):
                raise LanReadError("no_reply", stage="request") from None
            except LanReadError as exc:
                if exc.details["stage"] == "protocol":
                    self._lan._disconnect()
                raise
            except NewCloudError:
                self._lan._disconnect()
                raise LanReadError("invalid_frame", stage="protocol") from None
            except AuthenticationError:
                await self.close()
                raise LanReadError("lan_authentication_failed", stage="authentication") from None
            except (ProtocolError, OSError):
                self._lan._disconnect()
                raise LanReadError("network_error", stage="request") from None
            except Exception:
                self._lan._disconnect()
                raise LanReadError("invalid_frame", stage="protocol") from None
            finally:
                self._lan._expectation = None

    async def close(self):
        self._closed = True
        self._authenticated = False
        self._credentials = None
        protocol = self._lan._protocol
        if protocol is not None:
            protocol._flush()
            if isinstance(protocol, _LanProtocolV3):
                protocol._local_key = None
                protocol._local_key_expiration = None
                protocol._buffer.clear()
        self._lan._token = self._lan._key = None
        try:
            self._lan._disconnect()
        except Exception:
            self._lan._protocol = None
