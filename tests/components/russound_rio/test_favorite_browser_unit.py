"""Focused tests for favorites and streamer menu handling."""

from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call

from aiorussound.rio import MediaManagementMenuItem, MediaManagementMenuPage
from aiorussound.rio.models import FavoriteScope, RussoundFavorite

from homeassistant.components.russound_rio import media_browser
from homeassistant.components.russound_rio.const import RUSSOUND_MEDIA_TYPE_FAVORITE
from homeassistant.components.russound_rio.media_player import RussoundZoneDevice
from homeassistant.components.media_player import BrowseError
from homeassistant.exceptions import HomeAssistantError


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    async def test_streamer_timeout_is_reported_as_browse_error(self) -> None:
        session = AsyncMock()
        session.__aenter__.return_value = session
        session.initialize.side_effect = TimeoutError
        zone = SimpleNamespace(
            create_media_management_session=Mock(return_value=session)
        )
        with self.assertRaisesRegex(BrowseError, "try again"):
            await media_browser._media_management_payload(zone, "")

    async def test_root_only_offers_favorites_when_supported(self) -> None:
        source = SimpleNamespace(type=None)
        zone = SimpleNamespace(fetch_current_source=Mock(return_value=source))
        for version, expected in (
            ("1.06.00", []),
            ("1.07.00", ["System Favorites", "Zone Favorites"]),
        ):
            client = SimpleNamespace(rio_version=version, sources={})
            root = await media_browser.async_browse_media(
                None, client, None, None, zone
            )
            self.assertEqual([child.title for child in root.children], expected)

    async def test_discovery_routes_by_scope_and_preserves_identity(self) -> None:
        system = RussoundFavorite(15, FavoriteScope.SYSTEM, "System station")
        zone_favorite = RussoundFavorite(2, FavoriteScope.ZONE, "Office station")
        client = SimpleNamespace(get_system_favorites=AsyncMock(return_value=(system,)))
        zone = SimpleNamespace(get_favorites=AsyncMock(return_value=(zone_favorite,)))
        for scope, favorite in (("system", system), ("zone", zone_favorite)):
            page = await media_browser.async_browse_media(
                None, client, scope, RUSSOUND_MEDIA_TYPE_FAVORITE, zone
            )
            self.assertEqual(page.children[0].title, favorite.name)
            self.assertEqual(
                page.children[0].media_content_id, f"{scope}/{favorite.favorite_id}"
            )
            self.assertTrue(page.children[0].can_play)
        client.get_system_favorites.assert_awaited_once()
        zone.get_favorites.assert_awaited_once()

    async def test_favorite_playback_and_invalid_ids(self) -> None:
        entity = SimpleNamespace(async_restore_favorite=AsyncMock())
        await RussoundZoneDevice.async_play_media(
            entity, RUSSOUND_MEDIA_TYPE_FAVORITE, "zone/2"
        )
        entity.async_restore_favorite.assert_awaited_once_with(2, "zone")
        for bad in ("zone/5", "system/0", "other/1", "zone/not-a-number"):
            with self.subTest(bad=bad), self.assertRaises(HomeAssistantError):
                await RussoundZoneDevice.async_play_media(
                    entity, RUSSOUND_MEDIA_TYPE_FAVORITE, bad
                )
        self.assertEqual(entity.async_restore_favorite.await_count, 1)

    async def test_provider_menu_hidden_items_and_navigation_modes(self) -> None:
        page = MediaManagementMenuPage(
            4,
            4,
            (
                MediaManagementMenuItem(1, "", is_menu=False, attributes="h"),
                MediaManagementMenuItem(
                    2,
                    "SiriusXM",
                    is_menu=False,
                    attributes="#J",
                    image_url="skin:iconSirius",
                ),
                MediaManagementMenuItem(3, "Track", is_menu=False, attributes="J"),
                MediaManagementMenuItem(
                    4, "Password", is_menu=False, attributes="XJes"
                ),
            ),
        )
        result = media_browser._media_management_page_payload(page, ())
        self.assertEqual(
            [item.title for item in result.children], ["SiriusXM", "Track"]
        )
        self.assertTrue(result.children[0].can_expand)
        self.assertFalse(result.children[0].can_play)
        self.assertIsNone(result.children[0].thumbnail)
        self.assertTrue(result.children[1].can_play)
        session = AsyncMock()
        session.__aenter__.return_value = session
        zone = SimpleNamespace(
            create_media_management_session=Mock(return_value=session)
        )
        await media_browser.async_play_media_management(zone, "2/3")
        self.assertEqual(
            session.select_item.await_args_list,
            [
                call(2, select_option="norestore"),
                call(3, select_option="default", expect_page=False),
            ],
        )


if __name__ == "__main__":
    unittest.main()
