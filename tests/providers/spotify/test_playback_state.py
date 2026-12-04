"""Tests for reading and controlling what the Spotify account is playing."""

from typing import Any
from unittest.mock import AsyncMock, MagicMock

from music_assistant.helpers.throttle_retry import ThrottlerManager
from music_assistant.providers.spotify.provider import SpotifyProvider


def _make_provider() -> SpotifyProvider:
    """Return a Spotify provider with its api calls stubbed out."""
    provider = object.__new__(SpotifyProvider)
    provider.config = MagicMock(instance_id="spotify--test")
    provider.manifest = MagicMock(domain="spotify")
    provider.logger = MagicMock()
    provider.mass = MagicMock()
    provider.throttler = ThrottlerManager(rate_limit=30, period=30)
    provider._get_auth_info = AsyncMock(  # type: ignore[method-assign]
        return_value={"access_token": "token"}
    )
    provider._put_data = AsyncMock()  # type: ignore[method-assign]
    provider._post_data = AsyncMock(return_value={})  # type: ignore[method-assign]
    return provider


def _answer(
    provider: SpotifyProvider, status: int, body: dict[str, Any] | None
) -> tuple[MagicMock, MagicMock]:
    """
    Make Spotify answer the next GET with the given status and body.

    Returns the stubbed GET and the response it hands out.

    :param provider: The provider whose http session is stubbed.
    :param status: The http status of the answer.
    :param body: The json body of the answer.
    """
    response = MagicMock()
    response.status = status
    response.headers = {}
    response.json = AsyncMock(return_value=body)
    request = MagicMock()
    request.__aenter__ = AsyncMock(return_value=response)
    request.__aexit__ = AsyncMock(return_value=False)
    get = MagicMock(return_value=request)
    mass = MagicMock()
    mass.http_session.get = get
    provider.mass = mass
    return get, response


async def test_the_playback_state_is_the_player_object() -> None:
    """Test what the account plays is returned as Spotify reports it, episodes included."""
    provider = _make_provider()
    get, _ = _answer(provider, 200, {"is_playing": True, "device": {"name": "Phone"}})

    state = await provider.get_playback_state()

    assert state == {"is_playing": True, "device": {"name": "Phone"}}
    request = get.call_args
    assert request.args[0] == "https://api.spotify.com/v1/me/player"
    assert request.kwargs["params"]["additional_types"] == "track,episode"


async def test_an_idle_account_has_no_playback_state() -> None:
    """Test the empty answer Spotify gives for an account playing nowhere reads as None."""
    provider = _make_provider()
    _, response = _answer(provider, 204, None)

    assert await provider.get_playback_state() is None
    # there is no body to read
    response.json.assert_not_awaited()


async def test_commands_go_to_the_endpoint_and_method_spotify_expects() -> None:
    """Test each transport command is sent the way the Web API wants it."""
    provider = _make_provider()
    put = provider._put_data
    post = provider._post_data

    await provider.control_playback("pause", "phone1")
    put.assert_awaited_with("me/player/pause", device_id="phone1")  # type: ignore[attr-defined]

    await provider.control_playback("seek", "phone1", position_ms=90000)
    put.assert_awaited_with(  # type: ignore[attr-defined]
        "me/player/seek", position_ms=90000, device_id="phone1"
    )

    await provider.control_playback("next", "phone1")
    post.assert_awaited_with(  # type: ignore[attr-defined]
        "me/player/next", want_result=False, device_id="phone1"
    )

    # without a device the command goes to whichever one is active
    await provider.control_playback("previous")
    post.assert_awaited_with("me/player/previous", want_result=False)  # type: ignore[attr-defined]
