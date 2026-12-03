"""SpotifyConnectStatePlayer tests; no Spotify credentials or network required."""

import json
import tempfile
import unittest
from unittest.mock import MagicMock, PropertyMock, patch

from spotifywebapipython.spotifyapierror import SpotifyApiError
from spotifywebapipython.spotifyconnectstateplayer import (
    SpotifyConnectStatePlayer,
    _PbBytes,
    _PbDecode,
    _PbString,
    _PbVarint,
)


def _response(status, data):
    response = MagicMock()
    response.status = status
    response.reason = "OK" if status == 200 else "Error"
    response.data = data
    return response


class SpotifyConnectStatePlayerTest(unittest.TestCase):

    def setUp(self):
        self.manager = MagicMock()
        self.player = SpotifyConnectStatePlayer(manager=self.manager, loginId="user")
        token = patch.object(SpotifyConnectStatePlayer, "_GetDesktopAppAccessToken", return_value="access")
        token.start()
        self.addCleanup(token.stop)

    def _granted(self, token="client-token", expires=1209600):
        return _PbVarint(1, 1) + _PbBytes(2, _PbString(1, token) + _PbVarint(2, expires))

    def test_protobuf_roundtrip(self):
        fields = _PbDecode(_PbVarint(1, 300) + _PbString(2, "abc"))
        self.assertEqual(fields, {1: 300, 2: b"abc"})

    def test_play_context(self):
        self.manager.request.side_effect = [
            _response(200, self._granted()),
            _response(200, json.dumps({"spclient": ["gew4-spclient.spotify.com:443"]}).encode()),
            _response(200, b'{"ack_id":"x"}'),
        ]
        result = self.player.PlayContext("dev", "spotify:album:1", offsetPosition=3, positionMS=1000, shuffle=False)
        self.assertEqual(result, {"ack_id": "x"})

        # client-token request body.
        clientTokenCall = self.manager.request.call_args_list[0]
        request = _PbDecode(clientTokenCall.kwargs["body"])
        self.assertEqual(request[1], 1)
        clientData = _PbDecode(request[2])
        self.assertEqual(clientData[2], b"65b708073fc0480ea92a077233ca87bd")
        self.assertEqual(len(_PbDecode(clientData[3])[2]), 40)

        # play command request.
        method, url = self.manager.request.call_args_list[2].args
        kwargs = self.manager.request.call_args_list[2].kwargs
        self.assertEqual(url, "https://gew4-spclient.spotify.com/connect-state/v1/player/command/from/dev/to/dev")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer access")
        self.assertEqual(kwargs["headers"]["client-token"], "client-token")
        command = json.loads(kwargs["body"])["command"]
        self.assertEqual(command["endpoint"], "play")
        self.assertEqual(command["context"]["url"], "context://spotify:album:1")
        self.assertEqual(command["options"]["skip_to"], {"track_index": 3})
        self.assertEqual(command["options"]["seek_to"], 1000)
        self.assertEqual(command["options"]["player_options_override"], {"shuffling_context": False})

    def test_play_tracks_reuses_cached_client_token_and_host(self):
        self.manager.request.side_effect = [
            _response(200, self._granted()),
            _response(200, json.dumps({"spclient": ["host:443"]}).encode()),
            _response(200, b"{}"),
            _response(200, b"{}"),
        ]
        self.player.PlayTracks("dev", ["spotify:track:1"])
        self.player.PlayTracks("dev", ["spotify:track:1", "spotify:track:2"])
        self.assertEqual(self.manager.request.call_count, 4)
        context = json.loads(self.manager.request.call_args.kwargs["body"])["command"]["context"]
        self.assertEqual(context["uri"], "")
        self.assertEqual(context["pages"], [{"tracks": [{"uri": "spotify:track:1"}, {"uri": "spotify:track:2"}]}])

    def test_client_token_challenge_raises(self):
        self.manager.request.side_effect = [_response(200, _PbVarint(1, 2) + _PbBytes(3, b"challenge"))]
        with self.assertRaises(SpotifyApiError):
            self.player.PlayContext("dev", "spotify:album:1")

    def test_play_command_error_raises_and_clears_cache(self):
        self.manager.request.side_effect = [
            _response(200, self._granted()),
            _response(200, json.dumps({"spclient": ["host:443"]}).encode()),
            _response(403, b"forbidden"),
        ]
        with self.assertRaises(SpotifyApiError):
            self.player.PlayContext("dev", "spotify:album:1")
        self.assertIsNone(self.player._ClientToken)
        self.assertIsNone(self.player._SpClientHost)


class SpotifyClientSonosConnectStateTest(unittest.TestCase):

    def setUp(self):
        from spotifywebapipython.spotifyclient import SpotifyClient
        storage = tempfile.TemporaryDirectory()
        self.addCleanup(storage.cleanup)
        self.client = SpotifyClient(tokenStorageDir=storage.name, spotifyConnectDirectoryEnabled=False)
        self.device = MagicMock()
        self.device.Id = "dev"
        self.device.Title = "Sonos"
        hasToken = patch.object(SpotifyConnectStatePlayer, "HasDesktopAppToken", new_callable=PropertyMock, return_value=True)
        self.hasToken = hasToken.start()
        self.addCleanup(hasToken.stop)

    def test_success_returns_true(self):
        with patch.object(SpotifyConnectStatePlayer, "PlayContext", return_value={}) as play:
            self.assertTrue(self.client._PlayerMediaPlaySonosConnectState(self.device, contextUri="spotify:album:1", delay=0))
        play.assert_called_once_with("dev", "spotify:album:1", None, None, None, None)

    def test_failure_returns_false_for_fallback(self):
        with patch.object(SpotifyConnectStatePlayer, "PlayTracks", side_effect=SpotifyApiError("boom")):
            self.assertFalse(self.client._PlayerMediaPlaySonosConnectState(self.device, uris=["spotify:track:1"], delay=0))

    def test_no_token_returns_false(self):
        self.hasToken.return_value = False
        with patch.object(SpotifyConnectStatePlayer, "PlayContext") as play:
            self.assertFalse(self.client._PlayerMediaPlaySonosConnectState(self.device, contextUri="spotify:album:1", delay=0))
        play.assert_not_called()

    def test_multiple_contexts_not_supported(self):
        with patch.object(SpotifyConnectStatePlayer, "PlayContext") as play:
            self.assertFalse(self.client._PlayerMediaPlaySonosConnectState(self.device, contextUri="spotify:album:1,spotify:album:2", delay=0))
        play.assert_not_called()


if __name__ == "__main__":
    unittest.main()
