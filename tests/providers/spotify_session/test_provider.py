"""Tests for the Spotify Session player provider."""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from music_assistant_models.enums import PlaybackState, PlayerFeature, RepeatMode
from music_assistant_models.errors import (
    MediaNotFoundError,
    PlayerCommandFailed,
    ResourceTemporarilyUnavailable,
)

from music_assistant.providers.spotify_session import constants
from music_assistant.providers.spotify_session.player import SpotifySessionPlayer
from music_assistant.providers.spotify_session.provider import SpotifySessionProvider
from tests.common import create_mock_config

INSTANCE = "spotify--test"
PLAYER_ID = f"spotify_session_{INSTANCE}"


def _state(**overrides: Any) -> dict[str, Any]:
    """Build Spotify's player object for a track playing on a phone."""
    state: dict[str, Any] = {
        "device": {
            "id": "phone1",
            "name": "Will's iPhone",
            "type": "Smartphone",
            "supports_volume": True,
            "volume_percent": 60,
        },
        "is_playing": True,
        "progress_ms": 61000,
        "shuffle_state": False,
        "repeat_state": "off",
        "item": {
            "type": "track",
            "uri": "spotify:track:abc",
            "name": "Shout",
            "duration_ms": 393000,
            "artists": [{"name": "Tears for Fears"}],
            "album": {"name": "Songs from the Big Chair", "images": []},
        },
    }
    state.update(overrides)
    return state


def _speaker(
    name: str,
    playback_state: PlaybackState = PlaybackState.IDLE,
    active_source: str | None = None,
    title: str | None = None,
) -> MagicMock:
    """
    Build one of our own players, as the players controller lists it.

    :param name: The name the speaker goes by.
    :param playback_state: What it is doing.
    :param active_source: The source it plays from.
    :param title: The title of what it plays.
    """
    speaker = MagicMock()
    speaker.provider.instance_id = "sonos"
    speaker.state.name = name
    speaker.state.playback_state = playback_state
    speaker.state.active_source = active_source
    speaker.state.current_media.title = title
    return speaker


class _Harness:
    """A provider wired to a fake Spotify account and a fake players controller."""

    def __init__(self) -> None:
        """Build the provider with nothing playing and no speakers."""
        self.mass = MagicMock()
        self.mass.closing = False
        self.mass.config.get_raw_player_config_value = MagicMock(
            side_effect=lambda _player_id, _key, default=None: default
        )
        self.mass.config.get_base_player_config.return_value = create_mock_config("Spotify")
        self.mass.player_queues.get = MagicMock(return_value=None)
        self.mass.players.get_audio_source_session = MagicMock(return_value=None)
        self.mass.players.scale_volume_from_device = MagicMock(
            side_effect=lambda _player_id, volume: volume
        )
        self.registered: dict[str, SpotifySessionPlayer] = {}
        self.speakers: list[MagicMock] = []
        self.enabled = True

        async def _register(player: SpotifySessionPlayer) -> None:
            # a disabled player is ignored, as the real controller does
            if self.enabled:
                self.registered[player.player_id] = player

        self.mass.players.register = AsyncMock(side_effect=_register)
        self.mass.players.get_player = MagicMock(side_effect=self.registered.get)
        self.mass.players.all_players = MagicMock(side_effect=lambda **_kwargs: self.speakers)

        self.spotify = MagicMock()
        self.spotify.domain = "spotify"
        self.spotify.instance_id = INSTANCE
        self.spotify.name = "Spotify"
        self.spotify.available = True
        self.spotify.get_playback_state = AsyncMock(return_value=None)
        self.spotify.control_playback = AsyncMock()
        self.mass.get_providers = MagicMock(return_value=[self.spotify])
        self.mass.get_provider = MagicMock(return_value=self.spotify)

        provider = SpotifySessionProvider.__new__(SpotifySessionProvider)
        provider.mass = self.mass
        provider.logger = logging.getLogger("test.spotify_session")
        provider.manifest = MagicMock()
        provider.manifest.domain = "spotify_session"
        provider.manifest.name = "Spotify Session"
        provider.config = MagicMock()
        provider.config.instance_id = "spotify_session"
        provider.unloading = False
        self.provider = provider

    async def start(self) -> None:
        """Run the provider's own initialization."""
        await self.provider.handle_async_init()

    @property
    def player(self) -> SpotifySessionPlayer | None:
        """Return the account's player, once it was made."""
        return self.registered.get(PLAYER_ID)

    @property
    def shown(self) -> bool:
        """Return whether the account's player is there to be seen."""
        return self.player is not None and self.player.available


@pytest.fixture
async def harness() -> _Harness:
    """Return an initialized provider harness."""
    result = _Harness()
    await result.start()
    return result


async def test_a_session_elsewhere_gets_a_player(harness: _Harness) -> None:
    """Test an account playing on a phone shows as a playing room named after it."""
    harness.spotify.get_playback_state.return_value = _state()

    interval = await harness.provider._refresh()

    player = harness.player
    assert player is not None
    assert player.available is True
    assert player.name == "Spotify on Will's iPhone"
    assert player.playback_state is PlaybackState.PLAYING
    assert player.active_source == constants.SOURCE_SPOTIFY
    media = player.current_media
    assert media is not None
    assert (media.uri, media.title, media.artist) == (
        "spotify:track:abc",
        "Shout",
        "Tears for Fears",
    )
    assert player.elapsed_time == 61
    assert player.volume_level == 60
    assert PlayerFeature.VOLUME_SET in player.supported_features
    # followed closely while it plays
    assert interval == constants.INTERVAL_PLAYING


async def test_the_player_goes_when_the_session_ends(harness: _Harness) -> None:
    """Test the room is out of sight again once the account plays nowhere."""
    harness.spotify.get_playback_state.return_value = _state()
    await harness.provider._refresh()
    harness.spotify.get_playback_state.return_value = None

    interval = await harness.provider._refresh()

    assert harness.player is not None
    assert harness.player.available is False
    assert harness.player.current_media is None
    assert interval == constants.INTERVAL_IDLE


async def test_nothing_playing_makes_no_player(harness: _Harness) -> None:
    """Test an account that never played elsewhere has no room made for it."""
    await harness.provider._refresh()

    assert harness.player is None
    harness.mass.players.register.assert_not_awaited()


async def test_our_own_spotify_playback_is_not_a_session_elsewhere(harness: _Harness) -> None:
    """Test a queue played through our own Spotify sign-in does not get a second room."""
    state = _state()
    state["device"]["name"] = "Music Assistant Playback"
    harness.spotify.get_playback_state.return_value = state

    await harness.provider._refresh()

    assert harness.player is None


async def test_a_speaker_with_spotify_built_in_is_not_shown_twice(harness: _Harness) -> None:
    """Test a session on one of our speakers stays with that speaker."""
    state = _state()
    state["device"].update(id="sonos1", name="Living Room")
    harness.spotify.get_playback_state.return_value = state
    harness.speakers = [_speaker("Living Room", PlaybackState.PLAYING, "spotify", "Shout")]

    await harness.provider._refresh()
    assert harness.player is None

    # paused long enough for the speaker to stop naming its source: still the speaker
    harness.speakers = [_speaker("Living Room")]
    await harness.provider._refresh()
    assert harness.player is None


async def test_a_paused_speaker_is_known_by_its_name_after_a_restart(harness: _Harness) -> None:
    """Test a speaker Spotify still lists as paused is not shown as a session elsewhere."""
    state = _state(is_playing=False)
    state["device"].update(id="sonos1", name="Bathroom", type="Speaker")
    harness.spotify.get_playback_state.return_value = state
    # freshly started: the speaker is idle and names no source, nothing was seen before
    harness.speakers = [_speaker("Bathroom")]

    await harness.provider._refresh()

    assert harness.player is None


async def test_grouped_speakers_are_recognised_by_what_they_play(harness: _Harness) -> None:
    """Test a group, which Spotify lists under another name, is matched on the title."""
    state = _state()
    state["device"].update(id="group1", name="Living Room + 2")
    harness.spotify.get_playback_state.return_value = state
    harness.speakers = [_speaker("Living Room", PlaybackState.PLAYING, "spotify", "shout")]

    await harness.provider._refresh()

    assert harness.player is None


async def test_a_namesake_that_is_not_playing_spotify_does_not_hide_the_session(
    harness: _Harness,
) -> None:
    """Test a computer that is also a player of ours still gets its Spotify session shown."""
    state = _state()
    state["device"].update(id="mac1", name="Will's MacBook Air")
    harness.spotify.get_playback_state.return_value = state
    harness.speakers = [
        _speaker("Will's MacBook Air"),
        # another room playing its own queue of the very same song
        _speaker("Kitchen", PlaybackState.PLAYING, "kitchen_queue", "Shout"),
    ]

    await harness.provider._refresh()

    assert harness.player is not None
    assert harness.player.name == "Spotify on Will's MacBook Air"


async def test_a_long_paused_session_leaves_the_list(
    harness: _Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test a session left paused does not stay around as a silent room, and returns."""
    harness.spotify.get_playback_state.return_value = _state(is_playing=False)

    assert await harness.provider._refresh() == constants.INTERVAL_PAUSED
    assert harness.player is not None
    assert harness.player.playback_state is PlaybackState.PAUSED

    paused_at = harness.provider._paused_since[INSTANCE]
    monkeypatch.setattr(
        "music_assistant.providers.spotify_session.provider.time.time",
        lambda: paused_at + constants.PAUSED_SESSION_LINGER + 1,
    )
    assert await harness.provider._refresh() == constants.INTERVAL_IDLE
    assert not harness.shown

    harness.spotify.get_playback_state.return_value = _state()
    await harness.provider._refresh()
    assert harness.shown


async def test_a_refused_account_is_left_alone_for_a_while(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Test a token without the permission is not asked again every few seconds."""
    harness.spotify.get_playback_state.side_effect = MediaNotFoundError("me/player not found")

    with caplog.at_level(logging.WARNING, logger="test.spotify_session"):
        assert await harness.provider._refresh() == constants.INTERVAL_REFUSED
        assert await harness.provider._refresh() == constants.INTERVAL_REFUSED

    # said once, not on every look
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


async def test_a_failed_look_keeps_what_is_shown(harness: _Harness) -> None:
    """Test a hiccup talking to Spotify does not make a playing room vanish."""
    harness.spotify.get_playback_state.return_value = _state()
    await harness.provider._refresh()
    harness.spotify.get_playback_state.side_effect = ResourceTemporarilyUnavailable("busy")

    interval = await harness.provider._refresh()

    assert harness.player is not None
    assert harness.player.available is True
    assert interval == constants.INTERVAL_FAILED


async def test_a_disabled_player_is_not_shown(harness: _Harness) -> None:
    """Test a room switched off in the settings stays off, however often it is seen."""
    harness.enabled = False
    harness.spotify.get_playback_state.return_value = _state()

    await harness.provider._refresh()
    await harness.provider._refresh()

    assert harness.player is None


async def test_no_spotify_account_means_nothing_to_watch(harness: _Harness) -> None:
    """Test the provider idles without a Spotify provider to ask."""
    harness.mass.get_providers.return_value = []

    assert await harness.provider._refresh() == constants.INTERVAL_FAILED
    harness.spotify.get_playback_state.assert_not_awaited()


async def test_transport_commands_reach_the_device_through_spotify(harness: _Harness) -> None:
    """Test the room's controls are passed on to the device the session is on."""
    harness.spotify.get_playback_state.return_value = _state()
    await harness.provider._refresh()
    player = harness.player
    assert player is not None
    control = harness.spotify.control_playback

    await player.pause()
    control.assert_awaited_with("pause", "phone1")
    await player.play()
    control.assert_awaited_with("play", "phone1")
    await player.next_track()
    control.assert_awaited_with("next", "phone1")
    await player.previous_track()
    control.assert_awaited_with("previous", "phone1")
    await player.seek(90)
    control.assert_awaited_with("seek", "phone1", position_ms=90000)
    await player.volume_set(35)
    control.assert_awaited_with("volume", "phone1", volume_percent=35)
    await player.set_shuffle(True)
    control.assert_awaited_with("shuffle", "phone1", state="true")
    await player.set_repeat(RepeatMode.ONE)
    control.assert_awaited_with("repeat", "phone1", state="track")
    # the state is read back shortly after, rather than at the next regular look
    assert harness.provider._wake.is_set() is False


async def test_a_command_spotify_refuses_fails_the_command(harness: _Harness) -> None:
    """Test a device that takes no commands answers the person, not just the log."""
    harness.spotify.get_playback_state.return_value = _state()
    await harness.provider._refresh()
    player = harness.player
    assert player is not None
    harness.spotify.control_playback.side_effect = ResourceTemporarilyUnavailable("no")

    with pytest.raises(PlayerCommandFailed):
        await player.pause()


def _queue(playing: str = "Shout") -> dict[str, Any]:
    """
    Build Spotify's queue object: one track playing and two lined up.

    :param playing: The title of the track playing now.
    """

    def _track(track_id: str, name: str) -> dict[str, Any]:
        return {
            "type": "track",
            "uri": f"spotify:track:{track_id}",
            "name": name,
            "duration_ms": 200000,
            "artists": [{"name": "Tears for Fears"}],
            "album": {"name": "Songs from the Big Chair", "images": []},
        }

    return {
        "currently_playing": _track("abc", playing),
        "queue": [_track("def", "Head over Heels"), _track("ghi", "Broken")],
    }


async def test_the_queue_of_a_session_elsewhere_is_what_spotify_lines_up(
    harness: _Harness,
) -> None:
    """Test the room of a session elsewhere lists the account's upcoming tracks, in order."""
    harness.spotify.get_playback_state.return_value = _state()
    harness.spotify.get_playback_queue = AsyncMock(return_value=_queue())
    await harness.provider._refresh()

    items = await harness.provider.get_queue(PLAYER_ID)

    assert [(x.uri, x.title, x.artist) for x in items] == [
        ("spotify:track:def", "Head over Heels", "Tears for Fears"),
        ("spotify:track:ghi", "Broken", "Tears for Fears"),
    ]
    assert items[0].duration == 200

    # asked again right away, as every client showing the session does: read once
    await harness.provider.get_queue(PLAYER_ID)
    harness.spotify.get_playback_queue.assert_awaited_once()


async def test_a_speaker_with_spotify_built_in_gets_its_accounts_queue(harness: _Harness) -> None:
    """Test a speaker of ours playing the account's session lists that account's queue."""
    speaker = _speaker("Bathroom", PlaybackState.PLAYING, "spotify", "Shout")
    speaker.state.current_media.uri = "spotify:track:other-id-of-the-same-recording"
    harness.registered["bathroom"] = speaker
    harness.spotify.get_playback_queue = AsyncMock(return_value=_queue())

    items = await harness.provider.get_queue("bathroom")

    assert [x.title for x in items] == ["Head over Heels", "Broken"]


async def test_a_queue_read_before_a_skip_is_read_again(harness: _Harness) -> None:
    """Test the list follows a skip at once, rather than a moment later."""
    speaker = _speaker("Bathroom", PlaybackState.PLAYING, "spotify", "Shout")
    harness.registered["bathroom"] = speaker
    harness.spotify.get_playback_queue = AsyncMock(return_value=_queue())
    await harness.provider.get_queue("bathroom")

    # skipped: the speaker is on the next track while the read from before is still kept
    speaker.state.current_media.title = "Head over Heels"
    harness.spotify.get_playback_queue.return_value = {
        "currently_playing": _queue()["queue"][0],
        "queue": [_queue()["queue"][1]],
    }

    items = await harness.provider.get_queue("bathroom")

    assert [x.title for x in items] == ["Broken"]


async def test_a_speaker_playing_someone_elses_spotify_has_no_queue_here(
    harness: _Harness,
) -> None:
    """Test the queue of an account signed in here is not shown for another's session."""
    harness.registered["bathroom"] = _speaker(
        "Bathroom", PlaybackState.PLAYING, "spotify", "A Different Song"
    )
    harness.spotify.get_playback_queue = AsyncMock(return_value=_queue())

    assert await harness.provider.get_queue("bathroom") == []


async def test_a_player_not_playing_from_spotify_has_no_spotify_queue(harness: _Harness) -> None:
    """Test a player on its own queue, or none at all, is not asked of Spotify."""
    harness.registered["kitchen"] = _speaker("Kitchen", PlaybackState.PLAYING, "kitchen", "Shout")
    harness.spotify.get_playback_queue = AsyncMock(return_value=_queue())

    assert await harness.provider.get_queue("kitchen") == []
    assert await harness.provider.get_queue("gone") == []
    harness.spotify.get_playback_queue.assert_not_awaited()


async def test_an_unreadable_queue_is_an_empty_one(harness: _Harness) -> None:
    """Test a failure reading the queue shows as nothing lined up, not as an error."""
    harness.registered["bathroom"] = _speaker("Bathroom", PlaybackState.PLAYING, "spotify", "Shout")
    harness.spotify.get_playback_queue = AsyncMock(
        side_effect=ResourceTemporarilyUnavailable("busy")
    )

    assert await harness.provider.get_queue("bathroom") == []
