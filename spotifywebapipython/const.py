# our package imports.
# none.

# constants are placed in this file if they are used across multiple files.
# the only exception to this is for the VERSION constant, which is placed here for convenience.

VERSION:str = "1.0.313"
""" 
Current version of the Spotify Client Python3 Library. 
"""

PACKAGENAME:str = "spotifywebapipython"
"""
Name of our package (used by PDoc Documentation build).
"""

# properties used in PDOC documentation build.

PDOC_BRAND_ICON_URL:str = "https://developer.spotify.com/documentation/web-api"
"""
PDoc Documentation brand icon link url that is displayed in the help document TOC.  
"""

PDOC_BRAND_ICON_URL_SRC:str = "spotifywebapipython.ico"
"""
PDoc Documentation brand icon link url that is displayed in the help document TOC.  
"""

PDOC_BRAND_ICON_URL_TITLE:str = "A Spotify Web Api Client"
"""
PDoc Documentation brand icon link title that is displayed in the help document TOC.  
"""

# miscellaneous constants.
SPOTIFY_API_AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
""" Url used to request user authorization permission for an authorization token. """
    
SPOTIFY_API_TOKEN_URL = "https://accounts.spotify.com/api/token"
""" Url used to request or renew a Spotify authorization token. """
    
SPOTIFY_WEBAPI_URL_BASE = "https://api.spotify.com/v1"
""" Url base name used to access tthe Spotify Web API. """

SPOTIFY_WEBUI_URL_BASE = "https://open.spotify.com"
""" Url base name used to access the Spotify Web UI. """

SPOTIFY_CONNECT_CLIENT_VERSION_DEFAULT:str = '2.12.0'
""" Spotify Connect default version string ('2.12.0'). """

SPOTIFY_DEFAULT_MARKET:str = "US"
""" 
Default country code to use if a country code was not supplied on a request and the 
UserProfile.Country value is not set (e.g. public access token in effect. 

Default value is "US".
"""

SPOTIFY_DESKTOP_APP_CLIENT_DISPLAY_NAME:str = 'Spotify Desktop App Client (%s)'
"""
Spotify Desktop Application client display name (e.g. `Spotify Desktop App Client (%s)`).
"""

SPOTIFY_DESKTOP_APP_CLIENT_ID:str = '65b708073fc0480ea92a077233ca87bd'
"""
Spotify Desktop Application client id (e.g. `65b708073fc0480ea92a077233ca87bd`).
"""

SPOTIFY_SOLOIST_APP_CLIENT_ID:str = '334d00fed24f4e7b9abbe02ee28e0b5f'
"""
Spotify Soloist Application client id (e.g. `334d00fed24f4e7b9abbe02ee28e0b5f`).
"""

SPOTIFYWEBAPIPYTHON_TOKEN_CACHE_FILE:str = 'SpotifyWebApiPython_tokens.json'
"""
Filename and extension of the authorization Token Cache file (`SpotifyWebApiPython_tokens.json`).
"""

SPOTIFYWEBAPIPYTHON_CONFIG_FILE:str = 'SpotifyWebApiPython_config.json'
"""
Filename and extension of the configuration data file (`SpotifyWebApiPython_config.json`).
"""

SONOS_MUSIC_SOURCE_SPOTIFY_LOCAL_QUEUE:str = "SPOTIFY_LOCAL_QUEUE"
"""
Sonos Music Source identifier: SPOTIFY_LOCAL_QUEUE
"""

SONOS_MUSIC_SOURCE_SPOTIFY_CONNECT:str = "SPOTIFY_CONNECT"
"""
Sonos Music Source identifier: SPOTIFY_CONNECT
"""

ZEROCONF_SERVICETYPE_SPOTIFYCONNECT:str = "_spotify-connect._tcp.local."
"""
Spotify Connect Zeroconf service type identifier.
"""


TRACE_METHOD_RESULT = "%s result"
""" 
%s result
"""

TRACE_METHOD_RESULT_TYPE = "%s result - %s object "
""" 
%s result - %s object
"""

TRACE_METHOD_RESULT_TYPE_CACHED = "%s result - %s object (%s)"
""" 
%s result - %s object (%s)
"""

TRACE_METHOD_RESULT_TYPE_PAGE = "%s page result - %s object "
""" 
%s page result - %s object
"""

TRACE_MSG_AUTHTOKEN_CREATE = "Creating a \"%s\" authorization access token"
""" 
Creating a \"%s\" authorization access token
"""

TRACE_MSG_DELAY_DEVICE:str = "Delaying for %s seconds to allow Spotify API to process the change"
"""
Delaying for %s seconds to allow Spotify API to process the change
"""

TRACE_MSG_DELAY_DEVICE_SONOS:str = "Delaying for %s seconds to allow Sonos Soco API to process the change"
"""
Delaying for %s seconds to allow Sonos Soco API to process the change
"""

TRACE_MSG_USERPROFILE = 'User Profile Object: DisplayName="%s", EMail="%s"'
""" 
User Profile Object: DisplayName="%s", EMail="%s"
"""

TRACE_MSG_AUTOPAGING_NEXT = "Requesting next page of items %s"
""" 
Requesting next page of items %s
"""

TRACE_WARN_SPOTIFY_SEARCH_NO_MARKET:str = "Warning - Market value (aka country code) was not specified for '%s' search request, and user profile did not have a country code set.  This may cause Spotify Web API to return some weird results, or even cause an exception!"
"""
Warning - Market value (aka country code) was not specified for '%s' search request, and user profile did not have a country code set.  This may cause Spotify Web API to return some weird results, or even cause an exception!
"""
    