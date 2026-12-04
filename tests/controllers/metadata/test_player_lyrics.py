"""Tests for looking up lyrics for what a player is playing."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

from music_assistant_models.enums import MediaType, ProviderFeature
from music_assistant_models.errors import ProviderUnavailableError
from music_assistant_models.media_items import PodcastEpisode, Track
from music_assistant_models.media_items.metadata import MediaItemMetadata
from music_assistant_models.player import PlayerMedia

from music_assistant.constants import CUSTOM_DATA_TRACK_URI
from music_assistant.controllers.metadata.controller import MetaDataController

SOURCE_URI = "spotify_connect://plugin_source/living_room"
LRC = "[00:01.00]Hello"


def _controller(media: PlayerMedia | None) -> tuple[MetaDataController, MagicMock, MagicMock]:
    """
    Create a controller whose one player plays the given media.

    Returns the controller, its mocked MusicAssistant and the one lyrics provider.

    :param media: What the player reports it is playing.
    """
    controller = MetaDataController.__new__(MetaDataController)
    mass = MagicMock()
    mass.players.get_player.return_value.state.current_media = media
    mass.music.get_item_by_uri = AsyncMock(side_effect=ProviderUnavailableError("no provider"))
    # no provider of its own to ask for the track
    mass.get_provider.return_value = None
    lyrics_provider = MagicMock()
    lyrics_provider.supported_features = {ProviderFeature.LYRICS}
    lyrics_provider.get_track_metadata = AsyncMock(return_value=MediaItemMetadata(lrc_lyrics=LRC))
    controller.mass = mass
    controller.logger = MagicMock()
    # `providers` is a read-only property over the loaded metadata providers
    mass.get_providers.return_value = [lyrics_provider]
    return controller, mass, lyrics_provider


def _connect_media(**overrides: object) -> PlayerMedia:
    """Build the media of a Spotify Connect session, as the player reports it."""
    fields: dict[str, object] = {
        "uri": SOURCE_URI,
        "media_type": MediaType.AUDIO_SOURCE,
        "title": "Shout",
        "artist": "Tears for Fears",
        "album": "Songs from the Big Chair",
        "duration": 393,
        "custom_data": {CUSTOM_DATA_TRACK_URI: "spotify:track:abc"},
    }
    fields.update(overrides)
    return PlayerMedia(**fields)  # type: ignore[arg-type]


def _track(name: str = "Shout") -> Track:
    """Build a track as a music provider would return it."""
    return Track(item_id="abc", provider="spotify", name=name, provider_mappings=set())


async def test_the_track_an_external_source_names_is_resolved() -> None:
    """Test the uri a source names its track by is what the lyrics are looked up for."""
    controller, mass, _ = _controller(_connect_media())
    resolved = _track()
    mass.music.get_item_by_uri = AsyncMock(return_value=resolved)

    assert await controller._track_for_player_media(_connect_media()) is resolved
    mass.music.get_item_by_uri.assert_awaited_once_with("spotify:track:abc")


async def test_the_source_address_is_never_resolved_as_a_track() -> None:
    """Test the uri of an external source's media is the source's, not a track's."""
    media = _connect_media(custom_data=None)
    controller, mass, _ = _controller(media)

    track = await controller._track_for_player_media(media)

    mass.music.get_item_by_uri.assert_not_awaited()
    assert track is not None
    assert track.name == "Shout"


async def test_an_unresolvable_track_is_described_by_what_the_player_shows() -> None:
    """Test a track no provider can fetch still gets its name, artist and length looked up."""
    media = _connect_media()
    controller, _mass, _ = _controller(media)

    track = await controller._track_for_player_media(media)

    assert track is not None
    assert (track.name, track.artists[0].name, track.duration) == ("Shout", "Tears for Fears", 393)


async def test_a_playing_episode_is_not_looked_up_as_a_song() -> None:
    """Test a source that names something other than a track gets no lyrics lookup."""
    media = _connect_media(custom_data={CUSTOM_DATA_TRACK_URI: "spotify:episode:abc"})
    controller, mass, _ = _controller(media)
    mass.music.get_item_by_uri = AsyncMock(
        return_value=MagicMock(spec=PodcastEpisode),
    )

    assert await controller._track_for_player_media(media) is None


async def test_a_stream_address_is_not_opened_to_find_the_track() -> None:
    """Test a plain address is skipped: resolving one reads the stream behind it."""
    media = _connect_media(
        uri="http://speaker/stream.mp3", media_type=MediaType.TRACK, custom_data=None
    )
    controller, mass, _ = _controller(media)

    track = await controller._track_for_player_media(media)

    mass.music.get_item_by_uri.assert_not_awaited()
    assert track is not None


async def test_a_radio_title_line_is_split_into_artist_and_title() -> None:
    """Test a station reporting one "artist - title" line is still looked up as a track."""
    media = PlayerMedia(
        uri="radio", media_type=MediaType.RADIO, title="Tears for Fears - Shout | Live"
    )
    controller, _mass, _ = _controller(media)

    track = await controller._track_for_player_media(media)

    assert track is not None
    assert (track.name, track.artists[0].name) == ("Shout", "Tears for Fears")


async def test_a_source_reporting_no_track_has_none() -> None:
    """Test a source that shows only its own name is not looked up."""
    media = PlayerMedia(uri=SOURCE_URI, media_type=MediaType.AUDIO_SOURCE, title="Spotify")
    controller, _mass, _ = _controller(media)

    assert await controller._track_for_player_media(media) is None


async def test_player_lyrics_come_from_the_lyrics_providers() -> None:
    """Test the command returns synced lyrics for the track the player is playing."""
    controller, _mass, lyrics_provider = _controller(_connect_media())

    lyrics, lrc_lyrics = await controller.get_player_lyrics("living_room")

    assert lyrics is None
    assert lrc_lyrics == LRC
    lyrics_provider.get_track_metadata.assert_awaited_once()


async def test_player_lyrics_are_empty_for_an_idle_or_unknown_player() -> None:
    """Test a player with nothing playing, or none at all, yields no lyrics."""
    controller, mass, lyrics_provider = _controller(None)
    assert await controller.get_player_lyrics("living_room") == (None, None)

    mass.players.get_player.return_value = None
    assert await controller.get_player_lyrics("gone") == (None, None)
    lyrics_provider.get_track_metadata.assert_not_awaited()
