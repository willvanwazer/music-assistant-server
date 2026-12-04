"""Constants for the Spotify Session player provider."""

from __future__ import annotations

from typing import Final

# The id of the one source these players ever play from. The same id a speaker with
# Spotify built in reports, which clients already know as a source outside the queue.
SOURCE_SPOTIFY: Final[str] = "spotify"

# Seconds between two looks at what the account is playing. Spotify offers no push for
# this, so it is asked - often enough while a session is live for the position and a
# track change to follow, and rarely otherwise, as every look is a call to their API.
INTERVAL_PLAYING: Final[int] = 5
INTERVAL_PAUSED: Final[int] = 10
INTERVAL_IDLE: Final[int] = 15
# after a failed look, and after one Spotify refused outright (a token without the
# permission to read the playback state does not get it by asking again soon)
INTERVAL_FAILED: Final[int] = 60
INTERVAL_REFUSED: Final[int] = 900

# How soon after a command the state is read back, in seconds: Spotify takes a moment
# to report what the device did with it.
COMMAND_SETTLE_TIME: Final[float] = 0.7

# Devices our own Spotify provider signs in as. A session on one of those is Music
# Assistant playing, on a player that already shows it.
OWN_DEVICE_NAME_PREFIX: Final[str] = "Music Assistant"

# How long a paused session keeps its player, in seconds. Spotify goes on reporting a
# paused session for as long as the app behind it lives, which would leave a silent
# room in the list for hours; it comes back the moment the session plays again.
PAUSED_SESSION_LINGER: Final[int] = 600
