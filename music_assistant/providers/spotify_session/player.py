"""The player a Spotify session on a device outside Music Assistant is shown as."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from aiohttp import ClientError
from music_assistant_models.enums import PlaybackState, PlayerFeature, PlayerType, RepeatMode
from music_assistant_models.errors import (
    MusicAssistantError,
    PlayerCommandFailed,
    UnsupportedFeaturedException,
)
from music_assistant_models.player import DeviceInfo, PlayerMedia, PlayerSource

from music_assistant.models.player import Player

from .constants import SOURCE_SPOTIFY

if TYPE_CHECKING:
    from .provider import SpotifySessionProvider
    from .session import SpotifySession

# what the device can always be told; setting its volume depends on the device
_FEATURES = {PlayerFeature.PAUSE, PlayerFeature.SEEK, PlayerFeature.NEXT_PREVIOUS}

# how Spotify names the repeat states it can be set to
_REPEAT_STATES = {RepeatMode.OFF: "off", RepeatMode.ONE: "track", RepeatMode.ALL: "context"}


class SpotifySessionPlayer(Player):
    """
    A Spotify account's session on a device that is not a Music Assistant player.

    It mirrors what that device plays and passes transport commands on to it through
    Spotify. It cannot be played to: the audio is Spotify's own, on the device.
    """

    _attr_type = PlayerType.PLAYER
    # a room that comes and goes with the phone it lives on is no use as an entity
    _attr_expose_to_ha_by_default = False

    def __init__(
        self, provider: SpotifySessionProvider, player_id: str, spotify_instance_id: str
    ) -> None:
        """
        Initialize the player.

        :param provider: The provider this player belongs to.
        :param player_id: The id of the player.
        :param spotify_instance_id: The Spotify provider instance whose account this shows.
        """
        super().__init__(provider, player_id)
        self.spotify_instance_id = spotify_instance_id
        self._device_id: str | None = None
        self._attr_name = "Spotify"
        self._attr_available = False
        self._attr_supported_features = set(_FEATURES)
        self._attr_device_info = DeviceInfo(model="Spotify session", manufacturer="Spotify")

    def show(self, session: SpotifySession) -> None:
        """
        Show what the session plays, and on which device.

        :param session: The session as Spotify reports it right now.
        """
        self.apply(session)
        self.update_state()

    def apply(self, session: SpotifySession) -> None:
        """
        Take a session's values over without announcing them, as before registering.

        :param session: The session as Spotify reports it right now.
        """
        self._device_id = session.device_id
        self._attr_available = True
        self._attr_name = f"Spotify on {session.device_name}"
        self._attr_device_info = DeviceInfo(model=session.device_type, manufacturer="Spotify")
        self._attr_playback_state = (
            PlaybackState.PLAYING if session.playing else PlaybackState.PAUSED
        )
        self._attr_active_source = SOURCE_SPOTIFY
        self._attr_source_list = [
            PlayerSource(
                id=SOURCE_SPOTIFY,
                name="Spotify",
                passive=True,
                can_play_pause=True,
                can_seek=True,
                can_next_previous=True,
                can_shuffle=True,
                can_repeat=True,
                shuffle_enabled=session.shuffle,
                repeat_mode=session.repeat,
            )
        ]
        self._attr_supported_features = set(_FEATURES)
        if session.volume is not None:
            self._attr_supported_features.add(PlayerFeature.VOLUME_SET)
        self._attr_volume_level = session.volume
        now = time.time()
        self._attr_elapsed_time = session.position
        self._attr_elapsed_time_last_updated = now
        self._attr_current_media = (
            PlayerMedia(
                uri=session.uri,
                media_type=session.media_type,
                title=session.title,
                artist=session.artist,
                album=session.album,
                image_url=session.image_url,
                duration=session.duration,
                elapsed_time=int(session.position),
                elapsed_time_last_updated=now,
            )
            if session.uri
            else None
        )

    def hide(self) -> None:
        """Take the player out of sight: there is no session to show for it."""
        if not self._attr_available:
            return
        self._attr_available = False
        self._attr_playback_state = PlaybackState.IDLE
        self._attr_active_source = None
        self._attr_current_media = None
        self._attr_elapsed_time = None
        self._attr_elapsed_time_last_updated = None
        self.update_state()

    async def play(self) -> None:
        """Handle PLAY command on the player."""
        await self._send("play")

    async def pause(self) -> None:
        """Handle PAUSE command on the player."""
        await self._send("pause")

    async def stop(self) -> None:
        """Handle STOP command on the player, which a Spotify device only knows as pause."""
        await self._send("pause")

    async def next_track(self) -> None:
        """Handle NEXT_TRACK command on the player."""
        await self._send("next")

    async def previous_track(self) -> None:
        """Handle PREVIOUS_TRACK command on the player."""
        await self._send("previous")

    async def seek(self, position: int) -> None:
        """
        Handle SEEK command on the player.

        :param position: The position to seek to, in seconds.
        """
        await self._send("seek", position_ms=position * 1000)

    async def volume_set(self, volume_level: int) -> None:
        """
        Handle VOLUME_SET command on the player.

        :param volume_level: The volume to set, from 0 to 100.
        """
        await self._send("volume", volume_percent=volume_level)

    async def set_shuffle(self, shuffle_enabled: bool) -> None:
        """
        Handle SET SHUFFLE command on the player.

        :param shuffle_enabled: Whether the session should play its content shuffled.
        """
        await self._send("shuffle", state="true" if shuffle_enabled else "false")

    async def set_repeat(self, repeat_mode: RepeatMode) -> None:
        """
        Handle SET REPEAT command on the player.

        :param repeat_mode: The repeat mode the session should apply.
        """
        await self._send("repeat", state=_REPEAT_STATES[repeat_mode])

    async def play_media(self, media: PlayerMedia) -> None:
        """
        Refuse PLAY MEDIA: this player shows a session, it does not take a stream.

        :param media: Details of the item that was asked to be played.
        """
        raise UnsupportedFeaturedException(
            f"{self.display_name} is a Spotify session on another device: it can be "
            "controlled from here, but music can not be sent to it."
        )

    async def _send(self, command: str, **params: str | int) -> None:
        """
        Pass a transport command on to the device through Spotify.

        :param command: The command, as the Spotify provider names it.
        :param params: The command's own parameters.
        """
        provider: SpotifySessionProvider = self.provider  # type: ignore[assignment]
        spotify = provider.spotify_provider(self.spotify_instance_id)
        if spotify is None:
            raise PlayerCommandFailed("The Spotify account of this session is not available.")
        try:
            await spotify.control_playback(command, self._device_id, **params)
        except (MusicAssistantError, ClientError, TimeoutError) as err:
            # Spotify refuses these for an account without Premium, and for a device
            # that does not take commands from outside (some cars and consoles)
            raise PlayerCommandFailed(
                f"Spotify did not accept the command for {self.display_name}: {err}"
            ) from err
        provider.refresh_soon()
