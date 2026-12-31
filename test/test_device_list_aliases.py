"""Device list alias regression test; no Spotify credentials or network required."""

import unittest

from spotifywebapipython.models.spotifyconnectdevice import SpotifyConnectDevice
from spotifywebapipython.models.spotifyconnectdevices import SpotifyConnectDevices
from spotifywebapipython.zeroconfapi import ZeroconfGetInfo

DEVICE_ID = "0123456789abcdef0123456789abcdef01234567"


class DeviceListAliasesTest(unittest.TestCase):

    def deviceList(self, *responses, **response):
        devices = SpotifyConnectDevices()
        for root in responses or [response]:
            scDevice = SpotifyConnectDevice()
            scDevice.DeviceInfo = ZeroconfGetInfo(root={"deviceID": DEVICE_ID, "deviceType": "SPEAKER", **root})
            devices.Items.append(scDevice)
        return [(device.Name, device.Id) for device in devices.GetDeviceList()]

    def test_empty_remote_name_uses_alias_name_and_device_id(self):
        aliases = [{"id": "1", "name": "Living Room", "isGroup": "false"}]
        self.assertEqual(self.deviceList(remoteName="", aliases=aliases), [("Living Room", DEVICE_ID)])

    def test_missing_remote_name_uses_alias_name_and_device_id(self):
        aliases = [{"id": "1", "name": "Living Room", "isGroup": "false"}]
        self.assertEqual(self.deviceList(aliases=aliases), [("Living Room", DEVICE_ID)])

    def test_first_alias_is_used_when_there_are_several(self):
        aliases = [{"id": "1", "name": "Zone A", "isGroup": "false"}, {"id": "2", "name": "Zone B", "isGroup": "false"}]
        self.assertEqual(self.deviceList(remoteName="", aliases=aliases), [("Zone A", DEVICE_ID)])

    def test_devices_are_sorted_by_displayed_name(self):
        speaker = {"remoteName": "", "aliases": [{"id": "1", "name": "Living Room", "isGroup": "false"}]}
        kitchen = {"deviceID": "f" * 40, "remoteName": "Kitchen"}
        self.assertEqual(self.deviceList(speaker, kitchen), [("Kitchen", "f" * 40), ("Living Room", DEVICE_ID)])

    def test_alias_device_is_not_listed_twice(self):
        # an Echo is found on the network with an alias, and in the Spotify Web API with a name and another id.
        network = {"remoteName": "", "aliases": [{"id": "1", "name": "Bath", "isGroup": "false"}]}
        webApi = {"deviceID": DEVICE_ID + "_amzn_1", "remoteName": "Bath"}
        self.assertEqual(self.deviceList(network, webApi), [("Bath", DEVICE_ID + "_amzn_1")])

    def test_remote_name_is_used_without_aliases(self):
        self.assertEqual(self.deviceList(remoteName="Kitchen"), [("Kitchen", DEVICE_ID)])

    def test_no_name_at_all_returns_empty_string(self):
        self.assertEqual(self.deviceList(remoteName=""), [("", DEVICE_ID)])


if __name__ == "__main__":
    unittest.main()
