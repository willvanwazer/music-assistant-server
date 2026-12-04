"""
Spotify Session player provider.

Shows what a Spotify account is playing on a device outside Music Assistant (a phone,
a computer, a car) as a player of its own, so that session can be seen and controlled
from Music Assistant like any room. Audio never passes through: the device plays it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .provider import SpotifySessionProvider

if TYPE_CHECKING:
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.enums import ProviderFeature
    from music_assistant_models.provider import ProviderManifest

    from music_assistant import MusicAssistant
    from music_assistant.models import ProviderInstanceType

SUPPORTED_FEATURES: set[ProviderFeature] = set()


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Initialize provider(instance) with given configuration."""
    return SpotifySessionProvider(mass, manifest, config, SUPPORTED_FEATURES)
