"""Chromecast group leader failover regression tests; no speakers or Spotify credentials required."""

import socket
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import UUID

from pychromecast import CastInfo
from pychromecast.const import CAST_TYPE_GROUP

from spotifywebapipython.models import (
    SpotifyConnectDevice,
    SpotifyConnectDevices,
    ZeroconfDiscoveryResult,
)
from spotifywebapipython.models.zeroconfproperty import ZeroconfProperty
from spotifywebapipython.spotifyconnect.spotifyconnectdirectorytask import (
    SpotifyConnectDirectoryTask,
)
from spotifywebapipython.zeroconfapi import ZeroconfGetInfo


def _make_discovery(
    name: str,
    uuid_str: str,
    ip: str,
    port: int,
    is_group: bool = True,
    mdns_name: str = None,
) -> ZeroconfDiscoveryResult:
    d = ZeroconfDiscoveryResult()
    d.DeviceName = name
    d.Key = uuid_str
    d.HostIpAddresses = [ip]
    d.HostIpPort = port
    d.Id = '"%s" (%s:%s)' % (name, ip, port)
    d.IsChromeCast = True
    d.Name = mdns_name or ("Google-Cast-Group-%s._googlecast._tcp.local." % uuid_str.replace("-", "").upper())
    d.Server = d.Name
    d.ServerKey = d.Name
    d.ServiceType = "_googlecast._tcp.local."
    if is_group:
        d.Properties.append(ZeroconfProperty("cast_type", "group"))
    return d


def _make_device(
    name: str,
    device_id: str,
    uuid_str: str,
    ip: str,
    port: int,
    is_group: bool = True,
    mdns_name: str = None,
) -> SpotifyConnectDevice:
    dev = SpotifyConnectDevice()
    dev.Name = name
    dev.Id = device_id
    info = ZeroconfGetInfo()
    info.DeviceId = device_id
    info.RemoteName = name
    dev.DeviceInfo = info
    dev.DiscoveryResult = _make_discovery(name, uuid_str, ip, port, is_group=is_group, mdns_name=mdns_name)
    return dev


class CastGroupLeaderFailoverTest(unittest.TestCase):
    GROUP_UUID = "bbe61dcf-b44b-4521-810e-bd25ec94e6f2"
    MEMBER_A_UUID = "4897b292-d7e0-d119-5595-92c831bbc2cd"
    MEMBER_B_UUID = "c8363404-e5e9-e547-f283-abec2b61d36d"
    OLD_LEADER_IP = "192.168.86.88"
    NEW_LEADER_IP = "192.168.86.23"
    NEW_LEADER_IPV6_MAPPED = "::ffff:c0a8:5617"  # 192.168.86.23
    GROUP_PORT = 32047

    def setUp(self):
        for name in ("connect", "connect_ex"):
            network = patch.object(
                socket.socket, name, side_effect=AssertionError("Network forbidden")
            )
            network.start()
            self.addCleanup(network.stop)

        self.directory = object.__new__(SpotifyConnectDirectoryTask)
        threading.Thread.__init__(self.directory, name="SpotifyConnectDirectoryTask-test")
        self.directory._InitialDiscoveryTimeout = 3.0
        self.directory.is_alive = lambda: True
        self.directory._SpotifyConnectDevices_RLock = threading.RLock()
        self.directory._SpotifyConnectDevices = SpotifyConnectDevices()
        self.directory._CastMultiZoneControllers = {}
        self.directory._CastMultiZoneManager = MagicMock()
        self.directory._CastMultiZoneManagerListeners = {}
        self.directory._CastAppTasks = {}
        self.directory._CastBrowser = SimpleNamespace(devices={}, services={})
        self.directory._ZeroconfInstance = MagicMock()
        self.directory.WaitForActivationComplete = threading.Event()
        self.directory.WaitForActivationComplete.set()
        self.directory.WaitForTransferComplete = threading.Event()
        self.directory.WaitForTransferComplete.set()
        self.directory._RaiseDeviceUpdated = MagicMock()
        self.directory._RaiseDeviceAdded = MagicMock()

        self.group_device = _make_device(
            "Morning speakers",
            "f4df64cd49a57b8fb2a6585b3149c629",
            self.GROUP_UUID,
            self.OLD_LEADER_IP,
            self.GROUP_PORT,
            is_group=True,
        )
        self.member_a = _make_device(
            "Emily's Speaker",
            "16f8ad288a32e05c03b5f9b8966187f8",
            self.MEMBER_A_UUID,
            self.OLD_LEADER_IP,
            8009,
            is_group=False,
        )
        self.member_b = _make_device(
            "Steve's Speaker",
            "a14972a667bab0ffd86f38caac2f7c32",
            self.MEMBER_B_UUID,
            self.NEW_LEADER_IP,
            8009,
            is_group=False,
        )
        self.directory._SpotifyConnectDevices.Items.extend([
            self.group_device,
            self.member_a,
            self.member_b,
        ])
        self.directory._CastMultiZoneControllers[self.GROUP_UUID] = SimpleNamespace(
            members=[self.MEMBER_A_UUID, self.MEMBER_B_UUID]
        )

    def test_normalize_cast_host_address(self):
        norm = SpotifyConnectDirectoryTask._NormalizeCastHostAddress
        self.assertEqual(norm("::ffff:c0a8:5658"), "192.168.86.88")
        self.assertEqual(norm("::ffff:192.168.86.23"), "192.168.86.23")
        self.assertEqual(norm("192.168.86.23"), "192.168.86.23")
        self.assertEqual(norm("fe80::1"), "fe80::1")
        self.assertEqual(norm("speaker.local"), "speaker.local")
        self.assertIsNone(norm(None))
        self.assertEqual(norm(""), "")

    def test_verify_leader_unwraps_ipv4_mapped_ipv6_and_updates_endpoint(self):
        group_uuid = UUID(self.GROUP_UUID)
        fake_status = SimpleNamespace(
            groups=[
                SimpleNamespace(
                    uuid=group_uuid,
                    host=self.NEW_LEADER_IPV6_MAPPED,
                    port=self.GROUP_PORT,
                )
            ],
            dynamic_groups=[],
        )

        with patch(
            "spotifywebapipython.spotifyconnect.spotifyconnectdirectorytask.get_multizone_status",
            return_value=fake_status,
        ), patch("socket.create_connection") as mock_conn:
            mock_conn.return_value.__enter__.return_value = MagicMock()
            verified = self.directory._VerifyMultizoneGroupLeader(self.group_device)

        self.assertTrue(verified)
        self.assertEqual(self.group_device.DiscoveryResult.HostIpAddress, self.NEW_LEADER_IP)
        self.assertEqual(self.group_device.DiscoveryResult.HostIpPort, self.GROUP_PORT)
        self.assertEqual(
            self.group_device.DiscoveryResult.Id,
            '"Morning speakers" (%s:%s)' % (self.NEW_LEADER_IP, self.GROUP_PORT),
        )
        mock_conn.assert_called_once_with((self.NEW_LEADER_IP, self.GROUP_PORT), timeout=2.0)

    def test_verify_leader_continues_past_unreachable_candidate(self):
        """Regression test for format-string TypeError when first candidate fails to connect."""
        group_uuid = UUID(self.GROUP_UUID)
        status_old = SimpleNamespace(
            groups=[SimpleNamespace(uuid=group_uuid, host=self.OLD_LEADER_IP, port=self.GROUP_PORT)],
            dynamic_groups=[],
        )
        status_new = SimpleNamespace(
            groups=[SimpleNamespace(uuid=group_uuid, host=self.NEW_LEADER_IP, port=self.GROUP_PORT)],
            dynamic_groups=[],
        )

        def fake_mz_status(host, timeout=2.0):
            return status_old if host == self.OLD_LEADER_IP else status_new

        def fake_connect(addr, timeout=2.0):
            if addr[0] == self.OLD_LEADER_IP:
                raise ConnectionRefusedError("Connection refused")
            cm = MagicMock()
            cm.__enter__.return_value = MagicMock()
            return cm

        # Give OLD_LEADER_IP two votes so it is tried first and fails, forcing fallback to NEW_LEADER_IP.
        self.directory._CastMultiZoneControllers[self.GROUP_UUID] = SimpleNamespace(
            members=[self.MEMBER_A_UUID, self.MEMBER_A_UUID, self.MEMBER_B_UUID]
        )

        with patch(
            "spotifywebapipython.spotifyconnect.spotifyconnectdirectorytask.get_multizone_status",
            side_effect=fake_mz_status,
        ), patch("socket.create_connection", side_effect=fake_connect):
            verified = self.directory._VerifyMultizoneGroupLeader(self.group_device)

        self.assertTrue(verified)
        self.assertEqual(self.group_device.DiscoveryResult.HostIpAddress, self.NEW_LEADER_IP)

    def test_verify_leader_falls_back_to_cast_browser_when_no_members(self):
        group_uuid = UUID(self.GROUP_UUID)
        self.directory._CastMultiZoneControllers.clear()
        self.directory._CastBrowser.devices[group_uuid] = CastInfo(
            services=set(),
            uuid=group_uuid,
            model_name="Google Cast Group",
            friendly_name="Morning speakers",
            host=self.NEW_LEADER_IP,
            port=self.GROUP_PORT,
            cast_type=CAST_TYPE_GROUP,
            manufacturer="Google Inc.",
        )

        with patch("socket.create_connection") as mock_conn:
            mock_conn.return_value.__enter__.return_value = MagicMock()
            verified = self.directory._VerifyMultizoneGroupLeader(self.group_device)

        self.assertTrue(verified)
        self.assertEqual(self.group_device.DiscoveryResult.HostIpAddress, self.NEW_LEADER_IP)

    def test_add_cast_does_not_overwrite_verified_leader_ip(self):
        group_uuid = UUID(self.GROUP_UUID)
        incoming = _make_discovery(
            "Morning speakers",
            self.GROUP_UUID,
            self.OLD_LEADER_IP,
            self.GROUP_PORT,
            is_group=True,
            mdns_name="Google-Cast-Group-BBE61DCFB44B4521810EBD25EC94E6F2-1._googlecast._tcp.local.",
        )

        def fake_verify(sc_dev):
            sc_dev.DiscoveryResult.HostIpAddress = self.NEW_LEADER_IP
            sc_dev.DiscoveryResult.Id = '"%s" (%s:%s)' % (
                sc_dev.DiscoveryResult.DeviceName,
                self.NEW_LEADER_IP,
                self.GROUP_PORT,
            )
            return True

        with patch.object(self.directory, "_VerifyMultizoneGroupLeader", side_effect=fake_verify) as mock_verify:
            self.directory.OnServiceInfoAddedUpdatedChromecast(
                incoming, group_uuid, incoming.Name, "add_cast"
            )

        mock_verify.assert_called_once()
        self.assertEqual(self.group_device.DiscoveryResult.HostIpAddress, self.NEW_LEADER_IP)

    def test_update_cast_with_changed_ip_triggers_leader_verification(self):
        group_uuid = UUID(self.GROUP_UUID)
        incoming = _make_discovery(
            "Morning speakers",
            self.GROUP_UUID,
            self.NEW_LEADER_IP,
            self.GROUP_PORT,
            is_group=True,
            mdns_name="Google-Cast-Group-BBE61DCFB44B4521810EBD25EC94E6F2-1._googlecast._tcp.local.",
        )

        with patch.object(self.directory, "_VerifyMultizoneGroupLeader", return_value=True) as mock_verify:
            self.directory.OnServiceInfoAddedUpdatedChromecast(
                incoming, group_uuid, incoming.Name, "update_cast"
            )

        mock_verify.assert_called_once()
        self.assertEqual(self.group_device.DiscoveryResult.HostIpAddress, self.NEW_LEADER_IP)

    def test_update_cast_with_same_endpoint_is_still_ignored(self):
        group_uuid = UUID(self.GROUP_UUID)
        incoming = _make_discovery(
            "Morning speakers",
            self.GROUP_UUID,
            self.OLD_LEADER_IP,
            self.GROUP_PORT,
            is_group=True,
            mdns_name="Google-Cast-Group-BBE61DCFB44B4521810EBD25EC94E6F2-2._googlecast._tcp.local.",
        )

        with patch.object(self.directory, "_VerifyMultizoneGroupLeader") as mock_verify:
            self.directory.OnServiceInfoAddedUpdatedChromecast(
                incoming, group_uuid, incoming.Name, "update_cast"
            )

        mock_verify.assert_not_called()
        self.directory._RaiseDeviceUpdated.assert_not_called()

    def test_activate_cast_group_re_verifies_on_unreachable_cached_leader(self):
        group_uuid = UUID(self.GROUP_UUID)
        cast_info = CastInfo(
            services=set(),
            uuid=group_uuid,
            model_name="Google Cast Group",
            friendly_name="Morning speakers",
            host=self.OLD_LEADER_IP,
            port=self.GROUP_PORT,
            cast_type=CAST_TYPE_GROUP,
            manufacturer="Google Inc.",
        )
        self.directory._CastBrowser.devices[group_uuid] = cast_info
        self.directory.GetDevice = MagicMock(return_value=self.group_device)

        def fake_verify(sc_dev):
            sc_dev.DiscoveryResult.HostIpAddress = self.NEW_LEADER_IP
            sc_dev.DiscoveryResult.HostIpPort = self.GROUP_PORT
            sc_dev.DiscoveryResult.Id = '"Morning speakers" (%s:%s)' % (
                self.NEW_LEADER_IP,
                self.GROUP_PORT,
            )
            return True

        captured_hosts = []

        def fake_get_from_host(host, **kwargs):
            captured_hosts.append(host)
            raise RuntimeError("stop after capturing host")

        with patch("socket.create_connection", side_effect=ConnectionRefusedError("refused")), \
             patch.object(self.directory, "_VerifyMultizoneGroupLeader", side_effect=fake_verify) as mock_verify, \
             patch(
                 "spotifywebapipython.spotifyconnect.spotifyconnectdirectorytask.get_chromecast_from_host",
                 side_effect=fake_get_from_host,
             ):
            with self.assertRaises(Exception):
                self.directory.ActivateCastAppSpotify(
                    self.group_device.Id, transferPlayback=False
                )

        mock_verify.assert_called_once_with(self.group_device)
        self.assertEqual(len(captured_hosts), 1)
        self.assertEqual(captured_hosts[0][0], self.NEW_LEADER_IP)
        self.assertEqual(captured_hosts[0][1], self.GROUP_PORT)


if __name__ == "__main__":
    unittest.main()
