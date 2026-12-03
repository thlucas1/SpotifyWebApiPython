# external package imports.
import json
import secrets
import threading
import time
from urllib3 import PoolManager, HTTPResponse

# our package imports.
from .oauthcli import AuthClient
from .spotifyapierror import SpotifyApiError
from .spotifyauthtoken import SpotifyAuthToken
from .const import (
    SPOTIFY_API_AUTHORIZE_URL,
    SPOTIFY_API_TOKEN_URL,
    SPOTIFY_DESKTOP_APP_CLIENT_ID,
)

# get smartinspect logger reference; create a new session for this module name.
from smartinspectpython.siauto import SIAuto, SILevel, SISession, SIMethodParmListContext, SIColors
import logging
_logsi:SISession = SIAuto.Si.GetSession(__name__)
if (_logsi == None):
    _logsi = SIAuto.Si.AddSession(__name__, True)
_logsi.SystemLogger = logging.getLogger(__name__)


SPOTIFY_CLIENTTOKEN_URL:str = "https://clienttoken.spotify.com/v1/clienttoken"
""" Url used to obtain a Spotify `client-token` value. """

SPOTIFY_APRESOLVE_SPCLIENT_URL:str = "https://apresolve.spotify.com/?type=spclient"
""" Url used to resolve a Spotify `spclient` access point host. """

SPOTIFY_CONNECT_STATE_COMMAND_URL:str = "https://{host}/connect-state/v1/player/command/from/{fromDeviceId}/to/{toDeviceId}"
""" Url used to issue a Spotify Connect state player command to a device. """

SPOTIFY_CLIENTTOKEN_CLIENT_VERSION:str = "1.2.52.442"
""" Spotify Desktop Application client version reported when requesting a `client-token`. """


class SpotifyConnectStatePlayer:
    """
    Starts playback on a Spotify Connect device via the Spotify internal "connect-state" API.

    This is the same API that the Spotify Desktop Application uses to start play on a
    remote device.  It is used for devices that the public Spotify Web API marks as
    restricted (e.g. Sonos), so that playback is started as a real Spotify Connect session
    (visible and controllable from the Spotify apps) instead of via the Sonos local queue.

    Requires a Spotify Desktop Application Client OAuth2 PKCE token (`streaming` scope) in the
    Token Cache File for the Spotify Connect login id; this is the same token that is used to
    activate Sonos devices via Spotify Connect Zeroconf.

    All methods that issue requests raise exceptions on failure; it is up to the caller to
    decide how to handle them (e.g. fall back to some other method of playback).
    """

    def __init__(
        self,
        manager:PoolManager=None,
        loginId:str=None,
        tokenStorageDir:str=None,
        tokenStorageFile:str=None,
        ) -> None:
        """
        Initializes a new instance of the class.

        Args:
            manager (urllib3.PoolManager):
                The urllib3 `PoolManager` object to use for http requests.
                A new instance is created if null.
            loginId (str):
                Spotify Connect login id (e.g. Spotify user id) that the Spotify Desktop
                Application Client OAuth2 token is stored under in the Token Cache File.
            tokenStorageDir (str):
                The directory path that contains the Token Cache file.
            tokenStorageFile (str):
                The filename and extension of the Token Cache file.
        """
        self._Manager:PoolManager = manager or PoolManager()
        self._LoginId:str = loginId
        self._TokenStorageDir:str = tokenStorageDir
        self._TokenStorageFile:str = tokenStorageFile

        # random device id reported when requesting a client-token (40 hex characters).
        self._ClientDeviceId:str = secrets.token_hex(20)

        # cached values.
        self._ClientToken:str = None
        self._ClientTokenExpiresAt:float = 0
        self._SpClientHost:str = None
        self._RLock:threading.RLock = threading.RLock()


    @property
    def HasDesktopAppToken(self) -> bool:
        """
        True if a Spotify Desktop Application Client OAuth2 token exists in the Token Cache File
        for the login id; otherwise, False.
        """
        return AuthClient.HasTokenForKey(
            clientId=SPOTIFY_DESKTOP_APP_CLIENT_ID,
            tokenProviderId='SpotifyWebApiAuthCodePkce',
            tokenProfileId=self._LoginId,
            tokenStorageDir=self._TokenStorageDir,
            tokenStorageFile=self._TokenStorageFile,
        )


    def PlayContext(
        self,
        deviceId:str,
        contextUri:str,
        offsetUri:str=None,
        offsetPosition:int=None,
        positionMS:int=None,
        shuffle:bool=None,
        ) -> dict:
        """
        Start playing a context (album, playlist, artist, show, etc) on a Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.
            contextUri (str):
                Spotify URI of the context to play (e.g. `spotify:album:6vc9OTcyd3hyzabCmsdnwE`).
            offsetUri (str):
                Track / episode URI within the context to start playing at; takes precedence over
                the `offsetPosition` argument if specified.
            offsetPosition (int):
                Zero-based index within the context to start playing at.
            positionMS (int):
                Position (in milliseconds) to seek to in the first item played.
            shuffle (bool):
                True / False to override the device shuffle mode; None to leave as-is.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).
        """
        context:dict = \
        {
            "uri": contextUri,
            "url": "context://" + contextUri,
            "metadata": {},
        }
        return self._PlayCommand(deviceId, context, offsetUri, offsetPosition, positionMS, shuffle)


    def PlayTracks(
        self,
        deviceId:str,
        uris:list[str],
        offsetPosition:int=None,
        positionMS:int=None,
        shuffle:bool=None,
        ) -> dict:
        """
        Start playing a list of track / episode uris on a Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.
            uris (list[str]):
                List of Spotify track / episode URIs to play.
            offsetPosition (int):
                Zero-based index within the list to start playing at.
            positionMS (int):
                Position (in milliseconds) to seek to in the first item played.
            shuffle (bool):
                True / False to override the device shuffle mode; None to leave as-is.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).
        """
        context:dict = \
        {
            "uri": "",
            "url": "",
            "metadata": {},
            "pages": [ { "tracks": [ { "uri": uri } for uri in uris ] } ],
        }
        return self._PlayCommand(deviceId, context, None, offsetPosition, positionMS, shuffle)


    def _PlayCommand(
        self,
        deviceId:str,
        context:dict,
        offsetUri:str=None,
        offsetPosition:int=None,
        positionMS:int=None,
        shuffle:bool=None,
        ) -> dict:
        """
        Builds and issues a connect-state `play` command to the specified device.
        """
        apiMethodName:str = '_PlayCommand'
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            apiMethodParms.AppendKeyValue("context.uri", context.get("uri"))
            apiMethodParms.AppendKeyValue("offsetUri", offsetUri)
            apiMethodParms.AppendKeyValue("offsetPosition", offsetPosition)
            apiMethodParms.AppendKeyValue("positionMS", positionMS)
            apiMethodParms.AppendKeyValue("shuffle", shuffle)
            _logsi.LogMethodParmList(SILevel.Verbose, "Spotify Connect state play command", apiMethodParms)

            # build play options.
            skipTo:dict = {}
            if (offsetUri is not None):
                skipTo["track_uri"] = offsetUri
            elif (offsetPosition is not None) and (offsetPosition > 0):
                skipTo["track_index"] = offsetPosition

            playerOptionsOverride:dict = {}
            if (shuffle is not None):
                playerOptionsOverride["shuffling_context"] = shuffle

            options:dict = \
            {
                "license": "on-demand",
                "skip_to": skipTo,
                "player_options_override": playerOptionsOverride,
            }
            if (positionMS is not None) and (positionMS > 0):
                options["seek_to"] = positionMS

            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "play",
                    "context": context,
                    "play_origin": { "feature_identifier": "harmony", "feature_version": "4.43.0" },
                    "options": options,
                }
            }

            # gather the tokens / host required for the request.
            accessToken:str = self._GetDesktopAppAccessToken()
            clientToken:str = self._GetClientToken()
            host:str = self._GetSpClientHost()

            # issue the command; the target device is both the "from" and "to" device.
            url:str = SPOTIFY_CONNECT_STATE_COMMAND_URL.format(host=host, fromDeviceId=deviceId, toDeviceId=deviceId)
            headers:dict = \
            {
                "Authorization": "Bearer %s" % accessToken,
                "client-token": clientToken,
                "Content-Type": "application/json",
                "Accept": "application/json",
            }
            _logsi.LogDictionary(SILevel.Verbose, "Spotify Connect state play command request body", reqData, prettyPrint=True)
            response:HTTPResponse = self._Manager.request("POST", url, body=json.dumps(reqData).encode('utf-8'), headers=headers)

            if (response.status != 200):

                # discard cached values, in case they were the cause of the failure.
                with self._RLock:
                    self._ClientToken = None
                    self._SpClientHost = None
                raise SpotifyApiError("Spotify Connect state play command failed: HTTP %s %s - %s" % (response.status, response.reason, (response.data or b'')[:500].decode('utf-8', 'replace')))

            # process results.
            result:dict = {}
            if (response.data):
                result = json.loads(response.data.decode('utf-8'))
            _logsi.LogDictionary(SILevel.Verbose, "Spotify Connect state play command response", result, prettyPrint=True, colorValue=SIColors.Gold)
            return result

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def _GetDesktopAppAccessToken(self) -> str:
        """
        Returns the Spotify Desktop Application Client OAuth2 access token from the Token Cache
        File, refreshing it if it has expired.
        """
        authClient:AuthClient = AuthClient(
            authorizationType='Authorization Code PKCE',
            authorizationUrl=SPOTIFY_API_AUTHORIZE_URL,
            tokenUrl=SPOTIFY_API_TOKEN_URL,
            scope=['streaming'],
            clientId=SPOTIFY_DESKTOP_APP_CLIENT_ID,
            tokenStorageDir=self._TokenStorageDir,
            tokenStorageFile=self._TokenStorageFile,
            tokenProviderId='SpotifyWebApiAuthCodePkce',
            tokenProfileId=self._LoginId,
        )
        if (not authClient.IsAuthorized):
            raise SpotifyApiError("Spotify Desktop Application Client access token was not found for loginId '%s'" % (self._LoginId))

        oauth2token:dict = authClient.Session.token
        authToken:SpotifyAuthToken = SpotifyAuthToken(authClient.AuthorizationType, authClient.TokenProfileId, root=oauth2token)
        if (authToken.IsExpired):
            _logsi.LogVerbose("Spotify Desktop Application Client access token has expired, or is about to; token will be refreshed")
            oauth2token = authClient.RefreshToken()

        return oauth2token.get("access_token", None)


    def _GetClientToken(self) -> str:
        """
        Returns a Spotify `client-token` value, requesting a new one if one has not been obtained
        yet or the cached one has expired.

        The request / response bodies are protobuf messages, which are hand-encoded / decoded
        here to avoid a dependency on a protobuf package.  If Spotify responds with a challenge
        instead of a granted token, an exception is raised.
        """
        with self._RLock:

            # if token already retrieved and has not expired, then use it.
            if (self._ClientToken is not None) and (time.time() < self._ClientTokenExpiresAt):
                return self._ClientToken

            # ClientTokenRequest
            #   1: request_type = 1 (REQUEST_CLIENT_DATA_REQUEST)
            #   2: ClientDataRequest
            #        1: client_version
            #        2: client_id
            #        3: ConnectivitySdkData
            #             1: PlatformSpecificData
            #                  3: NativeDesktopMacOSData { 1: system_version, 2: hw_model, 3: compiled_cpu_type }
            #             2: device_id
            macosData:bytes = _PbString(1, '24.1.0') + _PbString(2, 'MacBookPro18,3') + _PbString(3, 'arm64')
            platformData:bytes = _PbBytes(3, macosData)
            sdkData:bytes = _PbBytes(1, platformData) + _PbString(2, self._ClientDeviceId)
            clientData:bytes = _PbString(1, SPOTIFY_CLIENTTOKEN_CLIENT_VERSION) + _PbString(2, SPOTIFY_DESKTOP_APP_CLIENT_ID) + _PbBytes(3, sdkData)
            reqBody:bytes = _PbVarint(1, 1) + _PbBytes(2, clientData)

            headers:dict = \
            {
                "Content-Type": "application/x-protobuf",
                "Accept": "application/x-protobuf",
            }
            response:HTTPResponse = self._Manager.request("POST", SPOTIFY_CLIENTTOKEN_URL, body=reqBody, headers=headers)
            if (response.status != 200):
                raise SpotifyApiError("Spotify client-token request failed: HTTP %s %s" % (response.status, response.reason))

            # ClientTokenResponse
            #   1: response_type
            #   2: GrantedTokenResponse { 1: token, 2: expires_after_seconds, ... }
            #   3: ChallengesResponse (not supported)
            fields:dict = _PbDecode(response.data)
            if (2 not in fields):
                raise SpotifyApiError("Spotify client-token request was not granted (challenge or unknown response type)")
            granted:dict = _PbDecode(fields[2])
            token:str = granted.get(1, b'').decode('utf-8')
            expiresAfter:int = granted.get(2, 0)
            if (len(token) == 0):
                raise SpotifyApiError("Spotify client-token response did not contain a token")

            # cache the token; refresh it a little before it expires.
            self._ClientToken = token
            self._ClientTokenExpiresAt = time.time() + max(expiresAfter - 300, 0)
            _logsi.LogVerbose("Spotify client-token was granted (expires in %s seconds)" % (expiresAfter), colorValue=SIColors.Gold)
            return self._ClientToken


    def _GetSpClientHost(self) -> str:
        """
        Returns the Spotify `spclient` access point host name (without port).
        """
        with self._RLock:

            if (self._SpClientHost is not None):
                return self._SpClientHost

            response:HTTPResponse = self._Manager.request("GET", SPOTIFY_APRESOLVE_SPCLIENT_URL)
            if (response.status != 200):
                raise SpotifyApiError("Spotify apresolve request failed: HTTP %s %s" % (response.status, response.reason))
            hosts:list = json.loads(response.data.decode('utf-8')).get("spclient", [])
            if (len(hosts) == 0):
                raise SpotifyApiError("Spotify apresolve response did not contain any spclient hosts")

            self._SpClientHost = hosts[0].split(':')[0]
            _logsi.LogVerbose("Spotify spclient host resolved to: %s" % (self._SpClientHost))
            return self._SpClientHost


# minimal protobuf wire-format helpers (only what is needed for the client-token request / response).

def _PbEncodeVarint(value:int) -> bytes:
    result:bytearray = bytearray()
    while True:
        b:int = value & 0x7F
        value >>= 7
        if value:
            result.append(b | 0x80)
        else:
            result.append(b)
            return bytes(result)


def _PbVarint(fieldNumber:int, value:int) -> bytes:
    return _PbEncodeVarint(fieldNumber << 3 | 0) + _PbEncodeVarint(value)


def _PbBytes(fieldNumber:int, value:bytes) -> bytes:
    return _PbEncodeVarint(fieldNumber << 3 | 2) + _PbEncodeVarint(len(value)) + value


def _PbString(fieldNumber:int, value:str) -> bytes:
    return _PbBytes(fieldNumber, value.encode('utf-8'))


def _PbDecode(data:bytes) -> dict:
    """
    Decodes a protobuf message into a dictionary of field number to value (first occurrence of
    each field wins).  Varints are returned as int, length-delimited fields as bytes.
    """
    result:dict = {}
    pos:int = 0

    def readVarint() -> int:
        nonlocal pos
        shift:int = 0
        value:int = 0
        while True:
            b:int = data[pos]
            pos += 1
            value |= (b & 0x7F) << shift
            if not (b & 0x80):
                return value
            shift += 7

    while pos < len(data):
        key:int = readVarint()
        fieldNumber:int = key >> 3
        wireType:int = key & 0x07
        if wireType == 0:
            value = readVarint()
        elif wireType == 1:
            value = data[pos:pos + 8]
            pos += 8
        elif wireType == 2:
            length:int = readVarint()
            value = data[pos:pos + length]
            pos += length
        elif wireType == 5:
            value = data[pos:pos + 4]
            pos += 4
        else:
            raise ValueError("Unsupported protobuf wire type %s" % wireType)
        result.setdefault(fieldNumber, value)

    return result
