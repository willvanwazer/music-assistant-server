"""Spotify Session player provider implementation."""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from typing import TYPE_CHECKING, cast

from aiohttp import ClientError
from music_assistant_models.auth import Scope
from music_assistant_models.enums import PlaybackState, ProviderType
from music_assistant_models.errors import MediaNotFoundError, MusicAssistantError
from music_assistant_models.player import PlayerMedia

from music_assistant.models.player_provider import PlayerProvider

from .constants import (
    COMMAND_SETTLE_TIME,
    INTERVAL_FAILED,
    INTERVAL_IDLE,
    INTERVAL_PAUSED,
    INTERVAL_PLAYING,
    INTERVAL_REFUSED,
    OWN_DEVICE_NAME_PREFIX,
    PAUSED_SESSION_LINGER,
    PERSONAL_DEVICE_TYPES,
    QUEUE_CACHE_TIME,
    QUEUE_COMMAND,
    SOURCE_SPOTIFY,
    STARTUP_DELAY,
)
from .player import SpotifySessionPlayer
from .session import SpotifySession, parse_item, parse_session

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Any

    from music_assistant.providers.spotify.provider import SpotifyProvider

SPOTIFY_DOMAIN = "spotify"


class SpotifySessionProvider(PlayerProvider):
    """
    Shows a Spotify account's session on a device outside Music Assistant as a player.

    One player per Spotify account, there while that account plays on a device that is
    not one of our own players, and out of sight otherwise.
    """

    async def handle_async_init(self) -> None:
        """Handle async initialization of the provider."""
        self._watch_task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        # the players made so far, by the Spotify instance whose account they show
        self._session_players: dict[str, SpotifySessionPlayer] = {}
        # accounts Spotify refused to report on, so that is logged once and not per look
        self._refused: set[str] = set()
        # devices seen to be one of our own players, which stays true while they are
        # paused and no longer say what they were playing
        self._own_device_ids: set[str] = set()
        # since when each account's session has been paused
        self._paused_since: dict[str, float] = {}
        # each account's queue as last read, with when that was
        self._queues: dict[str, tuple[float, dict[str, Any]]] = {}
        self._unregister_queue_command: Callable[[], None] | None = None

    async def loaded_in_mass(self) -> None:
        """Call after the provider has been loaded."""
        await super().loaded_in_mass()
        self._unregister_queue_command = self.mass.register_api_command(
            QUEUE_COMMAND, self.get_queue, required_scope=Scope.PLAYERS_READ
        )
        self._watch_task = self.mass.create_task(self._watch())

    async def unload(self, is_removed: bool = False) -> None:
        """
        Handle unload/close of the provider.

        :param is_removed: Whether the provider is removed from the configuration.
        """
        if self._unregister_queue_command:
            self._unregister_queue_command()
            self._unregister_queue_command = None
        if self._watch_task and not self._watch_task.done():
            self._watch_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._watch_task
        self._watch_task = None
        self._session_players.clear()

    def spotify_provider(self, instance_id: str) -> SpotifyProvider | None:
        """
        Return the Spotify provider instance of an account, if it is there to be asked.

        :param instance_id: The instance id of the Spotify provider.
        """
        provider = self.mass.get_provider(instance_id)
        if provider is None or provider.domain != SPOTIFY_DOMAIN:
            return None
        return cast("SpotifyProvider", provider)

    async def get_queue(self, player_id: str) -> list[PlayerMedia]:
        """
        Return what a player playing from Spotify will play next, in order.

        Works for any player a Spotify account's session is on: the player of a session
        elsewhere, and a speaker of ours with Spotify built in. Empty for a player that
        is not playing from Spotify, and for a session of an account that is not signed
        in here, whose queue cannot be read.

        :param player_id: The player to return the upcoming items of.
        """
        player = self.mass.players.get_player(player_id)
        if player is None or SOURCE_SPOTIFY not in (player.state.active_source or "").casefold():
            return []
        if isinstance(player, SpotifySessionPlayer):
            accounts = [player.spotify_instance_id]
        else:
            accounts = [x.instance_id for x in self._accounts()]
        media = player.state.current_media
        for instance_id in accounts:
            queue = await self._account_queue(instance_id)
            if queue is not None and not _is_playing(media, queue.get("currently_playing")):
                # read before the session moved on to the track the player is on now
                queue = await self._account_queue(instance_id, fresh=True)
            if queue is None:
                continue
            if not isinstance(player, SpotifySessionPlayer) and not _is_playing(
                media, queue.get("currently_playing")
            ):
                # the speaker plays something else: another account's session
                continue
            return [
                PlayerMedia(**parse_item(item))
                for item in queue.get("queue") or []
                if isinstance(item, dict) and item.get("uri")
            ]
        return []

    def refresh_soon(self) -> None:
        """Read the sessions again shortly, as after a command changed one."""
        # what was lined up before the command says nothing about what is now
        self._queues.clear()
        asyncio.get_running_loop().call_later(COMMAND_SETTLE_TIME, self._wake.set)

    async def _watch(self) -> None:
        """Keep the players in step with what the Spotify accounts are playing."""
        await asyncio.sleep(STARTUP_DELAY)
        while not self.unloading:
            interval: float = INTERVAL_FAILED
            try:
                interval = await self._refresh()
            except Exception:
                # one bad look must not end the watch: the next one starts afresh
                self.logger.exception("Could not read the Spotify sessions")
            self._wake.clear()
            with suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), interval)

    async def _refresh(self) -> float:
        """Read every account's session once; return the seconds until the next look."""
        accounts = self._accounts()
        # an account that went away takes its session along
        present = {account.instance_id for account in accounts}
        for instance_id, player in self._session_players.items():
            if instance_id not in present:
                player.hide()
        if not accounts:
            return INTERVAL_FAILED
        return min([await self._refresh_account(account) for account in accounts])

    def _accounts(self) -> list[SpotifyProvider]:
        """Return the Spotify provider instances that are there to be asked."""
        return [
            cast("SpotifyProvider", provider)
            for provider in self.mass.get_providers(ProviderType.MUSIC)
            if provider.domain == SPOTIFY_DOMAIN and provider.available
        ]

    async def _account_queue(self, instance_id: str, fresh: bool = False) -> dict[str, Any] | None:
        """
        Return an account's queue as Spotify reports it, None when it cannot be read.

        :param instance_id: The Spotify provider instance of the account.
        :param fresh: Whether to read it anew even if it was read a moment ago.
        """
        read_at, queue = self._queues.get(instance_id, (0.0, {}))
        if not fresh and time.time() - read_at < QUEUE_CACHE_TIME:
            return queue
        if (spotify := self.spotify_provider(instance_id)) is None:
            return None
        try:
            queue = await spotify.get_playback_queue()
        except (MusicAssistantError, ClientError, TimeoutError) as err:
            self.logger.debug("Could not read the queue of %s: %s", spotify.name, err)
            return None
        self._queues[instance_id] = (time.time(), queue)
        return queue

    async def _refresh_account(self, spotify: SpotifyProvider) -> float:
        """
        Bring one account's player in step with its session.

        :param spotify: The Spotify provider instance of the account.
        """
        instance_id = spotify.instance_id
        try:
            state = await spotify.get_playback_state()
        except MediaNotFoundError:
            # how the provider reports a request Spotify refused outright
            if instance_id not in self._refused:
                self._refused.add(instance_id)
                self.logger.warning(
                    "Spotify does not let %s read what it is playing. Signing in to "
                    "Spotify again grants the permission.",
                    spotify.name,
                )
            self._hide(instance_id)
            return INTERVAL_REFUSED
        except (MusicAssistantError, ClientError, TimeoutError) as err:
            # what is shown stays: a failed look says nothing about the session
            self.logger.debug("Could not read the session of %s: %s", spotify.name, err)
            return INTERVAL_FAILED
        self._refused.discard(instance_id)

        session = parse_session(state)
        if session is None or self._plays_on_our_player(session):
            self._hide(instance_id)
            return INTERVAL_IDLE
        if session.playing:
            self._paused_since.pop(instance_id, None)
        elif time.time() - self._paused_since.setdefault(instance_id, time.time()) > (
            PAUSED_SESSION_LINGER
        ):
            self._hide(instance_id, forget_pause=False)
            return INTERVAL_IDLE
        await self._show(instance_id, session)
        return INTERVAL_PLAYING if session.playing else INTERVAL_PAUSED

    async def _show(self, instance_id: str, session: SpotifySession) -> None:
        """
        Show a session on its account's player, making that player first if need be.

        :param instance_id: The Spotify provider instance of the account.
        :param session: The session to show.
        """
        player_id = f"{self.domain}_{instance_id}"
        player = self._session_players.get(instance_id)
        if player is None or self.mass.players.get_player(player_id) is not player:
            # not made yet, or unregistered since (disabled and enabled again)
            player = SpotifySessionPlayer(self, player_id, instance_id)
            player.apply(session)
            await self.mass.players.register(player)
            if self.mass.players.get_player(player_id) is not player:
                # disabled in the settings, which registering respects
                self._session_players.pop(instance_id, None)
                return
            self._session_players[instance_id] = player
        player.show(session)

    def _hide(self, instance_id: str, forget_pause: bool = True) -> None:
        """
        Take an account's player out of sight.

        :param instance_id: The Spotify provider instance of the account.
        :param forget_pause: Whether the session's pause is over with it, as opposed
            to being the reason it is hidden.
        """
        if forget_pause:
            self._paused_since.pop(instance_id, None)
        if player := self._session_players.get(instance_id):
            player.hide()

    def _plays_on_our_player(self, session: SpotifySession) -> bool:
        """
        Return whether a session is on a device Music Assistant already shows.

        That is our own Spotify sign-in playing a queue, and a speaker with Spotify
        built in: both are players of ours that show the session themselves.

        :param session: The session to place.
        """
        device_name = session.device_name.casefold()
        if device_name.startswith(OWN_DEVICE_NAME_PREFIX.casefold()):
            return True
        if session.device_id in self._own_device_ids:
            return True
        title = (session.title or "").casefold()
        # a phone or a computer may share its name with a player of ours (the app
        # running on it) and still be somewhere we show nothing of; a speaker by the
        # name of one of our players is that player, also once it is paused and no
        # longer says what it was playing
        by_name_alone = session.device_type.casefold() not in PERSONAL_DEVICE_TYPES
        for player in self.mass.players.all_players(return_unavailable=False):
            if player.provider.instance_id == self.instance_id:
                continue
            state = player.state
            if by_name_alone and state.name.casefold() == device_name:
                return True
            if state.playback_state not in (PlaybackState.PLAYING, PlaybackState.PAUSED):
                continue
            if SOURCE_SPOTIFY not in (state.active_source or "").casefold():
                continue
            # a speaker playing from Spotify: this session if it carries the device's
            # name, or (grouped speakers go by another name) plays the same title
            same_title = bool(title) and (
                (state.current_media.title or "").casefold() == title
                if state.current_media
                else False
            )
            if state.name.casefold() == device_name or same_title:
                if session.device_id:
                    self._own_device_ids.add(session.device_id)
                return True
        return False


def _is_playing(media: PlayerMedia | None, item: dict[str, Any] | None) -> bool:
    """
    Return whether a player's current media is the item a Spotify account is playing.

    :param media: What the player reports it is playing.
    :param item: The track or episode the account's queue names as playing now.
    """
    if media is None or not item:
        return False
    if media.uri and media.uri == item.get("uri"):
        return True
    # Spotify hands out the same recording under several ids, so the title decides
    title = (item.get("name") or "").casefold()
    return bool(title) and (media.title or "").casefold() == title
