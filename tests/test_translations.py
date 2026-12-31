from pathlib import Path

import pytest
from homeassistant.generated.languages import LANGUAGES
from homeassistant.helpers.translation import async_get_translations

from custom_components.nissan_connect.const import DOMAIN

TRANSLATIONS = Path(__file__).parent.parent / "custom_components" / DOMAIN / "translations"


def test_every_file_is_named_after_a_home_assistant_language():
    """Home Assistant never loads a file with any other name."""
    assert {file.stem for file in TRANSLATIONS.glob("[a-z]*.json")} <= LANGUAGES


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("language, name", [("da", "Kilometerstand"), ("nb", "Sist oppdatert")])
async def test_danish_and_norwegian_are_loaded(hass, language, name):
    translations = await async_get_translations(hass, language, "entity", {DOMAIN})

    assert name in translations.values()
