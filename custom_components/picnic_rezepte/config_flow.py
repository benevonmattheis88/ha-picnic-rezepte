"""Einrichtung: nur bestätigen, die Anmeldung kommt von Picnic und Mealie."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class PicnicRezepteFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        for domain in ("picnic", "mealie"):
            if not self.hass.config_entries.async_loaded_entries(domain):
                return self.async_abort(reason=f"{domain}_fehlt")
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Picnic-Rezepte", data={})
