"""Tests for reading a Spotify session off the Web API's player object."""

from __future__ import annotations

from typing import Any

from music_assistant_models.enums import MediaType, RepeatMode

from music_assistant.providers.spotify_session.session import parse_session


def _state(**overrides: Any) -> dict[str, Any]:
    """Build a player object for a track playing on a phone."""
    state: dict[str, Any] = {
        "device": {
            "id": "phone1",
            "name": "Will's iPhone",
            "type": "Smartphone",
            "is_active": True,
            "is_private_session": False,
            "supports_volume": True,
            "volume_percent": 60,
        },
        "is_playing": True,
        "progress_ms": 61500,
        "shuffle_state": True,
        "repeat_state": "context",
        "item": {
            "type": "track",
            "uri": "spotify:track:abc",
            "name": "Shout",
            "duration_ms": 393000,
            "artists": [{"name": "Tears for Fears"}, {"name": "Someone Else"}],
            "album": {
                "name": "Songs from the Big Chair",
                "images": [
                    {"url": "http://img/small", "width": 64},
                    {"url": "http://img/large", "width": 640},
                ],
            },
        },
    }
    state.update(overrides)
    return state


def test_a_playing_track_is_read_in_full() -> None:
    """Test the device, the transport state and the track all come across."""
    session = parse_session(_state())

    assert session is not None
    assert (session.device_id, session.device_name, session.device_type) == (
        "phone1",
        "Will's iPhone",
        "Smartphone",
    )
    assert session.playing is True
    assert session.position == 61.5
    assert session.volume == 60
    assert (session.shuffle, session.repeat) == (True, RepeatMode.ALL)
    assert session.uri == "spotify:track:abc"
    assert session.media_type is MediaType.TRACK
    assert (session.title, session.album, session.duration) == (
        "Shout",
        "Songs from the Big Chair",
        393,
    )
    # every artist, as a client searches lyrics by what it is shown
    assert session.artist == "Tears for Fears, Someone Else"
    assert session.image_url == "http://img/large"


def test_no_active_device_is_no_session() -> None:
    """Test an account playing nowhere, which Spotify answers with nothing, has none."""
    assert parse_session(None) is None
    assert parse_session({}) is None


def test_a_private_session_is_not_shown() -> None:
    """Test listening the account asked to keep to itself stays out of Music Assistant."""
    state = _state()
    state["device"]["is_private_session"] = True

    assert parse_session(state) is None


def test_a_device_without_volume_control_reports_no_volume() -> None:
    """Test a device that cannot be set from outside does not offer a volume."""
    state = _state()
    state["device"]["supports_volume"] = False

    session = parse_session(state)

    assert session is not None
    assert session.volume is None


def test_an_episode_is_described_by_its_show() -> None:
    """Test a podcast episode takes its show for an album and the publisher for an artist."""
    session = parse_session(
        _state(
            item={
                "type": "episode",
                "uri": "spotify:episode:xyz",
                "name": "Episode 12",
                "duration_ms": 1800000,
                "images": [{"url": "http://img/episode", "width": 300}],
                "show": {"name": "The Show", "publisher": "The Makers"},
            }
        )
    )

    assert session is not None
    assert session.media_type is MediaType.PODCAST_EPISODE
    assert (session.title, session.artist, session.album) == (
        "Episode 12",
        "The Makers",
        "The Show",
    )
    assert session.duration == 1800


def test_a_session_without_an_item_still_names_its_device() -> None:
    """Test a device playing something Spotify does not describe (an advert) is a session."""
    session = parse_session(_state(item=None, is_playing=False))

    assert session is not None
    assert session.device_name == "Will's iPhone"
    assert session.uri is None
    assert session.playing is False
