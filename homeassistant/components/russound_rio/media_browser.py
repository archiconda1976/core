"""Support for Russound media browsing."""

from aiorussound.const import FeatureFlag
from aiorussound.exceptions import RussoundError
from aiorussound.rio import (
    MediaManagementMenuItem,
    MediaManagementMenuPage,
    RussoundRIOClient,
    Zone,
)
from aiorussound.rio.models import RussoundFavorite, SourceType
from aiorussound.util import is_feature_supported

from homeassistant.components.media_player import BrowseError, BrowseMedia, MediaClass
from homeassistant.core import HomeAssistant

from .const import RUSSOUND_MEDIA_TYPE_FAVORITE, RUSSOUND_MEDIA_TYPE_MEDIA_MANAGEMENT

_PROVIDER_ATTRIBUTES = frozenset("#$%^&*()-_!+[]|@")


async def async_browse_media(
    hass: HomeAssistant,
    client: RussoundRIOClient,
    media_content_id: str | None,
    media_content_type: str | None,
    zone: Zone,
) -> BrowseMedia:
    """Browse media."""
    if media_content_type == RUSSOUND_MEDIA_TYPE_MEDIA_MANAGEMENT:
        return await _media_management_payload(zone, media_content_id)

    if media_content_type == "presets":
        return await _presets_payload(_find_presets_by_zone(client, zone))

    if media_content_type == RUSSOUND_MEDIA_TYPE_FAVORITE:
        if media_content_id == "system":
            return _favorites_payload(await client.get_system_favorites(), "system")
        if media_content_id == "zone":
            return _favorites_payload(await zone.get_favorites(), "zone")
        raise BrowseError("Unknown Russound favorite scope")

    return await _root_payload(
        hass,
        _find_presets_by_zone(client, zone),
        _supports_media_management(zone),
        bool(client.rio_version)
        and is_feature_supported(client.rio_version, FeatureFlag.SUPPORT_FAVORITES),
    )


async def _root_payload(
    hass: HomeAssistant,
    presets_by_zone: dict[int, dict[int, str]],
    supports_media_management: bool,
    supports_favorites: bool,
) -> BrowseMedia:
    """Return root payload for Russound RIO."""
    children: list[BrowseMedia] = []

    if supports_favorites:
        for scope, title in (
            ("system", "System Favorites"),
            ("zone", "Zone Favorites"),
        ):
            children.append(
                BrowseMedia(
                    title=title,
                    media_class=MediaClass.DIRECTORY,
                    media_content_id=scope,
                    media_content_type=RUSSOUND_MEDIA_TYPE_FAVORITE,
                    can_play=False,
                    can_expand=True,
                )
            )

    if presets_by_zone:
        children.append(
            BrowseMedia(
                title="Presets",
                media_class=MediaClass.DIRECTORY,
                media_content_id="",
                media_content_type="presets",
                thumbnail="/api/brands/integration/russound_rio/logo.png",
                can_play=False,
                can_expand=True,
            )
        )

    if supports_media_management:
        children.append(
            BrowseMedia(
                title="Browse Music",
                media_class=MediaClass.DIRECTORY,
                media_content_id="",
                media_content_type=RUSSOUND_MEDIA_TYPE_MEDIA_MANAGEMENT,
                thumbnail="/api/brands/integration/russound_rio/logo.png",
                can_play=False,
                can_expand=True,
            )
        )

    return BrowseMedia(
        title="Russound",
        media_class=MediaClass.DIRECTORY,
        media_content_id="",
        media_content_type="root",
        can_play=False,
        can_expand=True,
        children=children,
    )


async def async_play_media_management(zone: Zone, media_id: str) -> None:
    """Play a media-management item addressed by its opaque menu path."""
    menu_path = _decode_media_management_path(media_id)
    if not menu_path:
        raise ValueError("A Media Management item path is required")

    async with zone.create_media_management_session() as session:
        await session.initialize()
        for item_id in menu_path[:-1]:
            await session.select_item(item_id, select_option="norestore")
        await session.select_item(
            menu_path[-1], select_option="default", expect_page=False
        )


async def _media_management_payload(
    zone: Zone, media_content_id: str | None
) -> BrowseMedia:
    """Return one controller-routed Media Management menu page."""
    menu_path = _decode_media_management_path(media_content_id)

    try:
        async with zone.create_media_management_session() as session:
            page = await session.initialize()
            for item_id in menu_path:
                selected_page = await session.select_item(
                    item_id, select_option="norestore"
                )
                if selected_page is None:
                    raise BrowseError(
                        "The selected Russound item does not contain a menu"
                    )
                page = selected_page
    except (RussoundError, TimeoutError) as err:
        raise BrowseError(
            "Unable to load the Russound streamer menu; try again"
        ) from err

    return _media_management_page_payload(page, menu_path)


def _media_management_page_payload(
    page: MediaManagementMenuPage, menu_path: tuple[int, ...]
) -> BrowseMedia:
    """Translate a RIO Media Management page into Home Assistant browse media."""
    children = [
        BrowseMedia(
            title=item.text,
            media_class=MediaClass.DIRECTORY if _is_menu(item) else MediaClass.TRACK,
            media_content_id=_encode_media_management_path((*menu_path, item.item_id)),
            media_content_type=RUSSOUND_MEDIA_TYPE_MEDIA_MANAGEMENT,
            thumbnail=item.image_url
            if item.image_url and item.image_url.startswith(("https://", "http://"))
            else None,
            can_play=not _is_menu(item),
            can_expand=_is_menu(item),
        )
        for item in page.menu_items
        if item.text.strip() and not set(item.attributes or "") & {"h", "X", "e"}
    ]

    return BrowseMedia(
        title="Browse Music",
        media_class=MediaClass.DIRECTORY,
        media_content_id=_encode_media_management_path(menu_path),
        media_content_type=RUSSOUND_MEDIA_TYPE_MEDIA_MANAGEMENT,
        can_play=False,
        can_expand=True,
        children=children,
    )


def _is_menu(item: MediaManagementMenuItem) -> bool:
    """Include provider entries that the streamer marks as non-menu items."""
    return item.is_menu is not False or bool(
        set(item.attributes or "") & _PROVIDER_ATTRIBUTES
    )


def _favorites_payload(
    favorites: tuple[RussoundFavorite, ...], scope: str
) -> BrowseMedia:
    """Expose controller favorites as playable entries."""
    title = "System Favorites" if scope == "system" else "Zone Favorites"
    return BrowseMedia(
        title=title,
        media_class=MediaClass.DIRECTORY,
        media_content_id=scope,
        media_content_type=RUSSOUND_MEDIA_TYPE_FAVORITE,
        can_play=False,
        can_expand=True,
        children=[
            BrowseMedia(
                title=favorite.name or f"Favorite {favorite.favorite_id}",
                media_class=MediaClass.MUSIC,
                media_content_id=f"{scope}/{favorite.favorite_id}",
                media_content_type=RUSSOUND_MEDIA_TYPE_FAVORITE,
                thumbnail=favorite.album_cover_url or None,
                can_play=True,
                can_expand=False,
            )
            for favorite in favorites
        ],
    )


def _supports_media_management(zone: Zone) -> bool:
    """Return whether the selected source is a Russound media streamer."""
    source = zone.fetch_current_source()
    return source is not None and source.type == SourceType.RUSSOUND_MEDIA_STREAMER


def _decode_media_management_path(media_content_id: str | None) -> tuple[int, ...]:
    """Decode a slash-delimited Media Management menu path."""
    if not media_content_id:
        return ()

    try:
        menu_path = tuple(int(item_id) for item_id in media_content_id.split("/"))
    except ValueError as err:
        raise ValueError("Invalid Media Management item path") from err

    if not all(1 <= item_id <= 2**32 for item_id in menu_path):
        raise ValueError("Invalid Media Management item path")
    return menu_path


def _encode_media_management_path(menu_path: tuple[int, ...]) -> str:
    """Encode a Media Management menu path for Home Assistant's browse API."""
    return "/".join(str(item_id) for item_id in menu_path)


async def _presets_payload(presets_by_zone: dict[int, dict[int, str]]) -> BrowseMedia:
    """Create payload to list presets."""
    children: list[BrowseMedia] = []
    for source_id, presets in presets_by_zone.items():
        for preset_id, preset_name in presets.items():
            children.append(
                BrowseMedia(
                    title=preset_name,
                    media_class=MediaClass.CHANNEL,
                    media_content_id=f"{source_id},{preset_id}",
                    media_content_type="preset",
                    can_play=True,
                    can_expand=False,
                )
            )

    return BrowseMedia(
        title="Presets",
        media_class=MediaClass.DIRECTORY,
        media_content_id="",
        media_content_type="presets",
        can_play=False,
        can_expand=True,
        children=children,
    )


def _find_presets_by_zone(
    client: RussoundRIOClient, zone: Zone
) -> dict[int, dict[int, str]]:
    """Returns a dict by {source_id: {preset_id: preset_name}}."""
    assert client.rio_version
    return {
        source_id: source.presets
        for source_id, source in client.sources.items()
        if source.presets
        and (
            not is_feature_supported(
                client.rio_version, FeatureFlag.SUPPORT_ZONE_SOURCE_EXCLUSION
            )
            or source_id in zone.enabled_sources
        )
    }
