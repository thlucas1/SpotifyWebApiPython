# external package imports.
import json
import random
import secrets
import threading
import time
#from urllib.parse import urlencode
from urllib3 import PoolManager, HTTPResponse

# our package imports.
from spotifywebapipython.oauthcli.authclient import AuthClient
from spotifywebapipython.saappmessages import SAAppMessages
from spotifywebapipython.spotifyapierror import SpotifyApiError
from spotifywebapipython.spotifyapimessage import SpotifyApiMessage
from spotifywebapipython.spotifyauthtoken import SpotifyAuthToken
from spotifywebapipython.spotifywebapierror import SpotifyWebApiError
from spotifywebapipython.sautils import (
    _PbBytes,
    _PbDecode,
    _PbString,
    _PbVarint,
    validateDelay
)
from spotifywebapipython.const import (
    #PACKAGENAME,
    SPOTIFY_API_AUTHORIZE_URL,
    SPOTIFY_API_TOKEN_URL,
    SPOTIFY_DESKTOP_APP_CLIENT_ID,
    TRACE_MSG_DELAY_DEVICE,
    #VERSION
)

# get smartinspect logger reference; create a new session for this module name.
from smartinspectpython.siauto import SIAuto, SILevel, SISession, SIMethodParmListContext 
import logging
_logsi:SISession = SIAuto.Si.GetSession(__name__)
if (_logsi == None):
    _logsi = SIAuto.Si.AddSession(__name__, True)
_logsi.SystemLogger = logging.getLogger(__name__)


SPOTIFY_CLIENTTOKEN_CLIENT_VERSION:str = "1.2.52.442"
""" 
Spotify Desktop Application client version reported when requesting a `client-token`. 
"""

SPOTIFY_CLIENTTOKEN_URL:str = "https://clienttoken.spotify.com/v1/clienttoken"
""" 
Url used to obtain a Spotify `client-token` value. 
https://clienttoken.spotify.com/v1/clienttoken
"""

SPOTIFY_APRESOLVE_SPCLIENT_URL:str = "https://apresolve.spotify.com/?type=spclient"
""" 
Url used to resolve a Spotify `spclient` access point host. 
https://apresolve.spotify.com/?type=spclient
"""

URL_PLAYER_COMMAND:str = "connect-state/v1/player/command/from/{fromDeviceId}/to/{toDeviceId}"
""" 
Url used to issue a Spotify Connect State API player command to a device:
"connect-state/v1/player/command/from/{fromDeviceId}/to/{toDeviceId}"
"""

URL_CONNECT_TRANSFER:str = "connect-state/v1/connect/transfer/from/{fromDeviceId}/to/{toDeviceId}"
""" 
Url used to issue a Spotify Connect State API transfer command to a device:
"connect-state/v1/connect/transfer/from/{fromDeviceId}/to/{toDeviceId}"
"""

MSG_PLAYER_CMD_RESPONSE:str = "Spotify Connect State API player command response: %s"
""" Spotify Connect State API player command response: %s """

MSG_PLAYER_CMD_REQUEST:str = "Spotify Connect State API player command: %s"
""" Spotify Connect State API player command: %s """


class SpotifyConnectStateAPI:
    """
    Support for the Spotify Connect State API, which is used to control Spotify Connect devices
    that are deemed "restricted" by Spotify.  This is the same API that the Spotify Desktop 
    Application uses to control restricted devices.
    
    It is used for devices that the public Spotify Web API marks as restricted (e.g. Sonos), so 
    that commands can be issued to control the Spotify Connect device (e.g. transfer playback,
    play tracks / context, set volume levels, etc).  Once the device is active, it can then be
    controlled via the standard Spotify Apps as well as via the Spotify Web API.
    
    Requires a Spotify Desktop Player authentication token (`streaming` scope) in the
    token cache file for the Spotify Connect login id; this is the same token that is used to
    activate certain devices (e.g. Sonos, Chromecast, Amazon, etc) via Spotify Connect Zeroconf.

    All methods that issue requests raise exceptions on failure; it is up to the caller to
    decide how to handle them (e.g. fall back to some other method of playback, etc).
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


    def _CheckResponseForErrors(
        self, 
        msg:SpotifyApiMessage, 
        response:HTTPResponse
        ) -> None:
        """
        Checks the Spotify Connect State API response for errors.  
        
        If no errors were found, then the request response data is converted to a JSON dictionary 
        and stored in the message request.
        
        If an error result is found, then a `SpotifyWebApiError` is raised to inform the user of the error.
        
        Args:
            msg (SpotifyApiMessage):
                The Api Message object that represents the request and the response.
            response (Response): 
                Spotify Web API http response object.
                
        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        responseData:dict = None
        responseUTF8:str = None
        contentType:str = None
        retryAfterSeconds:int|None = None
        
        try:

            # trace.
            if _logsi.IsOn(SILevel.Debug):
                _logsi.LogObject(SILevel.Debug, 'SpotifyConnectStateAPI http response object - type="%s", module="%s"' % (type(response).__name__, type(response).__module__), response)

            # safely get the response url value.
            # for some reason, the 'url' attribute is not present sometimes if a redirect occurs on the request.
            responseUrl:str = self._GetResponseURL(response)
            _logsi.LogDebug("SpotifyConnectStateAPI http response url: %s" % (responseUrl))
                
            # trace.
            if _logsi.IsOn(SILevel.Debug):
                _logsi.LogObject(SILevel.Debug, "SpotifyConnectStateAPI http response [%s-%s]: (response)" % (response.status, response.reason), response)
                if (response.headers):
                    _logsi.LogCollection(SILevel.Debug, "SpotifyConnectStateAPI http response [%s-%s]: (headers)" % (response.status, response.reason), response.headers.items())

            if response.data is not None:
                
                # do response headers contain a content-type value?
                # if so, we will use it to determine how to convert the response data.
                if response.headers:

                    if 'content-type' in response.headers:
                        contentType = response.headers['content-type']

                    # Spotify normally returns a seconds value for `retry-after`, but it could change to a date.
                    if 'retry-after' in response.headers:
                        try:
                            retryAfterSeconds = int(response.headers.get('retry-after', 0))
                        except Exception as ex:
                            retryAfterSeconds = None

                # do we have response data?
                if len(response.data) == 0:
                    
                    # some requests will not return a response, which is ok.
                    responseData = None
                    _logsi.LogVerbose("SpotifyConnectStateAPI http response [%s-%s]: (no data)" % (response.status, response.reason))

                else:

                    # response should be utf-8, whatever it is!
                    responseUTF8 = response.data.decode('utf-8')

                    try:

                        # try loading JSON; if it fails, then we will treat it as a utf-8 string.
                        # do not use the "response.json()" method to parse JSON responses, as it is unreliable!
                        responseData = json.loads(responseUTF8)

                    except Exception as ex:

                        # response is NOT json.
                        _logsi.LogText(SILevel.Error, "SpotifyConnectStateAPI http response [%s-%s]: (utf-8)" % (response.status, response.reason,), responseUTF8)
                        responseData = responseUTF8
                    
                    # trace.
                    if _logsi.IsOn(SILevel.Verbose):
                        if isinstance(responseData, dict):
                            _logsi.LogDictionary(SILevel.Verbose, "SpotifyConnectStateAPI http response [%s-%s]: (json dict)" % (response.status, response.reason), responseData, prettyPrint=True)
                        elif isinstance(responseData, list):
                            _logsi.LogArray(SILevel.Verbose, "SpotifyConnectStateAPI http response [%s-%s]: (json array)" % (response.status, response.reason), responseData)
                        else:
                            _logsi.LogObject(SILevel.Verbose, "SpotifyConnectStateAPI http response [%s-%s]: (json object)" % (response.status, response.reason), responseData)
                    
        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
            
            _logsi.LogException("SpotifyConnectStateAPI http response could not be converted to JSON and will be converted to utf-8.\nConversion exception returned was:\n{ex}".format(ex=str(ex)), ex, logToSystemLogger=False)

            # if json conversion failed, then convert to utf-8 response.
            if response.data is not None:
                responseUTF8 = response.data.decode('utf-8')
                _logsi.LogText(SILevel.Error, "SpotifyConnectStateAPI http response [%s-%s]: (utf-8)" % (response.status, response.reason), responseUTF8)
            
            # at this point we don't know what Spotify Connect State API returned, so let's 
            # just raise a new exception with the non-JSON response data.
            raise SpotifyWebApiError(response.status, responseUTF8, msg.MethodName, response.reason, _logsi)
            
        CONST_ERROR_TYPE:str = 'error_type'
        CONST_MESSAGE:str = 'message'
        CONST_REASON:str = 'reason'

        errCode:str = None
        errMessage:str = None
        
        if responseData is None:
            
            # if response is not in the 2xx range then it's an error, even
            # though no json 'error' response body may be returned!  this is
            # usually due to a '405 - method not allowed' or '403-Forbidden' response.
            if response.status > 299:
                
                errCode = response.status
                errMessage = response.reason
                
                if responseUTF8 is not None:
                    errMessage = responseUTF8

                raise SpotifyWebApiError(errCode, errMessage, msg.MethodName, response.reason, _logsi)
            
        else:
            
            # if response is a string (e.g. html response) and is not in the 2xx range then 
            # we will assume it's an error, even though no json 'error' response body was returned!  
            # this is usually due to a '503 Server Error' response.
            if (response.status > 299) and (isinstance(responseData, str)):

                errCode = response.status
                errMessage = response.reason
                
                if responseUTF8 is not None:
                    errMessage = responseUTF8

                raise SpotifyWebApiError(errCode, errMessage, msg.MethodName, response.reason, _logsi)
            
            # is response JSON?
            elif isinstance(responseData, dict):

                # example errors:
                # {'error_type': 'DEVICE_NOT_FOUND', 'message': 'Device not found, from edgeproxy'}
                # {'error_type': 'COMMAND_FAILED', 'message': 'Command failed'}

                # get error details.
                errCode = response.status
                errType = responseData.get(CONST_ERROR_TYPE, None)
                errMsg = responseData.get(CONST_MESSAGE, None)
                errReason = responseData.get(CONST_REASON, None)
                errMessage = "%s - %s" % (errType or "", errMsg or "")

                # does json response contain error details?
                if (errType is not None):

                    # if "retry-after" response header, then append the amount to the message.
                    if (retryAfterSeconds is not None):
                        errMessage += " (retry-after: %s seconds)" % retryAfterSeconds
                    if (errReason is not None):
                        errMessage += " (reason: %s)" % errReason
                        
                    if (not msg.IgnoreResponseErrors):
                        exObj = SpotifyWebApiError(errCode, errMessage, msg.MethodName, response.reason, _logsi)
                        if (retryAfterSeconds is not None):
                            exObj.RetryAfter = retryAfterSeconds
                        if (errReason is not None):
                            exObj.SpotifyReason = errReason
                        raise exObj

            else:

                # TODO format other error response types here
                pass 

        # no errors found - set message object response data.
        msg.ResponseData = responseData


    def _GetSpotifyDesktopPlayerAuthToken(self) -> str:
        """
        Returns the Spotify Desktop Player authentication token from the token cache file,
        refreshing it if it has expired.
        """
        apiMethodName:str = "_GetSpotifyDesktopPlayerAuthToken"

        # the access token is loaded from the token storage file (e.g. `spotifyplus_tokens.json`, etc).
        # if not found, then an exception will be raised to indicate there is no access token stored.
        # if found, the token is then checked to see if it has expired, and is automatically refreshed if so.
        # the "access_token" value is then returned, and passed on the Spotify Connect State API call
        # as the "Authorization" header.

        try:
            
            # trace.
            _logsi.EnterMethod(SILevel.Debug, apiMethodName)

            # Spotify Desktop App scopes requested for Spotify Connect (streaming only as of 2024/08/13)
            SPOTIFY_SCOPES:list = \
            [
                'streaming',
            ]

            # create oauth provider for spotify authentication code with pkce.
            _logsi.LogVerbose('creating OAuth2 provider for Spotify Authentication Code with PKCE')
            authClient:AuthClient = AuthClient(
                authorizationType='Authorization Code PKCE',
                authorizationUrl=SPOTIFY_API_AUTHORIZE_URL,
                tokenUrl=SPOTIFY_API_TOKEN_URL,
                scope=SPOTIFY_SCOPES,
                clientId=SPOTIFY_DESKTOP_APP_CLIENT_ID,
                tokenStorageDir=self._TokenStorageDir,
                tokenStorageFile=self._TokenStorageFile,
                tokenProviderId='SpotifyWebApiAuthCodePkce',
                tokenProfileId=self._LoginId,
            )

            # did we find the token? and is it authorized?
            if (not authClient.IsAuthorized):
                raise SpotifyApiError("Spotify Desktop Player authentication token was not found for loginId: \"%s\"" % (self._LoginId))

            # process results.
            oauth2token:dict = authClient.Session.token
            authToken:SpotifyAuthToken = SpotifyAuthToken(authClient.AuthorizationType, authClient.TokenProfileId, root=oauth2token)

            # does token need to be refreshed?
            if (authToken.IsExpired):

                # refresh the token.  
                # this will also store the refreshed token to disk to be used later if required.
                _logsi.LogVerbose("Spotify Desktop Player authentication token has expired, or is about to; token will be refreshed")
                oauth2token = authClient.RefreshToken()

            else:
                
                _logsi.LogVerbose("Spotify Desktop Player authentication token has not expired")

            # return access token value.
            return oauth2token.get("access_token", None)

        finally:
        
            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def GetClientToken(
        self,
        reqBody:bytes=None,
        ) -> str:
        """
        Returns a Spotify `client-token` value, requesting a new one if one has not been obtained
        yet or the cached one has expired.

        Args:
            reqBody (bytes):
                Protobuf request body to pass to the client token request;
                If null, a default request body will be built.

        Raises:
            SpotifyApiError:
                If the request fails for any reason.

        The request / response bodies are protobuf messages, which are hand-encoded / decoded
        here to avoid a dependency on a protobuf package.  If Spotify responds with a challenge
        instead of a granted token, an exception is raised.
        """
        apiMethodName:str = "GetClientToken"

        with self._RLock:

            try:
            
                # trace.
                _logsi.EnterMethod(SILevel.Debug, apiMethodName)

                # if token already retrieved and has not expired, then use it.
                if (self._ClientToken is not None) and (time.time() < self._ClientTokenExpiresAt):
                    _logsi.LogVerbose("Spotify Connect State API client-token is not expired; using existing token")
                    return self._ClientToken

                # trace.
                _logsi.LogVerbose("Requesting a new Spotify Connect State API client-token")

                # if request body not specified, then we will build a default one.
                if (reqBody is None):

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

                # add request headers.
                headers:dict = \
                {
                    "Content-Type": "application/x-protobuf",
                    "Accept": "application/x-protobuf",
                }

                # trace.
                if _logsi.IsOn(SILevel.Verbose):
                    _logsi.LogCollection(SILevel.Verbose, "Spotify client-token request: '%s' (headers)" % (SPOTIFY_CLIENTTOKEN_URL), headers.items())
                    _logsi.LogDictionary(SILevel.Verbose, "Spotify client-token request: '%s' (with body)" % (SPOTIFY_CLIENTTOKEN_URL), reqBody, prettyPrint=True)

                # execute request.
                response:HTTPResponse = self._Manager.request("POST", SPOTIFY_CLIENTTOKEN_URL, body=reqBody, headers=headers)

                # trace.
                _logsi.LogObject(SILevel.Verbose, 'Spotify client-token response object - type="%s", module="%s"' % (type(response).__name__, type(response).__module__), response)

                # safely get the response url value.
                # for some reason, the 'url' attribute is not present sometimes if a redirect occurs on the request.
                responseUrl:str = self._GetResponseURL(response)

                # did the request fail?
                if (response.status != 200):
                    raise SpotifyApiError("Spotify client-token request failed: HTTP %s %s" % (response.status, response.reason))

                # parse the protobuf response.
                # ClientTokenResponse
                #   1: response_type
                #   2: GrantedTokenResponse { 1: token, 2: expires_after_seconds, ... }
                #   3: ChallengesResponse (not supported)
                fields:dict = _PbDecode(response.data)
                _logsi.LogDictionary(SILevel.Verbose, "Spotify client-token response [%s-%s]: '%s' (protobuf fields)" % (response.status, response.reason, responseUrl), fields, prettyPrint=True)

                # we are expecting 2 fields; it's a problem if not!
                if (2 not in fields):
                    raise SpotifyApiError("Spotify client-token request was not granted (challenge or unknown response type)")

                # parse the granted details from the protobuf fields response.
                granted:dict = _PbDecode(fields[2])
                _logsi.LogDictionary(SILevel.Verbose, "Spotify client-token response [%s-%s]: '%s' (protobuf granted)" % (response.status, response.reason, responseUrl), granted, prettyPrint=True)

                # parse the token value from the protobuf granted response.
                token:str = granted.get(1, b'').decode('utf-8')
                _logsi.LogText(SILevel.Verbose, "Spotify client-token response [%s-%s]: '%s' (protobuf token)" % (response.status, response.reason, responseUrl), token)

                # get token expiration from protobuf granted field.
                expiresAfter:int = granted.get(2, 0)

                # if token was not returned then it's a problem!
                if (len(token) == 0):
                    raise SpotifyApiError("Spotify client-token response did not contain a token")

                # cache the token; refresh it a little before it expires.
                self._ClientToken = token
                self._ClientTokenExpiresAt = time.time() + max(expiresAfter - 300, 0)
                _logsi.LogText(SILevel.Verbose, "Spotify client-token was granted (expires in %s seconds)" % (expiresAfter), token)
                return self._ClientToken

            finally:
        
                # trace.
                _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def _GetSpClientHost(self) -> str:
        """
        Returns the Spotify `spclient` access point host name (without port).
        """
        apiMethodName:str = "_GetSpClientHost"

        with self._RLock:

            try:
            
                # trace.
                _logsi.EnterMethod(SILevel.Debug, apiMethodName)

                # use previously retrieved host if available; otherwise we will go get it.
                if (self._SpClientHost is not None):
                    _logsi.LogVerbose("Using previously resolved Spotify client access point: '%s'" % (self._SpClientHost))
                    return self._SpClientHost

                # trace.
                _logsi.LogVerbose("Retrieving available Spotify client access points (apresolve): '%s'" % (SPOTIFY_APRESOLVE_SPCLIENT_URL))

                # issue access point resolve request to get the list of available hosts.
                response:HTTPResponse = self._Manager.request("GET", SPOTIFY_APRESOLVE_SPCLIENT_URL)
                if (response.status != 200):
                    raise SpotifyApiError("Spotify client access point (apresolve) request failed: HTTP %s %s" % (response.status, response.reason))

                # load the results; if none found, then it's a problem!
                hosts:list = json.loads(response.data.decode('utf-8')).get("spclient", [])
                _logsi.LogCollection(SILevel.Verbose, "Available Spotify client access points (apresolve)", hosts)
                if (len(hosts) == 0):
                    raise SpotifyApiError("Spotify apresolve response did not contain any spclient hosts")

                # use the first host returned.
                self._SpClientHost = hosts[0].split(':')[0]
                _logsi.LogVerbose("Spotify spclient host resolved (apresolve): %s" % (self._SpClientHost))

                # return host to caller.
                return self._SpClientHost

            finally:
        
                # trace.
                _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def _GetResponseURL(
        self,
        response:HTTPResponse,
        ) -> str:
        """
        Returns the url supplied in an http response object.
        """
        # safely get the response url value.
        # for some reason, the 'url' attribute is not present sometimes if a redirect occurs on the request.
        responseUrl:str = None
        if hasattr(response, 'url'):
            responseUrl = response.url
        elif hasattr(response, '_request_url'):
            responseUrl = response._request_url
        else:
            try:
                responseUrl = response.geturl()
            except Exception:
                _logsi.LogWarning('HTTPResponse method "geturl()" could not be called - defaulting to "unknown response url"')
                responseUrl = 'Unknown response url'
        return responseUrl


    def MakeRequest(
        self, 
        method:str, 
        msg:SpotifyApiMessage
        ) -> int:
        """
        Performs a generic Spotify Connect State API request.
        
        Args:
            method (str): 
                The preferred HTTP method (e.g. "GET", "POST", etc).
            msg (SpotifyApiMessage): 
                The api message object that contains input parameters and the
                output response.
                
        Returns:
            The status code (integer) or allowed methods (list).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
                
        A 400 status code is immediately returned for the following scenarios:  
        - The method argument is not supplied.  
        - The msg argument is not supplied.  

        Per Spotify Developer Docs, here are the possible status codes:  
        - 200 OK - The request has succeeded. The client can read the result of the request in the body and the headers of the response.  
        - 400 Bad Request - The request could not be understood by the server due to malformed syntax. The message body will contain more information; see Response Schema.  
        - 401 Unauthorized - The request requires user authentication or, if the request included authorization credentials, authorization has been refused for those credentials.  
        - 403 Forbidden - The server understood the request, but is refusing to fulfill it.  
        - 404 Not Found - The requested resource could not be found. This error can be due to a temporary or permanent condition.  
        - 410 Gone - The requested resource existed but has been permanently removed.
        - 429 Too Many Requests - Rate limiting has been applied.  
        - 500 Internal Server Error. You should never receive this error because our clever coders catch them all ... but if you are unlucky enough to get one, please report it to us through a comment at the bottom of this page.  
        - 502 Bad Gateway - The server was acting as a gateway or proxy and received an invalid response from the upstream server.  
        - 503 Service Unavailable - The server is currently unable to handle the request due to a temporary condition which will be alleviated after some delay. You can choose to resend the request again.  
        - 504 Gateway Timeout - The server is currently unable to handle the request due to a temporary condition which will be alleviated after some delay. You can choose to resend the request again.  
        """
        apiMethodName:str = "MakeRequest"
        apiMethodParms:SIMethodParmListContext = None
        response:HTTPResponse = None
        
        try:
            
            # trace.
            _logsi.EnterMethod(SILevel.Debug, apiMethodName)
            
            # validation.
            if method is None or msg is None or (not isinstance(msg,SpotifyApiMessage)):
                _logsi.LogVerbose("msg argument was not a valid SpotifyApiMessage instance")
                return 400

            # trace.
            apiMethodParms = SIMethodParmListContext(apiMethodName)
            apiMethodParms.AppendKeyValue("method", method)
            apiMethodParms.AppendKeyValue("msg.Uri", msg.Uri)
            apiMethodParms.AppendKeyValue("msg.UrlParameters", msg.UrlParameters)
            apiMethodParms.AppendKeyValue("msg.RequestData", msg.RequestData)
            apiMethodParms.AppendKeyValue("msg.RequestJson", msg.RequestJson)
            _logsi.LogMethodParmList(SILevel.Verbose, "Making HTTPS request to the Spotify Connect State API", apiMethodParms)

            # gather the tokens / host required for the request.
            accessToken:str = self._GetSpotifyDesktopPlayerAuthToken()
            clientToken:str = self.GetClientToken()
            host:str = self._GetSpClientHost()
                            
            # formulate the request url.
            url:str = "https://{host}/{url}".format(host=host, url=msg.Uri)

            # add authorization headers.
            msg.RequestHeaders["Authorization"] = "Bearer %s" % accessToken
            msg.RequestHeaders["client-token"] = clientToken
                
            # trace.
            _logsi.LogVerbose("SpotifyConnectStateAPI http request url: %s" % (url))
            _logsi.LogCollection(SILevel.Verbose, "SpotifyConnectStateAPI http request: (headers)", msg.RequestHeaders.items())

            # *** IMPORTANT ***
            # for HA versions prior to 2025.03:
            # in the logic below, ensure that ALL urllib3.request method calls conform to version 1.26.18.
            # urllib3 version 2.0 is not supported!  see internal developer notes for more details.

            # request retry loop for failed requests that are temporary in nature (504 Gateway Timeout, etc).
            loopTotalDelay:float = 0
            LOOP_DELAY:float = 0.200
            LOOP_TIMEOUT:float = 1.000
            while True:

                # call the appropriate poolmanager request method.
                if msg.HasUrlParameters:
                
                    # TODO account for this request type if needed.
                    pass

                    # # add querystring parameters to url; if url already has a partial parm
                    # # string (e.g. has a '?xxx=...') then use the append separator (e.g. '...&xxx=...').
                    # urlQS:str = urlencode(msg.UrlParameters)
                    # urlParmSep:str = '?'
                    # if (url.find('?') > 0):
                    #     urlParmSep = '&'
                    # url = url + urlParmSep + urlQS
                
                    # _logsi.LogDictionary(SILevel.Verbose, "SpotifyConnectStateAPI http request: (with urlparms)", msg.UrlParameters, prettyPrint=True)
                    # response = self._Manager.request_encode_url(method, url, headers=msg.RequestHeaders)
                
                elif msg.HasRequestData:

                    # TODO account for this request type if needed.
                    pass

                    # if msg.IsRequestDataEncoded:

                    #     _logsi.LogText(SILevel.Verbose, "SpotifyConnectStateAPI http request: (with body encoded)", msg.RequestData)
                    #     response = self._Manager.request(method, url, body=msg.RequestData, headers=msg.RequestHeaders)
                   
                    # else:

                    #     _logsi.LogDictionary(SILevel.Verbose, "SpotifyConnectStateAPI http request: (with body)", msg.RequestData, prettyPrint=True)
                    #     response = self._Manager.request_encode_body(method, url, fields=msg.RequestData, headers=msg.RequestHeaders, encode_multipart=False)
                                    
                elif msg.HasRequestJson:

                    _logsi.LogDictionary(SILevel.Verbose, "SpotifyConnectStateAPI http request: (with json body)", msg.RequestJson, prettyPrint=True)

                    # add content-type=json header and convert the dictionary to json format.
                    if not ("content-type" in map(str.lower, msg.RequestHeaders.keys())):
                        msg.RequestHeaders["Content-Type"] = "application/json"
                    reqBody:str = json.dumps(msg.RequestJson, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
                    _logsi.LogBinary(SILevel.Debug, "SpotifyConnectStateAPI http request: (with json body utf8 encoded)", reqBody)
                    response = self._Manager.request(method, url, body=reqBody, headers=msg.RequestHeaders)
                
                else:

                    # TODO account for this request type if needed.
                    pass

                    # _logsi.LogDictionary(SILevel.Verbose, "SpotifyConnectStateAPI http request: (no body)", msg.RequestData, prettyPrint=True)
                    # response = self._Manager.request(method, url, headers=msg.RequestHeaders)

                # TEST TODO - simulate http response for testing purposes.
                # _logsi.LogWarning("*** TEST TODO - SpotifyClient MakeRequest forced HTTPResponse for testing!", colorValue=SIColors.Red)
                # response = HTTPResponse(
                #     status=429,
                #     reason="Too Many Requests (TEST)",
                #     body=b'{"error":{"status":429,"message":"API rate limit exceeded"}}',
                #     #body=b'{"error":{"status":429,"message":"API rate limit exceeded","reason":"QUOTA_EXCEEDED"}}',
                #     headers={
                #         "Content-Type": "application/json",
                #         "Retry-After": "41",
                #     },
                # )

                # TEST TODO - for testing retry logic.
                # if (response.status_code == 200) and (loopTotalDelay <= 0.200):
                #     _logsi.LogWarning("*** TEST TODO - Testing SpotifyConnectStateAPI 504 status (Gateway timeout) condition ...", colorValue=SIColors.Red)
                #     response.status_code = 404
                #     response.reason = "URL Not Found"
                # if (response.status_code == 200) and (loopTotalDelay <= 0.200):
                #     _logsi.LogWarning("*** TEST TODO - Testing SpotifyConnectStateAPI 504 status (Gateway timeout) condition ...", colorValue=SIColors.Red)
                #     response.status_code = 504
                #     response.reason = "Gateway Timeout"

                # check for errors that are temporary in nature; for these errors, we will retry the 
                # request for a specified number of tries with a small wait period in between.
                if (response.status in [503,504]):

                    # TODO add code to account for these status codes
                    pass

                    # # only retry so many times before we give up;
                    # if (loopTotalDelay >= LOOP_TIMEOUT):
                    #     raise SpotifyApiError(SAAppMessages.MSG_SPOTIFY_WEB_API_RETRY_TIMEOUT % (loopTotalDelay), None, logsi=_logsi)

                    # # trace.
                    # _logsi.LogVerbose(SAAppMessages.MSG_SPOTIFY_CONNECT_STATE_API_RETRY_RESPONSE_STATUS % (response.status, response.reason), colorValue=SIColors.Red)

                    # # wait just a bit between requests.
                    # _logsi.LogVerbose(SAAppMessages.MSG_SPOTIFY_WEB_API_RETRY_REQUEST_DELAY % (LOOP_DELAY))
                    # time.sleep(LOOP_DELAY)
                    # loopTotalDelay = loopTotalDelay + LOOP_DELAY

                # check for temporary server responses:
                # - 401: Access token missing
                # - 403: Player command failed: Premium required
                elif (response.status in [401,403]):

                    # TODO add code to account for these status codes
                    pass

                    # # Spotify made some sort of change in their API on 2026/07/20 that is not recognizing 
                    # # a valid access token that is passed!  The same request can be passed through after a 
                    # # slight delay successfully, which indicates it's a problem on the Spotify side.  
                    # # This logic will retry the request a few times in a row, before giving up.

                    # # is this a temporary response?
                    # if (response.data is not None) and (len(response.data) > 0):
                    #     data = "" + response.data.decode('utf-8').lower()
                    #     if (data.find("access token missing") > -1) \
                    #     or (data.find("premium required") > -1):
                    #         # only retry so many times before we give up;
                    #         if (loopTotalDelay >= LOOP_TIMEOUT):
                    #             raise SpotifyApiError(SAAppMessages.MSG_SPOTIFY_WEB_API_RETRY_TIMEOUT % (loopTotalDelay), None, logsi=_logsi)

                    #         # trace.
                    #         _logsi.LogString(SILevel.Verbose, "SpotifyConnectStateAPI http response [%s]: '%s' (string)" % (response.status, response.reason), data)
                    #         _logsi.LogVerbose(SAAppMessages.MSG_SPOTIFY_CONNECT_STATE_API_RETRY_RESPONSE_STATUS % (response.status, response.reason), colorValue=SIColors.Red)

                    #         # wait just a bit between requests.
                    #         _logsi.LogVerbose(SAAppMessages.MSG_SPOTIFY_WEB_API_RETRY_REQUEST_DELAY % (LOOP_DELAY))
                    #         time.sleep(LOOP_DELAY)
                    #         loopTotalDelay = loopTotalDelay + LOOP_DELAY
                    #     else:
                    #         break  # otherwise, break out of retry loop and process response.

                    # else:
                    #     break  # otherwise, break out of retry loop and process response.                  

                else:

                    # otherwise, break out of retry loop and process response.
                    break

            # process response (should be json format).
            msg.ResponseData = self._CheckResponseForErrors(msg, response)

            # if no exception was thrown by the response check, then return the status code.
            return response.status
        
        except Exception as ex:

            # discard cached values, in case they were the cause of the failure.
            with self._RLock:
                self._ClientToken = None
                self._SpClientHost = None

            # pass handled exceptions on thru.
            if (isinstance(ex, SpotifyWebApiError)): raise
            if (isinstance(ex, SpotifyApiError)): raise
            
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:
            
            # close the response (if needed).
            if response is not None:
                if response.closed == False:
                    response.close()

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    @property
    def HasSpotifyDesktopPlayerAuthToken(self) -> bool:
        """
        True if a Spotify Desktop Player authentication token exists in the token cache file
        for the login id; otherwise, False.
        """
        return AuthClient.HasTokenForKey(
            clientId=SPOTIFY_DESKTOP_APP_CLIENT_ID,
            tokenProviderId='SpotifyWebApiAuthCodePkce',
            tokenProfileId=self._LoginId,
            tokenStorageDir=self._TokenStorageDir,
            tokenStorageFile=self._TokenStorageFile,
        )


    def PlayerPlayContext(
        self,
        deviceId:str,
        contextUri:str,
        offsetUri:str=None,
        offsetPosition:int=None,
        positionMS:int=None,
        shuffle:bool=None,
        delay:float=0.00,
        ) -> dict:
        """
        Start playing a context (e.g. album, artist, audiobook, playlist, show) on a Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            contextUri (str):
                Spotify URI (or URL) of the context to play.  
                Valid contexts are: album, artist, audiobook, playlist, show.  
                Example: `spotify:album:6vc9OTcyd3hyzabCmsdnwE`.   
                Example: `https://open.spotify.com/playlist/4ufyQwaLq1MR49KvGRCNAo`.   
            offsetUri (str):
                Track / episode URI within the context to start playing at; takes precedence over
                the `offsetPosition` argument if specified.
            offsetPosition (int):
                Zero-based index within the context to start playing at.
            positionMS (int):
                Position (in milliseconds) to seek to in the first item played.
            shuffle (bool):
                True / False to override the device shuffle mode; None to leave as-is.
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerPlayContext"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            apiMethodParms.AppendKeyValue("contextUri", contextUri)
            apiMethodParms.AppendKeyValue("offsetUri", offsetUri)
            apiMethodParms.AppendKeyValue("offsetPosition", offsetPosition)
            apiMethodParms.AppendKeyValue("positionMS", positionMS)
            apiMethodParms.AppendKeyValue("shuffle", shuffle)
            apiMethodParms.AppendKeyValue("delay", delay)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)

            # build command context.
            cmdContext:dict = \
            {
                "uri": contextUri,
                "url": "context://" + contextUri,
                "metadata": {},
            }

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
                    "context": cmdContext,
                    #"play_origin": { "feature_identifier": PACKAGENAME, "feature_version": VERSION },
                    "play_origin": { "feature_identifier": "harmony", "feature_version": "4.43.0" },
                    "options": options,
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:

            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def PlayerPlayTracks(
        self,
        deviceId:str,
        uris:list[str],
        offsetPosition:int=None,
        positionMS:int=None,
        shuffle:bool=None,
        delay:float=0.00,
        ) -> dict:
        """
        Start playing a list of track / episode uris on a Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            uris (str|list[str]):
                A list of Spotify track URIs to play; can be track or episode URIs.  
                Example: [`spotify:track:6zd8T1PBe9JFHmuVnurdRp` ,`spotify:track:1kWUud3vY5ij5r62zxpTRy`].  
                It can also be specified as a comma-delimited string.  
                Example: `spotify:track:6zd8T1PBe9JFHmuVnurdRp,spotify:track:1kWUud3vY5ij5r62zxpTRy`.  
                A maximum of 50 items can be added in one request.
            offsetPosition (int):
                Zero-based index within the list to start playing at.
            positionMS (int):
                Position (in milliseconds) to seek to in the first item played.
            shuffle (bool):
                True / False to override the device shuffle mode; None to leave as-is.
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerPlayTracks"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            apiMethodParms.AppendKeyValue("uris", uris)
            apiMethodParms.AppendKeyValue("offsetPosition", offsetPosition)
            apiMethodParms.AppendKeyValue("positionMS", positionMS)
            apiMethodParms.AppendKeyValue("shuffle", shuffle)
            apiMethodParms.AppendKeyValue("delay", delay)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)

            # build a list of all item uri's.
            # remove any leading / trailing spaces in case user put a space between the items.
            arrUris:list[str] = []
            if isinstance(uris, list):
                arrUris = uris
            else:
                arrUris = uris.split(',')
                for idx in range(0, len(arrUris)):
                    arrUris[idx] = arrUris[idx].strip()

            # if shuffle enabled, then randomize the track uri's.
            if (shuffle):
                random.shuffle(arrUris)

                # for some reason, the Spotify API's always want to play the first 
                # track if shuffle is enabled and a track was playing that is contained
                # in the list of tracks to play!  try to defeat that, and skip the
                # first track in the shuffled list.
                if (offsetPosition is None) and len(arrUris) > 1:
                    offsetPosition = 1

            # build command context.
            cmdContext:dict = \
            {
                "uri": "",
                "url": "",
                "metadata": {},
                "pages": [ { "tracks": [ { "uri": uri } for uri in arrUris ] } ],
            }

            # build play options.
            skipTo:dict = {}
            if (offsetPosition is not None) and (offsetPosition > 0):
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
                    "context": cmdContext,
                    #"play_origin": { "feature_identifier": PACKAGENAME, "feature_version": VERSION },
                    "play_origin": { "feature_identifier": "harmony", "feature_version": "4.43.0" },
                    "options": options,
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:

            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def PlayerPause(
        self,
        deviceId:str,
        delay:float=0.00,
        ) -> dict:
        """
        Pause playback for a Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerPause"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)

            # build request body.
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "pause",
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
           
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def PlayerResume(
        self,
        deviceId:str,
        delay:float=0.00,
        ) -> dict:
        """
        Resume playback for a Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerResume"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)

            # build request body.
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "resume",
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
           
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def PlayerSeek(
        self,
        deviceId:str,
        positionMS:int=0,
        delay:float=0.00,
        ) -> dict:
        """
        Seeks to the given absolute or relative position in the user's currently playing track 
        for the specified Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            positionMS (int):
                The absolute position in milliseconds to seek to; must be a positive number or zero.
                A position value that is greater than the length of the track will cause the 
                player to start playing the next song in the queue.  
                Example = `25000` to start playing at the 25 second mark.  
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.  

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerSeek"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            apiMethodParms.AppendKeyValue("positionMS", positionMS)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)
            if (positionMS is None) or (not isinstance(positionMS, int)) or (positionMS < 0):
                positionMS = 0

            # build request body.
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "seek_to",
                    "value": positionMS,
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
           
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def PlayerSetRepeatMode(
        self,
        deviceId:str,
        mode:str="off",
        delay:float=0.00,
        ) -> dict:
        """
        Set repeat mode for the specified Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            mode (str):
                The repeat mode to set: 
                - `track`   - will repeat the current track.
                - `context` - will repeat the current context.
                - `off`     - will turn repeat off.
                Default: `off`  
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.  

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerSetRepeatMode"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            apiMethodParms.AppendKeyValue("mode", mode)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)
            if (mode is None) or (not isinstance(mode, str)):
                mode = "off"
            mode = mode.lower()
            if (mode not in {"off", "context", "track"}):
                _logsi.LogVerbose("Repeat mode \"%s\" not recognized; defaulting to \"off\"" % mode)
                mode = "off"

            # repeat value must be set based on the currently playing item (context, track), as
            # well as taking into account the current player restrictions (e.g. can repeat).
            
            # TODO - implement current state retrieval so we can test for active track restrictions.

            # one example of how to test for active track restrictions ...
            # if state is not None:
            #     changes = {
            #         "context": (state.repeat_context, mode == "context"),
            #         "track": (state.repeat_track, mode == "track"),
            #     }
            #     for option, (before, after) in changes.items():
            #         if before != after and state.restrictions.get(
            #             f"disallow_toggling_repeat_{option}_reasons"
            #         ):
            #             raise ValueError(
            #                 "Spotify does not allow changing repeat in this playback context"
            #             )

            # build request body for repeat CONTEXT setting.
            endpointName:str = "set_repeating_context"
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "set_repeating_context",
                    "value": (mode == "context"),
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % endpointName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # build request body for repeat TRACK setting.
            endpointName:str = "set_repeating_track"
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "set_repeating_track",
                    "value": (mode == "track"),
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % endpointName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # build request body for set options.
            endpointName:str = "set_options"
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "set_options",
                    "repeating_context": (mode == "context"),
                    "repeating_track": (mode == "track"),
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % endpointName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
           
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def PlayerSetShuffleMode(
        self,
        deviceId:str,
        state:bool=False,
        delay:float=0.00,
        ) -> dict:
        """
        Set shuffle mode for the specified Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            state (bool):
                The shuffle mode to set: 
                - `True`  = Shuffle user's playback.
                - `False` = Do not shuffle user's playback.
                Default is False
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.  

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerSetShuffleMode"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            apiMethodParms.AppendKeyValue("state", state)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)
            if (state is None) or (not isinstance(state, bool)):
                state = False

            # build request body.
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "set_shuffling_context",
                    "value": state,
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
           
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def PlayerSkipNext(
        self,
        deviceId:str,
        delay:float=0.00,
        ) -> dict:
        """
        Skips to next track in the user's queue for the specified Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerSkipNext"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)

            # build request body.
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "skip_next",
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
           
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def PlayerSkipPrevious(
        self,
        deviceId:str,
        delay:float=0.00,
        ) -> dict:
        """
        Skips to previous track in the user's queue for the specified Spotify Connect device.

        Args:
            deviceId (str):
                Spotify Connect device id of the target device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "PlayerSkipPrevious"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            _logsi.LogMethodParmList(SILevel.Verbose, MSG_PLAYER_CMD_REQUEST % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)

            # build request body.
            reqData:dict = \
            {
                "command":
                {
                    "endpoint": "skip_prev",
                    "logging_params": {
                        "page_instance_ids": [],
                        "interaction_ids": [],
                        "command_id": secrets.token_hex(16),
                    }
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_PLAYER_COMMAND.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, MSG_PLAYER_CMD_RESPONSE % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
           
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)


    def Transfer(
        self,
        deviceId:str,
        deviceIdFrom:str=None,
        play:bool|None=None,
        delay:float=0.00,
        ) -> dict:
        """
        Transfer playback to a Spotify Connect device and optionally begin playback.

        Args:
            deviceId (str):
                Spotify Connect device id of the target (transfer to) device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            deviceIdFrom (str | None):
                Spotify Connect device id of the source (transfer from) device.  
                Example: `0d1841b0976bae2a3a310dd74c0f3df354899bc8`.  
            play (bool):
                Determines if play will be resumed or paused:
                - None  - restore the current play state.  
                - True  - resume playback on the target device.  
                - False - pause playback on the target device.  
                Default: None 
            delay (float):
                Time delay (in seconds) to wait AFTER issuing the command to the player.

        Returns:
            The connect-state command response dictionary (e.g. `{"ack_id": "..."}`).

        Raises:
            SpotifyWebApiError: 
                If an error response is returned by Spotify Connect State API.
            SpotifyApiError:
                If request token processing fails (e.g. not found, unauthorized, etc).
                If an unhandled exception occurs.
        """
        apiMethodName:str = "Transfer"
        apiMethodParms:SIMethodParmListContext = None

        try:

            # trace.
            apiMethodParms = _logsi.EnterMethodParmList(SILevel.Debug, apiMethodName)
            apiMethodParms.AppendKeyValue("deviceId", deviceId)
            apiMethodParms.AppendKeyValue("deviceIdFrom", deviceIdFrom)
            apiMethodParms.AppendKeyValue("play", play)
            apiMethodParms.AppendKeyValue("delay", delay)
            _logsi.LogMethodParmList(SILevel.Verbose, "Spotify Connect State API transfer command: %s" % apiMethodName, apiMethodParms)

            # validations.
            delay = validateDelay(delay, 0.25, 10)
            if (deviceIdFrom is None):
                deviceIdFrom = deviceId 

            # determine play resoration value.
            resume:str = "restore"
            if (play == True): 
                resume = "resume"
            elif (play == False): 
                resume = "pause"

            # build request body.
            reqData:dict = \
            {
                "command_id": secrets.token_hex(16),
                "transfer_options": {
                    "restore_paused": resume
                }
            }

            # execute spotify connect state api request.
            msg:SpotifyApiMessage = SpotifyApiMessage(apiMethodName, URL_CONNECT_TRANSFER.format(fromDeviceId=deviceId, toDeviceId=deviceId))
            msg.RequestHeaders["Content-Type"] = "application/json"
            msg.RequestHeaders["Accept"] = "application/json"
            msg.RequestJson = reqData
            self.MakeRequest("POST", msg)

            # process results.
            _logsi.LogDictionary(SILevel.Verbose, "Spotify Connect State API transfer command response: %s" % apiMethodName, msg.ResponseData, prettyPrint=True)

            # give spotify time to process the change.
            if delay > 0:
                _logsi.LogVerbose(TRACE_MSG_DELAY_DEVICE % delay)
                time.sleep(delay)

            # return response to caller.
            return msg.ResponseData

        except SpotifyWebApiError: raise  # pass handled exceptions on thru
        except SpotifyApiError: raise  # pass handled exceptions on thru
        except Exception as ex:
           
            # format unhandled exception.
            raise SpotifyApiError(SAAppMessages.UNHANDLED_EXCEPTION.format(apiMethodName, str(ex)), ex, logsi=_logsi)

        finally:

            # trace.
            _logsi.LeaveMethod(SILevel.Debug, apiMethodName)
