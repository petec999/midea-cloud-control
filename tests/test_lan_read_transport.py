"""Offline discovery/LAN boundaries. Any unmocked real socket call fails."""

import asyncio
import datetime as dt
import hashlib
import ipaddress
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import cloud_new_transport as cloud
import lan_read_transport as lan
from msmart import crc8
from msmart.device.AC import command as ac
from msmart.lan import _LanProtocol, _LanProtocolV3, LAN, AuthenticationError


HOST = "192.168.3.8"
IDENTIFIER = "1234567890123"
PRIVATE_SERIAL = b"PRIVATE-SERIAL-DO-NOT-REPORT".ljust(32, b"!")
SIGN_KEY = b"xhdiwjnchekd4d512chdjx5d8e4c394D2D7S"


def signed_v2(payload, identifier=IDENTIFIER):
    # Independent fixture builder from the documented envelope; no production
    # parser/helper builds its own expected output.
    encrypted = AES.new(hashlib.md5(SIGN_KEY).digest(), AES.MODE_ECB).encrypt(pad(payload, 16))
    header = bytearray(40)
    header[:4] = b"\x5a\x5a\x01\x11"
    header[4:6] = (56 + len(encrypted)).to_bytes(2, "little")
    header[6:8] = b"\x20\x00"
    header[20:28] = int(identifier).to_bytes(8, "little")
    packet = bytes(header) + encrypted
    return packet + hashlib.md5(packet + SIGN_KEY).digest()


def encrypted_v3_reply(frame, key=b"L" * 32):
    inner = signed_v2(frame)
    padding = (-len(inner) - 2) % 16
    payload = b"\x00\x01" + inner + bytes(padding)
    header = (b"\x83\x70" + (len(inner) + padding + 32).to_bytes(2, "big")
              + bytes([0x20, (padding << 4) | 3]))
    encrypted = AES.new(key, AES.MODE_CBC, iv=bytes(16)).encrypt(payload)
    return header + encrypted + hashlib.sha256(header + payload).digest()


def discovery_frame(*, version=2, identifier=IDENTIFIER, host=HOST,
                    port=6444, name=b"net_ac_test", payload_override=None):
    if payload_override is None:
        payload = bytearray(41 + len(name) + 8)
        payload[:4] = ipaddress.IPv4Address(host).packed[::-1]
        payload[4:8] = port.to_bytes(4, "little")
        payload[8:40] = PRIVATE_SERIAL
        payload[40] = len(name)
        payload[41:41 + len(name)] = name
        payload = bytes(payload)
    else:
        payload = payload_override
    packet = signed_v2(payload, identifier)
    if version == 3:
        # Discovery's V3 wrapper, as stripped by both reference libraries.
        # Its opaque suffix is deliberately not treated as an invented MAC.
        packet = (b"\x83\x70" + (len(packet) + 16).to_bytes(2, "big")
                  + b"\x20\x0f\x00\x00" + packet + bytes(16))
    return packet


def model_discovery_payload(model_code=b"00000Q1A", subtype=0, name=b"net_ac_test"):
    payload = bytearray(59 + len(name))
    payload[:4] = ipaddress.IPv4Address(HOST).packed[::-1]
    payload[4:8] = (6444).to_bytes(4, "little")
    payload[8:40] = PRIVATE_SERIAL
    payload[17:25] = model_code
    payload[40] = len(name)
    payload[41:41 + len(name)] = name
    payload[57 + len(name):59 + len(name)] = subtype.to_bytes(2, "little")
    return bytes(payload)


def aa_frame(payload, *, message_type=3, protocol_version=0, body_crc=True):
    body = payload + (bytes([crc8.calculate(payload)]) if body_crc else b"")
    raw = bytes([0xAA, 10 + len(body), 0xAC, 0, 0, 0, 0, 0,
                 protocol_version, message_type]) + body
    return raw + bytes([(-sum(raw[1:])) & 255])


def state_frame(target=25, *, message_type=3):
    payload = bytearray(19)
    payload[0], payload[1], payload[2], payload[3] = 0xC0, 1, (4 << 5) | (target - 16), 102
    payload[11], payload[12] = 100, 60
    return aa_frame(bytes(payload), message_type=message_type)


def group_frame(group=1):
    payload = bytearray(19)
    payload[0], payload[3] = 0xC1, 0x40 | group
    payload[4], payload[7], payload[8] = 42, 5, 230
    return aa_frame(bytes(payload))


def proven_appliance(version=2):
    protocol = lan._DiscoveryProtocol(IDENTIFIER)
    protocol.sent = 2
    protocol.datagram_received(discovery_frame(version=version), (HOST, 6445))
    assert protocol.match is not None
    host, port, parsed_version = protocol.match
    return lan.DiscoveredAppliance(host, port, IDENTIFIER, parsed_version,
                                   1, 2, lan._DISCOVERY_PROOF)


def credentials(identifier=IDENTIFIER):
    return cloud.LanCredentials(identifier, "little", b"PRIVATE-TOKEN", b"K" * 32)


class FakeTransport:
    def __init__(self, on_write=None):
        self.sent = []
        self.closed = False
        self.on_write = on_write

    def sendto(self, data, destination):
        self.sent.append((data, destination))

    def write(self, data):
        self.sent.append(data)
        if self.on_write is not None:
            self.on_write(data)

    def is_closing(self):
        return self.closed

    def close(self):
        self.closed = True


def ready_protocol(version=2, on_write=None):
    protocol = _LanProtocolV3() if version == 3 else _LanProtocol()
    protocol._transport = FakeTransport(on_write)
    if version == 3:
        protocol._local_key = b"L" * 32
        protocol._local_key_expiration = dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)
    return protocol


class DiscoveryParsingTests(unittest.TestCase):
    def test_v2_and_v3_match_without_retaining_private_fields(self):
        for version in (2, 3):
            with self.subTest(version=version):
                result = lan._parse_discovery(discovery_frame(version=version), HOST, IDENTIFIER)
                self.assertEqual(result, (HOST, 6444, version, False, None, None))
                found = proven_appliance(version)
                self.assertEqual(found.safe_summary(), {
                    "status": "discovered", "lan_version": version, "device_type": 0xAC,
                    "udp_datagrams_sent": 2, "matching_responses": 1,
                    "advertised_ip_mismatch": False,
                    "protocol_model_code": None, "protocol_subtype": None,
                    "model_metadata_conflict": False,
                })
                for rendered in (repr(found), json.dumps(found.safe_summary())):
                    for private in (HOST, IDENTIFIER, PRIVATE_SERIAL.decode(), "net_ac_test"):
                        self.assertNotIn(private, rendered)

    def test_foreign_ids_and_xml_are_filtered_before_any_crypto(self):
        examples = [discovery_frame(identifier="999"),
                    discovery_frame(version=3, identifier="999"),
                    b'<?xml version="1.0"?><body><device port="6444"/></body>',
                    b"\x00" * 120]
        with patch.object(lan.Security, "decrypt_aes", side_effect=AssertionError("decrypt foreign")), \
                patch.object(lan.Security, "sign", side_effect=AssertionError("inspect foreign")):
            for frame in examples:
                self.assertIsNone(lan._parse_discovery(frame, HOST, IDENTIFIER))

    def test_integrity_length_and_aes_alignment_before_decryption(self):
        good = discovery_frame()
        cases = []
        for index in (4, 6, 8, 39, 40, len(good) - 1):
            broken = bytearray(good)
            broken[index] ^= 1
            cases.append(bytes(broken))
        cases.extend([good[:-1], good + b"\x00"])
        with patch.object(lan.Security, "decrypt_aes", side_effect=AssertionError("decrypt invalid")):
            for frame in cases:
                with self.subTest(size=len(frame)), self.assertRaises(lan.LanReadError):
                    lan._parse_discovery(frame, HOST, IDENTIFIER)
        for index in (2, 3, 4):
            broken = bytearray(discovery_frame(version=3))
            broken[index] ^= 1
            with self.subTest(wrapper_index=index), self.assertRaises(lan.LanReadError):
                lan._parse_discovery(bytes(broken), HOST, IDENTIFIER)

    def test_private_sender_claimed_ip_type_port_and_payload_bounds(self):
        for sender in ("8.8.8.8", "127.0.0.1", "169.254.1.1", "0.0.0.0", "224.0.0.1", "::1"):
            with self.subTest(sender=sender), self.assertRaises(lan.LanReadError):
                lan._parse_discovery(discovery_frame(), sender, IDENTIFIER)
        invalid = [discovery_frame(port=0), discovery_frame(port=65536),
                   discovery_frame(name=b"net_cc_test"), discovery_frame(name=b"ac"),
                   discovery_frame(payload_override=bytes(41))]
        for frame in invalid:
            with self.subTest(size=len(frame)), self.assertRaises(lan.LanReadError):
                lan._parse_discovery(frame, HOST, IDENTIFIER)
        # Upstream trusts the verified sender, not a possibly stale advertised
        # address; it also uses only the documented low two TCP-port bytes.
        self.assertEqual(lan._parse_discovery(discovery_frame(host="192.168.3.9"), HOST, IDENTIFIER),
                         (HOST, 6444, 2, True, None, None))
        self.assertEqual(lan._parse_discovery(discovery_frame(port=0xFF00192C), HOST, IDENTIFIER),
                         (HOST, 6444, 2, False, None, None))
        payload = bytearray(42)
        payload[:4] = ipaddress.IPv4Address(HOST).packed[::-1]
        payload[4:8] = (6444).to_bytes(4, "little")
        payload[40] = 255
        with self.assertRaises(lan.LanReadError):
            lan._parse_discovery(discovery_frame(payload_override=bytes(payload)), HOST, IDENTIFIER)

    def test_same_id_on_different_endpoints_is_ambiguous(self):
        protocol = lan._DiscoveryProtocol(IDENTIFIER)
        protocol.datagram_received(discovery_frame(), (HOST, 6445))
        protocol.datagram_received(discovery_frame(), (HOST, 20086))
        self.assertFalse(protocol.ambiguous)
        self.assertEqual(protocol.matching_responses, 2)
        other = "192.168.3.9"
        protocol.datagram_received(discovery_frame(host=other), (other, 6445))
        self.assertTrue(protocol.ambiguous)
        self.assertEqual(protocol.matching_responses, 3)

    def test_model_code_and_subtype_are_separate_from_private_identity(self):
        for version in (2, 3):
            for subtype in (0, 0x1234, 65535):
                with self.subTest(version=version, subtype=subtype):
                    frame = discovery_frame(version=version, payload_override=model_discovery_payload(subtype=subtype))
                    result = lan._parse_discovery(frame, HOST, IDENTIFIER)
                    self.assertEqual(result, (HOST, 6444, version, False, '00000Q1A', subtype))
                    protocol = lan._DiscoveryProtocol(IDENTIFIER)
                    protocol.datagram_received(frame, (HOST, 6445))
                    found = lan.DiscoveredAppliance(HOST, 6444, IDENTIFIER, version, 1, 2,
                        lan._DISCOVERY_PROOF, False, protocol.protocol_model_code,
                        protocol.protocol_subtype, protocol.model_metadata_conflict)
                    summary = found.safe_summary()
                    self.assertEqual(summary['protocol_model_code'], '00000Q1A')
                    self.assertEqual(summary['protocol_subtype'], subtype)
                    for rendered in (repr(found), json.dumps(summary)):
                        for private in (HOST, IDENTIFIER, PRIVATE_SERIAL.decode(), 'net_ac_test'):
                            self.assertNotIn(private, rendered)

    def test_subtype_needs_two_bytes_and_invalid_model_bytes_stay_unknown(self):
        name = b'net_ac_test'
        payload = model_discovery_payload(subtype=0x1234, name=name)
        for length in (57 + len(name), 58 + len(name), 59 + len(name)):
            with self.subTest(length=length):
                result = lan._parse_discovery(discovery_frame(payload_override=payload[:length]), HOST, IDENTIFIER)
                self.assertEqual(result[4], '00000Q1A')
                self.assertEqual(result[5], 0x1234 if length == 59 + len(name) else None)
        for model_code in (b'\x00' * 8, b'\xff' * 8, b'000 Q1A ', b'00000Q1\n', b'0123-567'):
            with self.subTest(model_code=model_code):
                result = lan._parse_discovery(discovery_frame(payload_override=model_discovery_payload(model_code)), HOST, IDENTIFIER)
                self.assertIsNone(result[4])
                self.assertEqual(result[5], 0)

    def test_conflicting_model_metadata_cannot_unlock_a_model_specific_decoder(self):
        for code, subtype in ((b'00000Q1B', 0), (b'00000Q1A', 1)):
            with self.subTest(code=code, subtype=subtype):
                protocol = lan._DiscoveryProtocol(IDENTIFIER)
                first = discovery_frame(payload_override=model_discovery_payload())
                conflict = discovery_frame(payload_override=model_discovery_payload(code, subtype))
                for frame in (first, conflict, first):
                    protocol.datagram_received(frame, (HOST, 6445))
                self.assertFalse(protocol.ambiguous)  # The endpoint still agrees.
                self.assertTrue(protocol.model_metadata_conflict)
                self.assertIsNone(protocol.protocol_model_code)
                self.assertIsNone(protocol.protocol_subtype)
        protocol = lan._DiscoveryProtocol(IDENTIFIER)
        for frame in (discovery_frame(), discovery_frame(payload_override=model_discovery_payload()), discovery_frame()):
            protocol.datagram_received(frame, (HOST, 6445))
        self.assertFalse(protocol.model_metadata_conflict)
        self.assertEqual(protocol.protocol_model_code, '00000Q1A')
        self.assertEqual(protocol.protocol_subtype, 0)


class NoNetworkAsyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Prevent any accidental real network call in the entire async suite.
        self.tcp_guard = patch.object(asyncio.BaseEventLoop, "create_connection",
                                     new=AsyncMock(side_effect=AssertionError("real TCP forbidden")))
        self.udp_guard = patch.object(asyncio.BaseEventLoop, "create_datagram_endpoint",
                                     new=AsyncMock(side_effect=AssertionError("real UDP forbidden")))
        self.tcp_guard.start()
        self.udp_guard.start()
        self.addCleanup(self.tcp_guard.stop)
        self.addCleanup(self.udp_guard.stop)

    async def fake_discover(self, replies, *, cancel=False):
        loop = asyncio.get_running_loop()
        transport = FakeTransport()
        async def open_endpoint(factory, **kwargs):
            self.assertEqual(kwargs, {"local_addr": ("0.0.0.0", 0),
                                      "family": lan.socket.AF_INET, "allow_broadcast": True})
            protocol = factory()
            protocol.connection_made(transport)
            for payload, address in replies:
                protocol.datagram_received(payload, (address, 6445))
            return transport, protocol
        async def wait(_):
            if cancel:
                raise asyncio.CancelledError
        with patch.object(loop, "create_datagram_endpoint", side_effect=open_endpoint), \
                patch.object(lan.asyncio, "sleep", side_effect=wait):
            try:
                found = await lan.discover_appliance(IDENTIFIER)
            finally:
                self.assertTrue(transport.closed)
                self.assertEqual(transport.sent, [
                    (lan.DISCOVERY_MSG, ("255.255.255.255", 6445)),
                    (lan.DISCOVERY_MSG, ("255.255.255.255", 20086)),
                ])
        return found

    async def test_discovery_sends_exactly_two_packets_and_closes(self):
        for version in (2, 3):
            with self.subTest(version=version):
                found = await self.fake_discover([(discovery_frame(
                    version=version, payload_override=model_discovery_payload()), HOST)])
                self.assertEqual(found.version, version)
                self.assertEqual(found.safe_summary()["udp_datagrams_sent"], 2)
                self.assertEqual(found.safe_summary()["protocol_model_code"], '00000Q1A')
                self.assertEqual(found.safe_summary()["protocol_subtype"], 0)
                self.assertIs(found.safe_summary()["model_metadata_conflict"], False)

    async def test_fixed_receivers_are_optional_receive_only_and_share_validation(self):
        loop = asyncio.get_running_loop()
        frame = discovery_frame(version=3, payload_override=model_discovery_payload())
        for reply_port in (0, 7083, 15000, None):
            with self.subTest(reply_port=reply_port):
                sockets = {}
                protocols = {}
                async def open_endpoint(factory, **kwargs):
                    port = kwargs["local_addr"][1]
                    self.assertEqual(kwargs["local_addr"][0], "0.0.0.0")
                    if port == 7083 and reply_port == 15000:
                        raise OSError("occupied")
                    transport = sockets[port] = FakeTransport()
                    protocol = protocols[port] = factory()
                    protocol.connection_made(transport)
                    if port == 0:
                        if reply_port is not None:
                            protocols[reply_port].datagram_received(frame, (HOST, 6445))
                        # Unrelated appliances must not be accepted.
                        protocol.datagram_received(discovery_frame(identifier="111"), (HOST, 6445))
                    return transport, protocol
                async def wait(_):
                    return None
                with patch.object(loop, "create_datagram_endpoint", side_effect=open_endpoint), \
                        patch.object(lan.asyncio, "sleep", side_effect=wait):
                    if reply_port is None:
                        with self.assertRaises(lan.LanReadError) as ctx:
                            await lan.discover_appliance(IDENTIFIER, listen_fixed_ports=True)
                        summary = ctx.exception.details
                        self.assertEqual(summary["status"], "discovery_timeout")
                    else:
                        found = await lan.discover_appliance(IDENTIFIER, listen_fixed_ports=True)
                        summary = found.safe_summary()
                        self.assertEqual(found.version, 3)
                expected_open = [15000] if reply_port == 15000 else [7083, 15000]
                self.assertEqual(summary["fixed_receive_ports_open"], expected_open)
                expected_channels = [] if reply_port is None else [
                    "ephemeral" if reply_port == 0 else str(reply_port)]
                self.assertEqual(summary["matching_receive_channels"], expected_channels)
                self.assertEqual(summary["udp_datagrams_sent"], 2)
                self.assertTrue(all(sock.closed for sock in sockets.values()))
                self.assertEqual(len(sockets[0].sent), 2)
                self.assertTrue(all(not sockets[p].sent for p in expected_open))

    async def test_fixed_receiver_cleanup_on_cancellation(self):
        loop = asyncio.get_running_loop()
        sockets = []
        async def open_endpoint(factory, **kwargs):
            transport = FakeTransport()
            sockets.append(transport)
            protocol = factory()
            protocol.connection_made(transport)
            if kwargs["local_addr"][1] == 15000:
                raise asyncio.CancelledError
            return transport, protocol
        with patch.object(loop, "create_datagram_endpoint", side_effect=open_endpoint):
            with self.assertRaises(asyncio.CancelledError):
                await lan.discover_appliance(IDENTIFIER, listen_fixed_ports=True)
        self.assertEqual(len(sockets), 2)
        self.assertTrue(all(sock.closed for sock in sockets))
        self.assertTrue(all(not sock.sent for sock in sockets))

    async def test_extended_discovery_reports_versions_and_conflicts_only(self):
        name = b"net_ac_test"
        base = 41 + len(name)
        payload = bytearray(model_discovery_payload(name=name))
        payload.extend(b"\x00" * 40)
        payload[base + 4:base + 8] = (3).to_bytes(4, "little")
        payload[base + 8] = 8
        payload[base + 37:base + 53] = b"PRIVATE-TAIL-ID!"
        frame = discovery_frame(version=3, payload_override=payload)
        found = await self.fake_discover([(frame, HOST)])
        summary = found.safe_summary()
        self.assertEqual(summary["udp_discovery_version"], 3)
        self.assertEqual(summary["appliance_protocol_code"], 8)
        self.assertIs(summary["transport_metadata_conflict"], False)
        self.assertNotIn("PRIVATE-TAIL-ID", json.dumps(summary))
        self.assertNotIn(b"PRIVATE-TAIL-ID!".hex(), json.dumps(summary))

        changed = bytearray(payload)
        changed[base + 4:base + 8] = (4).to_bytes(4, "little")
        found = await self.fake_discover([
            (frame, HOST),
            (discovery_frame(version=3, payload_override=changed), HOST),
        ])
        summary = found.safe_summary()
        self.assertIs(summary["transport_metadata_conflict"], True)
        self.assertNotIn("udp_discovery_version", summary)
        self.assertNotIn("appliance_protocol_code", summary)

        short = bytes(payload[:base + 7])
        result = lan._parse_discovery(discovery_frame(payload_override=short), HOST,
                                      IDENTIFIER, include_transport_metadata=True)
        self.assertEqual(result[6:8], (None, None))
        result = lan._parse_discovery(discovery_frame(payload_override=payload[:base + 8]),
                                      HOST, IDENTIFIER, include_transport_metadata=True)
        self.assertEqual(result[6:8], (3, None))

    async def test_advertised_version_and_connection_counts_are_bounded(self):
        name = b"net_ac_test"
        base = 41 + len(name)
        payload = bytearray(model_discovery_payload(name=name))
        payload.extend(bytes(37))
        payload[base + 28:base + 34] = bytes.fromhex("210001012312")
        payload[base + 34:base + 37] = bytes((1, 4, 2))
        frame = discovery_frame(version=3, payload_override=payload)
        found = await self.fake_discover([(frame, HOST)])
        summary = found.safe_summary()
        self.assertEqual(summary["advertised_protocol_version"], "210001012312")
        self.assertIs(summary["advertised_server_connected"], True)
        self.assertEqual(summary["advertised_max_tcp_count"], 4)
        self.assertEqual(summary["advertised_current_tcp_count"], 2)

        # A change in live counts invalidates only the connection snapshot.
        changed = bytearray(payload)
        changed[base + 36] = 3
        found = await self.fake_discover([
            (frame, HOST),
            (discovery_frame(version=3, payload_override=changed), HOST),
        ])
        summary = found.safe_summary()
        self.assertIs(summary["connection_metadata_conflict"], True)
        self.assertNotIn("advertised_server_connected", summary)
        self.assertNotIn("advertised_current_tcp_count", summary)
        self.assertEqual(summary["advertised_protocol_version"], "210001012312")

        # Missing or structurally invalid metadata never becomes a measurement.
        changed[base + 28] = 0xff
        changed[base + 34:base + 37] = bytes((3, 1, 5))
        found = await self.fake_discover([
            (discovery_frame(version=3, payload_override=changed), HOST),
        ])
        summary = found.safe_summary()
        for key in ("advertised_protocol_version", "advertised_server_connected",
                    "advertised_max_tcp_count", "advertised_current_tcp_count"):
            self.assertNotIn(key, summary)
        short = payload[:base + 33]
        found = await self.fake_discover([
            (discovery_frame(version=3, payload_override=short), HOST),
        ])
        self.assertNotIn("advertised_protocol_version", found.safe_summary())

    async def test_v3_trailer_classified_without_disclosing_id(self):
        frame = discovery_frame(version=3)
        cases = (
            (bytes(16), "all_zero"),
            (bytes.fromhex(cloud._lan_udpid(IDENTIFIER, "little")), "derived_little"),
            (bytes.fromhex(cloud._lan_udpid(IDENTIFIER, "big")), "derived_big"),
            (b"\x91" * 16, "different"),
        )
        for suffix, relation in cases:
            with self.subTest(relation=relation):
                found = await self.fake_discover([(frame[:-16] + suffix, HOST)])
                self.assertEqual(found.safe_summary()["v3_trailer_relation"], relation)
                self.assertNotIn(suffix.hex(), json.dumps(found.safe_summary()))
        found = await self.fake_discover([
            (frame, HOST),
            (frame[:-16] + b"\x91" * 16, HOST),
        ])
        self.assertEqual(found.safe_summary()["v3_trailer_relation"], "mixed_observations")
        found = await self.fake_discover([(discovery_frame(version=2), HOST)])
        self.assertNotIn("v3_trailer_relation", found.safe_summary())

    async def test_discovery_failure_categories_and_cancellation_cleanup(self):
        other = "192.168.3.9"
        examples = [([], "discovery_timeout"),
                    ([(discovery_frame(name=b"net_cc_test"), HOST)], "invalid_discovery"),
                    ([(discovery_frame(), HOST), (discovery_frame(host=other), other)], "discovery_ambiguous")]
        for replies, status in examples:
            with self.subTest(status=status), self.assertRaises(lan.LanReadError) as ctx:
                await self.fake_discover(replies)
            self.assertEqual(ctx.exception.details, {
                "status": status, "stage": "discovery", "udp_datagrams_sent": 2})
        with self.assertRaises(asyncio.CancelledError):
            await self.fake_discover([], cancel=True)

    async def test_discovery_rejects_bad_selection_without_opening_socket(self):
        for identifier in (None, True, "", "bad", "0", 2**48):
            with self.subTest(identifier=identifier), self.assertRaises(lan.LanReadError) as ctx:
                await lan.discover_appliance(identifier)
            self.assertEqual(ctx.exception.details["udp_datagrams_sent"], 0)
        for timeout in (0, 4, float("nan"), True):
            with self.assertRaises(ValueError):
                await lan.discover_appliance(IDENTIFIER, timeout=timeout)

    async def test_client_requires_proven_discovery_and_exact_matching_credentials(self):
        unproven = lan.DiscoveredAppliance(HOST, 6444, IDENTIFIER, 2, 1, 2)
        with self.assertRaises(lan.LanReadError):
            lan.LanReadClient(unproven)
        for supplied in (None, {}, credentials("999")):
            client = lan.LanReadClient(proven_appliance(3), supplied)
            with self.subTest(credential_type=type(supplied).__name__), self.assertRaises(lan.LanReadError) as ctx:
                await client.authenticate()
            self.assertEqual(ctx.exception.details["status"], "missing_lan_credentials")
            self.assertEqual(client.safe_summary()["authentication_attempts"], 0)
            with self.assertRaises(lan.LanReadError):
                await client.send_read(IDENTIFIER, ac.GetStateCommand())
            self.assertEqual(client.safe_summary()["read_attempts"], 0)
            await client.close()

    async def test_v2_authentication_does_not_open_network(self):
        client = lan.LanReadClient(proven_appliance(2))
        await client.authenticate()
        self.assertEqual(client.safe_summary(), {"lan_version": 2, "authentication_attempts": 0, "read_attempts": 0})
        self.assertIsNone(client._lan._protocol)
        await client.close()

    async def test_v3_uses_one_explicit_handshake_and_drops_cloud_credentials(self):
        client = lan.LanReadClient(proven_appliance(3), credentials())
        protocol = ready_protocol(3)
        protocol._local_key = None
        async def do_auth(token, key):
            self.assertEqual(token, b"PRIVATE-TOKEN")
            self.assertEqual(key, b"K" * 32)
            protocol._local_key = b"L" * 32
        protocol.authenticate = AsyncMock(side_effect=do_auth)
        async def connect():
            self.assertEqual(client._lan._protocol_version, 3)
            client._lan._protocol = protocol
        with patch.object(client._lan, "_connect", side_effect=connect), \
                patch.object(lan.asyncio, "sleep", new=AsyncMock()):
            await client.authenticate()
            await client.authenticate()  # Idempotent success, no second handshake.
        protocol.authenticate.assert_awaited_once()
        self.assertEqual(client.safe_summary()["authentication_attempts"], 1)
        self.assertIsNone(client._credentials)
        self.assertIsNone(client._lan._token)
        self.assertIsNone(client._lan._key)
        await client.close()
        self.assertIsNone(protocol._local_key)
        self.assertTrue(protocol._transport.closed)
        self.assertIsNone(client._lan._protocol)

    async def test_v3_failed_handshake_never_retries_reads_or_falls_back_to_v2(self):
        for failure, status in ((AuthenticationError("PRIVATE-KEY"), "lan_authentication_failed"),
                                (TimeoutError("PRIVATE-HOST"), "timeout")):
            client = lan.LanReadClient(proven_appliance(3), credentials())
            protocol = ready_protocol(3)
            protocol._local_key = None
            protocol.authenticate = AsyncMock(side_effect=failure)
            async def connect():
                self.assertEqual(client._lan._protocol_version, 3)
                client._lan._protocol = protocol
            with patch.object(client._lan, "_connect", side_effect=connect):
                with self.subTest(status=status), self.assertRaises(lan.LanReadError) as ctx:
                    await client.authenticate()
            self.assertEqual(ctx.exception.details["status"], status)
            self.assertNotIn("PRIVATE", json.dumps(ctx.exception.details))
            protocol.authenticate.assert_awaited_once()
            with self.assertRaises(lan.LanReadError):
                await client.send_read(IDENTIFIER, ac.GetStateCommand())
            self.assertEqual(client.safe_summary()["read_attempts"], 0)
            self.assertEqual(client._lan._protocol_version, 3)

    async def test_adapter_blocks_implicit_authentication_and_forces_one_retry_budget(self):
        adapter = lan._SingleAttemptLAN(proven_appliance(3), 1)
        protocol = ready_protocol(3)
        protocol._local_key = None
        adapter._protocol = protocol
        with patch.object(LAN, "authenticate", new=AsyncMock()) as parent_auth:
            with self.assertRaises(lan.LanReadError):
                await adapter.authenticate()
            parent_auth.assert_not_awaited()
            with self.assertRaises(lan.LanReadError):
                await adapter.send(cloud.read_command_frame(ac.GetStateCommand()), retries=99)
            parent_auth.assert_not_awaited()
            adapter._explicit_auth = True
            await adapter.authenticate(b"t", b"k" * 32, retries=99)
            self.assertEqual(parent_auth.await_args.kwargs, {"retries": 1})
            with self.assertRaises(lan.LanReadError):
                await adapter.authenticate(b"t", b"k" * 32)
            parent_auth.assert_awaited_once()
        # The replacement sender does not call upstream's automatic auth/retry
        # machinery. Even a caller-supplied retries argument cannot add writes.
        adapter = lan._SingleAttemptLAN(proven_appliance(), 0.1)
        protocol = ready_protocol()
        adapter._protocol = protocol
        adapter._expectation = (3, 0xC0, None)
        protocol._transport.on_write = lambda packet: protocol._queue.put_nowait(signed_v2(state_frame()))
        with patch.object(LAN, "send", new=AsyncMock(side_effect=AssertionError("no retry machinery"))):
            result = await adapter.send(cloud.read_command_frame(ac.GetStateCommand()), retries=99)
        self.assertEqual(result, [state_frame()])
        self.assertEqual(len(protocol._transport.sent), 1)

    async def test_read_only_gate_and_id_match_precede_connection(self):
        client = lan.LanReadClient(proven_appliance())
        await client.authenticate()
        client._lan.send = AsyncMock()
        class FakeKnown(cloud.KnownReadCommand):
            pass
        bad = [ac.SetStateCommand(), ac.ToggleDisplayCommand(), ac.GetGroupDataCommand(4),
               ac.GetCapabilitiesCommand(), b"\xaa", FakeKnown("state_lua")]
        changed = cloud.KnownReadCommand("state_lua")
        object.__setattr__(changed, "variant", "display")
        bad.append(changed)
        for command in bad:
            with self.assertRaises(lan.LanReadError) as ctx:
                await client.send_read(IDENTIFIER, command)
            self.assertEqual(ctx.exception.details["status"], "read_not_allowed")
        with self.assertRaises(lan.LanReadError):
            await client.send_read("999", ac.GetStateCommand())
        client._lan.send.assert_not_awaited()
        self.assertEqual(client.safe_summary()["read_attempts"], 0)

    async def test_rebuilt_queries_decode_only_expected_reply_family(self):
        cases = [(ac.GetStateCommand(), state_frame(), ac.StateResponse),
                 (ac.GetGroupDataCommand(1), group_frame(1), ac.Group1Response)]
        for variant in ("state_lua", "group1_compact", "group4_lua", "group4_compact"):
            group = 1 if variant == "group1_compact" else 4
            cases.append((cloud.KnownReadCommand(variant),
                          state_frame() if variant == "state_lua" else group_frame(group),
                          ac.StateResponse if variant == "state_lua" else (ac.Group1Response if group == 1 else ac.Group4Response)))
        cases.extend([
            (cloud.KnownReadCommand("appliance_info"),
             aa_frame(b"PRIVATE-SERIAL", message_type=0xA0, body_crc=False), cloud.ApplianceInfoResponse),
            (cloud.KnownReadCommand("capabilities_lua_first"),
             aa_frame(b"\xb5\x01\x16\x02\x01\x04"), cloud.CapabilitiesDeclarationResponse),
            (cloud.KnownReadCommand("capabilities_lua_second"),
             aa_frame(b"\xb5\x00"), cloud.CapabilitiesDeclarationResponse),
        ])
        for command, raw_reply, expected in cases:
            client = lan.LanReadClient(proven_appliance())
            await client.authenticate()
            client._lan.send = AsyncMock(return_value=[raw_reply])
            if type(command) is ac.GetStateCommand:
                command.tobytes = lambda: ac.SetStateCommand().tobytes()
            with self.subTest(kind=type(command).__name__):
                result = await client.send_read(IDENTIFIER, command)
            self.assertIs(type(result), expected)
            self.assertEqual(client._lan.send.await_args.kwargs, {"retries": 1})
            sent = client._lan.send.await_args.args[0]
            self.assertIn(sent[9], (3, 0xA0))
            self.assertEqual(cloud.response_metadata(result)["message_type"], raw_reply[9])
            self.assertEqual(client.safe_summary()["read_attempts"], 1)
            await client.close()

    async def test_preexisting_state_is_flushed_and_unsolicited_types_are_not_replies(self):
        client = lan.LanReadClient(proven_appliance(), timeout=0.1)
        await client.authenticate()
        protocol = ready_protocol()
        protocol._queue.put_nowait(signed_v2(state_frame(24)))  # Old solicited C0.
        def on_write(packet):
            protocol._queue.put_nowait(signed_v2(state_frame(23, message_type=5)))
            protocol._queue.put_nowait(signed_v2(state_frame(26)))
            protocol._queue.put_nowait(signed_v2(state_frame(22)))  # Extra spontaneous packet.
        protocol._transport.on_write = on_write
        client._lan._protocol = protocol
        result = await client.send_read(IDENTIFIER, ac.GetStateCommand())
        self.assertEqual(result.target_temperature, 26)
        self.assertEqual(len(protocol._transport.sent), 1)
        self.assertTrue(protocol._queue.empty())
        await client.close()

    async def test_wrong_group_is_ignored_without_another_query(self):
        client = lan.LanReadClient(proven_appliance(), timeout=0.1)
        await client.authenticate()
        protocol = ready_protocol()
        def on_write(packet):
            protocol._queue.put_nowait(signed_v2(group_frame(4)))
            protocol._queue.put_nowait(signed_v2(group_frame(1)))
        protocol._transport.on_write = on_write
        client._lan._protocol = protocol
        result = await client.send_read(IDENTIFIER, ac.GetGroupDataCommand(1))
        self.assertIs(type(result), ac.Group1Response)
        self.assertEqual(len(protocol._transport.sent), 1)
        await client.close()

    async def test_notification_only_times_out_once_and_does_not_become_a_measurement(self):
        client = lan.LanReadClient(proven_appliance(), timeout=0.02)
        await client.authenticate()
        protocol = ready_protocol()
        protocol._transport.on_write = lambda packet: protocol._queue.put_nowait(
            signed_v2(state_frame(23, message_type=5)))
        client._lan._protocol = protocol
        with self.assertRaises(lan.LanReadError) as ctx:
            await client.send_read(IDENTIFIER, ac.GetStateCommand())
        self.assertEqual(ctx.exception.details["status"], "no_reply")
        self.assertEqual(len(protocol._transport.sent), 1)
        self.assertEqual(cloud.response_metadata(ctx.exception), {})
        await client.close()

    async def test_expired_v3_session_blocks_reads_without_implicit_handshake(self):
        client = lan.LanReadClient(proven_appliance(3), credentials())
        client._authenticated = True
        protocol = ready_protocol(3)
        protocol._local_key = None
        client._lan._protocol = protocol
        client._lan.send = AsyncMock()
        with self.assertRaises(lan.LanReadError) as ctx:
            await client.send_read(IDENTIFIER, ac.GetStateCommand())
        self.assertEqual(ctx.exception.details["status"], "lan_authentication_failed")
        client._lan.send.assert_not_awaited()
        self.assertEqual(client.safe_summary()["read_attempts"], 0)
        await client.close()

    async def authenticated_v3_client(self, timeout=0.08):
        client = lan.LanReadClient(proven_appliance(3), credentials(), timeout=timeout)
        protocol = ready_protocol(3)
        protocol._local_key = None
        async def do_auth(token, key):
            protocol._local_key = b"L" * 32
        protocol.authenticate = AsyncMock(side_effect=do_auth)
        async def connect():
            client._lan._protocol = protocol
        with patch.object(client._lan, "_connect", side_effect=connect), \
                patch.object(lan.asyncio, "sleep", new=AsyncMock()):
            await client.authenticate()
        return client, protocol

    async def test_v3_timeout_preserves_tcp_and_fragmented_late_c1_is_not_final_c0(self):
        client, protocol = await self.authenticated_v3_client()
        late = encrypted_v3_reply(group_frame(1))
        def on_write(packet):
            number = len(protocol._transport.sent)
            if number == 1:
                protocol.data_received(encrypted_v3_reply(state_frame(25)))
            elif number == 2:
                protocol.data_received(late[:20])  # Incomplete C1 before timeout.
            elif number == 3:
                protocol.data_received(late[20:] + encrypted_v3_reply(state_frame(26)))
        protocol._transport.on_write = on_write
        # Exercise the actual asynchronous outer deadline used by the worker,
        # not a mock raising TimeoutError. The adapter reserves a margin.
        first = await asyncio.wait_for(client.send_read(IDENTIFIER, ac.GetStateCommand()), 0.08)
        self.assertEqual(first.target_temperature, 25)
        with self.assertRaises(lan.LanReadError) as ctx:
            await asyncio.wait_for(client.send_read(IDENTIFIER, ac.GetGroupDataCommand(1)), 0.08)
        self.assertEqual(ctx.exception.details["status"], "no_reply")
        self.assertTrue(protocol.alive)
        self.assertTrue(protocol.authenticated)
        self.assertEqual(len(protocol._buffer), 20)
        last = await asyncio.wait_for(client.send_read(IDENTIFIER, ac.GetStateCommand()), 0.08)
        self.assertEqual(last.target_temperature, 26)
        self.assertEqual(client.safe_summary(), {
            "lan_version": 3, "authentication_attempts": 1, "read_attempts": 3})
        protocol.authenticate.assert_awaited_once()
        self.assertEqual(len(protocol._transport.sent), 3)
        await client.close()

    async def test_v3_dead_tcp_is_not_hidden_by_timeout_and_does_not_reauthenticate(self):
        client, protocol = await self.authenticated_v3_client()
        def on_write(packet):
            if len(protocol._transport.sent) == 1:
                protocol.data_received(encrypted_v3_reply(state_frame()))
            else:
                protocol._transport.close()
        protocol._transport.on_write = on_write
        await client.send_read(IDENTIFIER, ac.GetStateCommand())
        with self.assertRaises(lan.LanReadError) as ctx:
            await asyncio.wait_for(client.send_read(IDENTIFIER, ac.GetGroupDataCommand(1)), 0.08)
        self.assertEqual(ctx.exception.details["status"], "no_reply")
        with self.assertRaises(lan.LanReadError) as ctx:
            await client.send_read(IDENTIFIER, ac.GetStateCommand())
        self.assertEqual(ctx.exception.details["status"], "lan_authentication_failed")
        self.assertEqual(client.safe_summary()["read_attempts"], 2)
        protocol.authenticate.assert_awaited_once()
        self.assertEqual(len(protocol._transport.sent), 2)
        await client.close()

    async def test_real_cancellation_closes_session_and_clears_keys_and_partial_buffer(self):
        client, protocol = await self.authenticated_v3_client(timeout=0.2)
        protocol._buffer.extend(b"\x83\x70")
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(client.send_read(IDENTIFIER, ac.GetStateCommand()), 0.01)
        self.assertTrue(protocol._transport.closed)
        self.assertIsNone(protocol._local_key)
        self.assertFalse(protocol._buffer)
        self.assertTrue(client._closed)

    async def test_malformed_reply_and_error_text_do_not_leak_or_reuse_metadata(self):
        client = lan.LanReadClient(proven_appliance())
        await client.authenticate()
        client._lan.send = AsyncMock(side_effect=[[state_frame()],
                                                 RuntimeError("PRIVATE-SERIAL-TOKEN-HOST"),
                                                 []])
        first = await client.send_read(IDENTIFIER, ac.GetStateCommand())
        self.assertTrue(cloud.response_metadata(first))
        for status in ("invalid_frame", "no_reply"):
            with self.assertRaises(lan.LanReadError) as ctx:
                await client.send_read(IDENTIFIER, ac.GetStateCommand())
            self.assertEqual(ctx.exception.details["status"], status)
            self.assertEqual(cloud.response_metadata(ctx.exception), {})
            self.assertNotIn("PRIVATE", json.dumps(ctx.exception.details))
        for rendered in (repr(client), json.dumps(client.safe_summary())):
            self.assertNotIn(HOST, rendered)
            self.assertNotIn(IDENTIFIER, rendered)
        await client.close()


if __name__ == "__main__":
    unittest.main()
