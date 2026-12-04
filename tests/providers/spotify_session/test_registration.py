"""Tests for the Spotify session player against the real players controller."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

from music_assistant_models.enums import MediaType, PlaybackState, RepeatMode

from music_assistant.providers.spotify_session import setup
from music_assistant.providers.spotify_session.provider import SpotifySessionProvider
from music_assistant.providers.spotify_session.session import SpotifySession

if TYPE_CHECKING:
    from music_assistant.mass import MusicAssistant

INSTANCE = "spotify--test"
PLAYER_ID = f"spotify_session_{INSTANCE}"


def _session(playing: bool = True, title: str = "Shout") -> SpotifySession:
    """
    Build a session on a phone.

    :param playing: Whether the session is playing rather than paused.
    :param title: The title of the track it is on.
    """
    return SpotifySession(
        device_id="phone1",
        device_name="Will's iPhone",
        device_type="Smartphone",
        volume=60,
        playing=playing,
        position=61.0,
        shuffle=False,
        repeat=RepeatMode.OFF,
        uri="spotify:track:abc",
        media_type=MediaType.TRACK,
        title=title,
        artist="Tears for Fears",
        album="Songs from the Big Chair",
        duration=393,
    )


async def _load(mass: MusicAssistant) -> SpotifySessionProvider:
    """Load the provider the way the server does once its Spotify dependency is there."""
    manifest = mass.get_provider_manifest("spotify_session")
    config = await mass.config.get_provider_config("spotify_session")
    provider = await setup(mass, manifest, config)
    assert isinstance(provider, SpotifySessionProvider)
    await provider.handle_async_init()
    mass._providers[provider.instance_id] = provider
    return provider


async def test_the_server_starts_without_a_spotify_account(mass: MusicAssistant) -> None:
    """Test the provider is known but waits for the Spotify provider it depends on."""
    assert mass.get_provider_manifest("spotify_session").builtin is True
    assert mass.get_provider("spotify_session") is None
    assert mass.players.get_player(PLAYER_ID) is None


async def test_a_session_becomes_a_room_clients_can_show_and_control(
    mass: MusicAssistant,
) -> None:
    """Test the registered player publishes the session the way clients read it."""
    provider = await _load(mass)
    spotify = MagicMock()
    spotify.control_playback = AsyncMock()
    provider.spotify_provider = MagicMock(return_value=spotify)  # type: ignore[method-assign]

    await provider._show(INSTANCE, _session())

    player = mass.players.get_player(PLAYER_ID)
    assert player is not None
    state = player.state
    assert state.available is True
    assert state.name == "Spotify on Will's iPhone"
    assert state.playback_state is PlaybackState.PLAYING
    # a source outside the queue, listed so a client knows what it can be told
    assert state.active_source == "spotify"
    source = next(x for x in state.source_list if x.id == "spotify")
    assert (source.can_play_pause, source.can_seek, source.can_next_previous) == (True, True, True)
    media = state.current_media
    assert media is not None
    assert (media.uri, media.media_type, media.title, media.artist) == (
        "spotify:track:abc",
        MediaType.TRACK,
        "Shout",
        "Tears for Fears",
    )
    assert media.elapsed_time == 61
    # its own queue is not what is playing
    queue = mass.player_queues.get(PLAYER_ID)
    assert queue is None or queue.active is False

    # the next track on the same player object, not a second registration
    await provider._show(INSTANCE, _session(title="Head over Heels"))
    assert mass.players.get_player(PLAYER_ID) is player
    assert player.state.current_media is not None
    assert player.state.current_media.title == "Head over Heels"

    await mass.players.cmd_pause(PLAYER_ID)
    spotify.control_playback.assert_awaited_with("pause", "phone1")
    await mass.players.cmd_next_track(PLAYER_ID)
    spotify.control_playback.assert_awaited_with("next", "phone1")
    await mass.players.cmd_seek(PLAYER_ID, 30)
    spotify.control_playback.assert_awaited_with("seek", "phone1", position_ms=30000)

    provider._hide(INSTANCE)
    hidden = mass.players.get_player(PLAYER_ID)
    assert hidden is not None
    assert (hidden.state.available, hidden.state.current_media) == (False, None)

    await mass.unload_provider(provider.instance_id)
    assert mass.players.get_player(PLAYER_ID) is None
