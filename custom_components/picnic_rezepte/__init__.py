"""Picnic-Rezepte: Rezepte mit Herz nach Mealie und zurück in den Picnic-Warenkorb.

Nutzt die Anmeldungen der Integrationen Picnic und Mealie. Es wird nie bestellt.
"""
from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import quote

from aiohttp import ClientError, FormData
import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType

from . import parser
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

# Am 2027-01-01 mit deutschem Konto geprüft: nur der Server .de liefert Rezeptfotos, .nl antwortet mit 403.
BILD = "https://storefront-prod.de.picnicinternational.com/static/images/{}/1250x1250.png"
KATEGORIE = "abstimm"
PORTIONEN = "input_number.picnic_portionen"


def _client(hass: HomeAssistant, domain: str) -> Any:
    entries = hass.config_entries.async_loaded_entries(domain)
    if not entries:
        raise HomeAssistantError(f"Die Integration {domain} ist nicht eingerichtet oder nicht geladen")
    data = entries[0].runtime_data
    return data.picnic_api_client if domain == "picnic" else data.client


class Rezepte:
    """Verbindet Picnic und Mealie."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.store: Store[dict[str, str]] = Store(hass, 1, DOMAIN)
        self.links: dict[str, str] = {}  # Picnic-ID -> Mealie-ID

    async def async_load(self) -> None:
        self.links = await self.store.async_load() or {}

    # --- Picnic -----------------------------------------------------------

    async def page(self, path: str) -> Any:
        return await self._picnic("_get", f"/pages/{path}")

    async def task(self, name: str, payload: dict[str, Any]) -> Any:
        return await self._picnic("_post", f"/pages/task/{name}", {"payload": payload})

    async def _picnic(self, method: str, *args: Any) -> Any:
        client = _client(self.hass, "picnic")

        def _call() -> Any:
            return getattr(client, method)(*args, add_picnic_headers=True)

        try:
            result = await self.hass.async_add_executor_job(_call)
        except Exception as err:  # Bibliothek wirft je nach Fehler sehr verschiedene Klassen
            raise HomeAssistantError(f"Picnic antwortet nicht wie erwartet: {err}") from err
        if isinstance(result, dict) and (error := result.get("error")):
            raise HomeAssistantError(f"Picnic meldet einen Fehler: {error}")
        return result

    async def saved(self) -> list[dict]:
        return parser.saved_recipes(await self.page("saved-deep-dive-page-content"))

    async def recipe(self, recipe_id: str, portions: int | None = None) -> dict:
        query = f"&portions={portions}" if portions else ""
        page = await self.page(f"selling-group-details-page?selling_group_id={quote(recipe_id)}{query}")
        try:
            return parser.recipe(recipe_id, page)
        except parser.PicnicSeiteUnbekannt as err:
            raise HomeAssistantError(str(err)) from err

    # --- Mealie -----------------------------------------------------------

    async def _mealie_recipes(self) -> list[Any]:
        client = _client(self.hass, "mealie")
        return (await client.get_recipes(per_page=-1)).items

    async def link(self, recipe_id: str, mealie_id: str) -> None:
        self.links[recipe_id] = mealie_id
        await self.store.async_save(self.links)

    def portions(self) -> int | None:
        """Wunschportionen aus dem optionalen Helfer input_number.picnic_portionen."""
        state = self.hass.states.get(PORTIONEN)
        try:
            return int(float(state.state)) if state else None
        except ValueError:  # unknown oder unavailable
            return None

    async def _recipe_for_mealie(self, recipe_id: str, portions: int | None) -> dict:
        """Rezept für die Wunschportionen, sonst für die Portionen des Originals.

        Ohne Vorgabe rechnet Picnic auf die Haushaltsgröße um, das gibt krumme Mengen (0,63 Bund).
        """
        data = await self.recipe(recipe_id, portions)
        if not portions and data["standard_portionen"] and data["portionen"] != data["standard_portionen"]:
            data = await self.recipe(recipe_id, data["standard_portionen"])
        return data

    async def transfer(
        self, recipe_id: str, mealie_id: str | None, portions: int | None = None, refresh: bool = False
    ) -> dict:
        """Legt ein Rezept an. Gibt es den Namen schon, wird nur verknüpft."""
        existing = await self._mealie_recipes()
        ids = {r.recipe_id for r in existing}
        if mealie_id:
            if mealie_id not in ids:
                raise ServiceValidationError("Dieses Rezept gibt es in Mealie nicht")
            await self.link(recipe_id, mealie_id)
            return {"ergebnis": "verknuepft", "mealie_id": mealie_id}
        if self.links.get(recipe_id) in ids:
            vorhanden = next(r for r in existing if r.recipe_id == self.links[recipe_id])
            antwort = {"ergebnis": "schon_da", "mealie_id": vorhanden.recipe_id}
            if not refresh and vorhanden.image:
                return antwort
            client = _client(self.hass, "mealie")
            data = await self._recipe_for_mealie(recipe_id, portions)
            if refresh:
                await self._refresh(client, vorhanden.slug, data)
                antwort |= {"ergebnis": "aktualisiert", "portionen": data["portionen"]}
            if not vorhanden.image:  # Foto nachholen, falls es beim Anlegen nicht klappte
                antwort["bild"] = await self._image(client, vorhanden.slug, data["bild"])
            return antwort

        data = await self._recipe_for_mealie(recipe_id, portions)
        name = parser.normalize(data["name"])
        if same := next((r for r in existing if parser.normalize(r.name) == name), None):
            await self.link(recipe_id, same.recipe_id)
            return {"ergebnis": "schon_da", "mealie_id": same.recipe_id}
        if not data["zutaten"] or not data["schritte"]:
            raise HomeAssistantError(f"„{data['name']}“ ist unvollständig lesbar, nichts angelegt")

        client = _client(self.hass, "mealie")
        new = await client.create_recipe(data["name"])
        try:
            await self._fill(client, new.slug, data)
        except Exception:
            await client.delete_recipe(new.slug)  # nur das eben selbst angelegte, halbe Rezept
            raise
        await self.link(recipe_id, new.recipe_id)
        bild = await self._image(client, new.slug, data["bild"])
        return {"ergebnis": "angelegt", "mealie_id": new.recipe_id, "slug": new.slug, "bild": bild}

    async def _refresh(self, client: Any, slug: str, data: dict) -> None:
        """Überschreibt nur Rezepte, die diese Integration selbst angelegt hat."""
        raw = json.loads(await client._get(f"api/recipes/{slug}"))  # noqa: SLF001
        if (raw.get("extras") or {}).get("picnic_id") != data["id"]:
            raise ServiceValidationError("Dieses Rezept wurde von Hand angelegt und bleibt unverändert")
        if not data["zutaten"] or not data["schritte"]:
            raise HomeAssistantError(f"„{data['name']}“ ist unvollständig lesbar, nichts geändert")
        await self._fill(client, slug, data)

    async def _fill(self, client: Any, slug: str, data: dict) -> None:
        raw = json.loads(await client._get(f"api/recipes/{slug}"))  # noqa: SLF001
        raw["description"] = data["beschreibung"]
        raw["recipeServings"] = data["portionen"] or 0
        if data["minuten"]:
            if "totalTimeSeconds" in raw:
                raw["totalTimeSeconds"] = data["minuten"] * 60
            else:
                raw["totalTime"] = f"{data['minuten']} Minuten"
        raw["recipeIngredient"] = [
            {"note": parser.ingredient_text(z), "quantity": 0}
            for z in data["zutaten"]
            if z["art"] != "COMPLEMENTARY"  # Nachtisch-Werbung, gehört nicht zum Gericht
        ]
        raw["recipeInstructions"] = [{"text": s, "ingredientReferences": []} for s in data["schritte"]]
        raw["extras"] = {**(raw.get("extras") or {}), "picnic_id": data["id"]}
        cats = json.loads(
            await client._get("api/organizers/categories", {"perPage": -1})  # noqa: SLF001
        )["items"]
        raw["recipeCategory"] = [c for c in cats if KATEGORIE in c["name"].lower()]
        await client._put(f"api/recipes/{slug}", raw)  # noqa: SLF001

    async def _image(self, client: Any, slug: str, image_id: str | None) -> bool:
        """Foto übernehmen. Ein fehlendes Foto ist kein Grund abzubrechen."""
        if not image_id:
            return False
        session = async_get_clientsession(self.hass)
        try:
            async with session.get(BILD.format(image_id), timeout=30) as response:
                response.raise_for_status()
                content = await response.read()
            form = FormData()
            form.add_field("image", content, filename="bild.png", content_type="image/png")
            form.add_field("extension", "png")
            async with client.session.put(
                f"{client.api_host.rstrip('/')}/api/recipes/{slug}/image",
                data=form,
                headers={"Authorization": f"Bearer {client.token}"},
                timeout=30,
            ) as response:
                response.raise_for_status()
        except (ClientError, TimeoutError) as err:
            _LOGGER.warning("Foto für %s nicht übernommen: %s", slug, err)
            return False
        return True

    def picnic_id(self, data: dict[str, Any]) -> str | None:
        """Picnic-ID direkt oder über das verknüpfte Mealie-Rezept."""
        if rid := data.get("rezept_id"):
            return rid
        for rid, mealie_id in self.links.items():
            if mealie_id == data.get("mealie_id"):
                return rid
        return None


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Aktionen anmelden."""
    rezepte = Rezepte(hass)
    await rezepte.async_load()

    async def liste(call: ServiceCall) -> ServiceResponse:
        return {
            "rezepte": [{**r, "mealie_id": rezepte.links.get(r["id"])} for r in await rezepte.saved()]
        }

    async def rezept(call: ServiceCall) -> ServiceResponse:
        return await rezepte.recipe(call.data["rezept_id"], call.data.get("portionen"))

    async def uebertragen(call: ServiceCall) -> ServiceResponse:
        return await rezepte.transfer(
            call.data["rezept_id"],
            call.data.get("mealie_id"),
            call.data.get("portionen") or rezepte.portions(),
            call.data["aktualisieren"],
        )

    async def in_warenkorb(call: ServiceCall) -> ServiceResponse:
        if not (rid := rezepte.picnic_id(call.data)):
            return {"ergebnis": "nicht_verknuepft"}
        payload: dict[str, Any] = {"selling_group_id": rid}
        if portions := call.data.get("portionen") or rezepte.portions():
            payload["portions"] = portions
        result = await rezepte.task("assign-selling-group-to-basket", payload)
        result = result if isinstance(result, dict) else {}
        return {
            "ergebnis": "im_warenkorb",
            "rezept_id": rid,
            "portionen": result.get("assignedNumberOfPortions"),
            "etwas_fehlt": result.get("anyUnavailableIngredient"),
        }

    async def aus_warenkorb(call: ServiceCall) -> ServiceResponse:
        if not (rid := rezepte.picnic_id(call.data)):
            return {"ergebnis": "nicht_verknuepft"}
        await rezepte.task("remove-selling-group-from-basket", {"selling_group_id": rid})
        return {"ergebnis": "entfernt", "rezept_id": rid}

    async def seite(call: ServiceCall) -> ServiceResponse:
        text = json.dumps(await rezepte.page(call.data["seite"]), ensure_ascii=False)
        start = call.data["ab"]
        return {"laenge": len(text), "text": text[start : start + call.data["zeichen"]]}

    portionen = vol.All(vol.Coerce(int), vol.Range(min=1, max=20))
    welches = {
        vol.Exclusive("rezept_id", "rezept"): cv.string,
        vol.Exclusive("mealie_id", "rezept"): cv.string,
    }
    for name, handler, schema, antwort in (
        ("liste", liste, {}, SupportsResponse.ONLY),
        (
            "rezept",
            rezept,
            {vol.Required("rezept_id"): cv.string, vol.Optional("portionen"): portionen},
            SupportsResponse.ONLY,
        ),
        (
            "uebertragen",
            uebertragen,
            {
                vol.Required("rezept_id"): cv.string,
                vol.Optional("mealie_id"): cv.string,
                vol.Optional("portionen"): portionen,
                vol.Optional("aktualisieren", default=False): cv.boolean,
            },
            SupportsResponse.OPTIONAL,
        ),
        ("in_warenkorb", in_warenkorb, {**welches, vol.Optional("portionen"): portionen}, SupportsResponse.OPTIONAL),
        ("aus_warenkorb", aus_warenkorb, welches, SupportsResponse.OPTIONAL),
        (
            "seite",
            seite,
            {
                vol.Required("seite"): cv.string,
                vol.Optional("ab", default=0): cv.positive_int,
                vol.Optional("zeichen", default=20000): vol.All(vol.Coerce(int), vol.Range(min=1, max=100000)),
            },
            SupportsResponse.ONLY,
        ),
    ):
        hass.services.async_register(DOMAIN, name, handler, schema=vol.Schema(schema), supports_response=antwort)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return True
