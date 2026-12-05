"""What a Spotify account is playing, as read from the Web API's player object."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from music_assistant_models.enums import MediaType, RepeatMode

# how Spotify names its repeat states, in our terms
_REPEAT_MODES = {"off": RepeatMode.OFF, "track": RepeatMode.ONE, "context": RepeatMode.ALL}


@dataclass(frozen=True)
class SpotifySession:
    """A playback session of a Spotify account on one of its devices."""

    device_id: str | None
    device_name: str
    device_type: str
    # None for a device whose volume cannot be set from outside (a phone on a call,
    # a speaker with its own amplifier control)
    volume: int | None
    playing: bool
    # seconds into the item, as of when the state was read
    position: float
    shuffle: bool | None
    repeat: RepeatMode | None
    # the item, absent while the device plays something Spotify does not describe
    uri: str | None = None
    media_type: MediaType = MediaType.TRACK
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    image_url: str | None = None
    duration: int | None = None


def parse_session(state: dict[str, Any] | None) -> SpotifySession | None:
    """
    Return the session a player object describes, or None when there is none to show.

    :param state: The Web API's player object; None when no device is active.
    """
    if not state or not isinstance(device := state.get("device"), dict):
        return None
    if device.get("is_private_session"):
        # the account asked for this listening not to be shared
        return None
    if not (device_name := device.get("name")):
        return None
    item = state.get("item") if isinstance(state.get("item"), dict) else None
    session = parse_item(item) if item else {}
    volume = device.get("volume_percent")
    return SpotifySession(
        device_id=device.get("id"),
        device_name=device_name,
        device_type=device.get("type") or "Device",
        volume=volume if device.get("supports_volume", True) and volume is not None else None,
        playing=bool(state.get("is_playing")),
        position=(state.get("progress_ms") or 0) / 1000,
        shuffle=state.get("shuffle_state"),
        repeat=_REPEAT_MODES.get(state.get("repeat_state", "")),
        **session,
    )


def parse_item(item: dict[str, Any]) -> dict[str, Any]:
    """
    Return what a track or episode item says about itself, as the fields of a media.

    :param item: A track or episode object of the Web API.
    """
    return _parse_episode(item) if item.get("type") == "episode" else _parse_track(item)


def _parse_track(item: dict[str, Any]) -> dict[str, Any]:
    """Return the session fields a track item fills."""
    album = item.get("album") or {}
    return {
        "uri": item.get("uri"),
        "media_type": MediaType.TRACK,
        "title": item.get("name"),
        "artist": ", ".join(x["name"] for x in item.get("artists") or [] if x.get("name")) or None,
        "album": album.get("name"),
        "image_url": _largest_image(album.get("images")),
        "duration": _seconds(item.get("duration_ms")),
    }


def _parse_episode(item: dict[str, Any]) -> dict[str, Any]:
    """Return the session fields a podcast episode item fills."""
    show = item.get("show") or {}
    return {
        "uri": item.get("uri"),
        "media_type": MediaType.PODCAST_EPISODE,
        "title": item.get("name"),
        "artist": show.get("publisher"),
        "album": show.get("name"),
        "image_url": _largest_image(item.get("images") or show.get("images")),
        "duration": _seconds(item.get("duration_ms")),
    }


def _largest_image(images: list[dict[str, Any]] | None) -> str | None:
    """Return the address of the largest of the images Spotify lists for an item."""
    if not images:
        return None
    return max(images, key=lambda x: x.get("width") or 0).get("url")


def _seconds(milliseconds: int | None) -> int | None:
    """Return a duration Spotify gives in milliseconds as whole seconds."""
    return int(milliseconds / 1000) if milliseconds else None
