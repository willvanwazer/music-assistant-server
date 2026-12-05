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

# How long after loading the first look waits, in seconds. Our own speakers need a
# moment to come up and say what they play; looked at before that, a session on one
# of them reads as one on a device we do not know.
STARTUP_DELAY: Final[int] = 20

# How long an account's queue is kept before it is asked for again, in seconds. Every
# client showing the session asks on every track change, and all get the same answer.
QUEUE_CACHE_TIME: Final[int] = 5

# The command clients read the upcoming items of a Spotify session with.
QUEUE_COMMAND: Final[str] = "spotify_session/queue"

# The kinds of device, as Spotify types them, that people carry or sit at. One of these
# sharing its name with a player of ours is not thereby that player.
PERSONAL_DEVICE_TYPES: Final[frozenset[str]] = frozenset({"computer", "smartphone", "tablet"})
