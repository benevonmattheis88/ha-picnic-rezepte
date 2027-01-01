"""Liest Picnic-Seiten (verschachteltes JSON). Ohne Home Assistant testbar."""
from __future__ import annotations

from collections.abc import Callable, Iterator
import re
from typing import Any

SCHEMA = "iglu:tech.picnic.snowplow.analytics/recipe/jsonschema/"


class PicnicSeiteUnbekannt(Exception):
    """Die Seite enthält nicht, was erwartet wurde."""


def walk(node: Any) -> Iterator[dict]:
    """Alle Objekte eines Baums, Eltern vor Kindern."""
    if isinstance(node, list):
        for child in node:
            yield from walk(child)
    elif isinstance(node, dict):
        yield node
        for child in node.values():
            yield from walk(child)


def find(node: Any, test: Callable[[dict], bool]) -> dict | None:
    return next((n for n in walk(node) if test(n)), None)


def by_id(node: Any, ident: str) -> dict | None:
    return find(node, lambda n: n.get("id") == ident)


def clean(text: Any, keep_bold: bool = False) -> str:
    """Entfernt Farbmarken wie #(#333333) und auf Wunsch Fettdruck."""
    if not isinstance(text, str):
        return ""
    text = re.sub(r"#\([^)]+\)", "", text).replace("\u00a0", " ")
    if not keep_bold:
        text = text.replace("**", "").replace("__", "")
    return text.strip()


def _children(node: dict) -> list[dict]:
    kids = node.get("children", node.get("child"))
    if isinstance(kids, dict):
        return [kids]
    return [k for k in kids if isinstance(k, dict)] if isinstance(kids, list) else []


def _is_text(node: dict) -> bool:
    return node.get("type") == "RICH_TEXT" and isinstance(node.get("markdown"), str)


def _contexts(node: dict) -> list[dict]:
    analytics = node.get("analytics")
    ctx = analytics.get("contexts") if isinstance(analytics, dict) else None
    return [c for c in ctx if isinstance(c, dict)] if isinstance(ctx, list) else []


def _recipe_context(node: dict) -> dict | None:
    for ctx in _contexts(node):
        data = ctx.get("data")
        if str(ctx.get("schema", "")).startswith(SCHEMA) and isinstance(data, dict):
            return data
    return None


def _component(node: dict | None) -> dict:
    """Der Inhalt eines PML-Blocks."""
    if node is None:
        return {}
    pml = node.get("pml")
    if not isinstance(pml, dict):
        found = find(node, lambda n: isinstance(n.get("pml"), dict))
        pml = found["pml"] if found else {}
    component = pml.get("component")
    return component if isinstance(component, dict) else {}


def minutes(text: str) -> int | None:
    """„20 min“, „15 + 25 min“ oder „1 h 10 min“ in Minuten."""
    if m := re.match(r"(\d+(?:\s*\+\s*\d+)*)\s*min", text, re.I):
        return sum(int(p) for p in m[1].split("+"))
    hours = re.search(r"(\d+)\s*(?:std|h)\b", text, re.I)
    mins = re.search(r"(\d+)\s*min", text, re.I)
    if not hours and not mins:
        return None
    return int(hours[1] if hours else 0) * 60 + int(mins[1] if mins else 0)


def _visible_texts(node: Any) -> list[tuple[str, str | None]]:
    if isinstance(node, list):
        return [t for child in node for t in _visible_texts(child)]
    if not isinstance(node, dict) or node.get("isHidden") not in (None, False):
        return []
    out = []
    if _is_text(node) and (text := clean(node["markdown"])):
        out.append((text, node.get("textType")))
    for key, value in node.items():
        if key != "analytics":
            out += _visible_texts(value)
    return out


def saved_recipes(page: Any) -> list[dict]:
    """Rezeptkacheln der Seite „gespeicherte Rezepte“, jede einmal."""
    found: dict[str, dict] = {}
    for tile in walk(page):
        if tile.get("type") != "PML":
            continue
        data = _recipe_context(tile)
        if not data or not isinstance(data.get("recipe_id"), str):
            continue
        name = (data.get("recipe_name") or "").strip()
        if not name:
            texts = _visible_texts(tile.get("pml"))
            name = next((t for t, kind in texts if kind == "SUBTITLE1"), texts[0][0] if texts else "")
        found.setdefault(data["recipe_id"], {"id": data["recipe_id"], "name": name})
    return list(found.values())


def _ingredient_tile(tile: dict) -> dict:
    """Produktname, Packungsgröße und benötigte Menge einer Zutatenkachel."""
    path: list[dict] = []

    def visit(node: Any) -> dict | None:
        if isinstance(node, list):
            return next((r for c in node if (r := visit(c))), None)
        if not isinstance(node, dict):
            return None
        if _is_text(node) and node.get("textType") == "SUBTITLE1":
            return node
        path.append(node)
        if result := next((r for c in node.values() if (r := visit(c))), None):
            return result
        path.pop()
        return None

    name = visit(tile.get("pml"))
    stacks = [n for n in reversed(path) if n.get("type") == "STACK"]
    info = stacks[1] if len(stacks) > 1 else None
    rows = [
        kids
        for n in (_children(info) if info else [])
        if n.get("type") == "STACK" and (kids := _children(n)) and all(map(_is_text, kids))
    ]
    row = [clean(t["markdown"]) for t in rows[-1]] if rows else []
    return {
        "name": clean(name["markdown"]) if name else "",
        "packung": row[0] if row else "",
        "benoetigt": row[1] if len(row) > 1 else "",
    }


def recipe(recipe_id: str, page: Any) -> dict:
    """Ein Rezept mit Zutaten, Schritten, Zeit und Bild."""
    context = find(
        page,
        lambda n: n.get("recipe_id") == recipe_id
        and isinstance(n.get("selling_units"), list)
        and isinstance(n.get("recipe_name"), str),
    )
    if context is None:
        raise PicnicSeiteUnbekannt(f"Rezept {recipe_id} nicht auf der Seite gefunden")

    tiles: dict[str, dict] = {}
    for node in walk(page):
        if node.get("type") != "PML" or "selling-unit-tile" not in str(node.get("id")):
            continue
        units = (_recipe_context(node) or {}).get("selling_units")
        if isinstance(units, list) and len(units) == 1 and units[0].get("ingredient_id"):
            ident = units[0]["ingredient_id"]
        else:
            match = re.search(r"ingredient_id=([a-f0-9-]+)&", str(node.get("pml")))
            ident = match[1] if match else None
        if ident:
            tiles.setdefault(ident, _ingredient_tile(node))

    states: dict[str, dict] = {}
    for node in walk(page):
        if node.get("type") == "STATE_BOUNDARY" and node.get("id") == "sellableContentState":
            for item in (node.get("state") or {}).get("ingredientsState") or []:
                if isinstance(item, dict) and item.get("ingredientId"):
                    states[item["ingredientId"]] = item

    zutaten = []
    for unit in context["selling_units"]:
        ident = unit.get("ingredient_id")
        tile = tiles.get(ident, {})
        state = states.get(ident, {})
        zutaten.append(
            {
                "id": ident,
                "produkt": unit.get("selling_unit_id") or "",
                "name": tile.get("name", ""),
                "packung": tile.get("packung", ""),
                "benoetigt": tile.get("benoetigt", ""),
                "anzahl": unit.get("quantity") or 1,
                "art": state.get("ingredientType") or "CORE",
                "vorausgewaehlt": unit.get("checked", True),
                "lieferbar": state.get("isAvailable", unit.get("status", "ACTIVE") == "ACTIVE"),
            }
        )

    header = find(
        page,
        lambda n: isinstance(n.get("creator_type"), str) and isinstance(n.get("sellable_name"), str),
    ) or {}
    image = find(
        by_id(page, "selling-group-details-image"),
        lambda n: n.get("type") == "IMAGE" and isinstance((n.get("source") or {}).get("id"), str),
    )

    zeit = None
    for column in _children(_component(by_id(page, "selling-group-time-and-price-section"))):
        texts = [clean(c["markdown"]) for c in _children(column) if _is_text(c)]
        if len(texts) == 2 and (zeit := minutes(texts[0])) is not None:
            break

    heading = _children(_component(by_id(page, "selling-group-details-heading")))
    title_at = next((i for i, n in enumerate(heading) if n.get("type") == "CONTAINER"), None)
    beschreibung = ""
    if title_at is not None and len(heading) > title_at + 1:
        beschreibung = clean(heading[title_at + 1].get("markdown"))

    schritte = []
    for step in _children(_component(by_id(page, "instructions-section"))):
        texts = [c for c in _children(step) if _is_text(c)]
        if len(texts) > 1:
            step_text = clean(texts[1]["markdown"], keep_bold=True)
            schritte.append(re.sub(r"\*\*(.+?)\*\*", lambda m: f"**{m[1].strip()}**", step_text))

    hinweis = next(
        (clean(n["markdown"]) for n in walk(by_id(page, "instructions-portions-section")) if _is_text(n)), ""
    )
    schritt_portionen = re.search(r"\d+", hinweis)

    return {
        "id": recipe_id,
        "name": context["recipe_name"].strip(),
        "beschreibung": beschreibung,
        "portionen": context.get("portions") or header.get("default_portions"),
        "standard_portionen": header.get("default_portions") or context.get("portions"),
        "schritte_portionen": int(schritt_portionen[0]) if schritt_portionen else None,
        "minuten": zeit,
        "bild": image["source"]["id"] if image else None,
        "zutaten": zutaten,
        "schritte": schritte,
    }


def ingredient_text(item: dict) -> str:
    """Kurzer Zutatentext: benötigte Menge und Name, ohne Marke, Packung und Preis."""
    match = re.search(r"\(?(.+?)\s*(?:benötigt|nodig)\)?$", item["benoetigt"], re.I)
    if match:
        need = re.sub(r"(\d)\.(\d)", r"\1,\2", match[1].strip("( "))
    else:  # sonst steht dort „nach Belieben“, ein Etikett wie „Vegan“ oder nichts
        need = item["benoetigt"] if "belieben" in item["benoetigt"].lower() else ""
    return f"{need} {item['name'] or item['produkt']}".strip()


def normalize(name: str) -> str:
    """Rezeptnamen vergleichbar machen."""
    return re.sub(r"[\W_]+", " ", name.casefold()).strip()
