"""Prüft den Parser an einer nachgebauten Picnic-Seite (keine echten Daten)."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "parser_picnic", Path(__file__).parents[1] / "custom_components/picnic_rezepte/parser.py"
)
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)
S = p.SCHEMA + "jsonschema/1-0-0"
RID = "0123456789abcdef01234567"


def text(markdown, kind=None):
    return {"type": "RICH_TEXT", "markdown": markdown, **({"textType": kind} if kind else {})}


def stack(*kids):
    return {"type": "STACK", "children": list(kids)}


def ingredient(ident, product, name, pack, need):
    unit = {"ingredient_id": ident, "selling_unit_id": product, "quantity": 2, "status": "ACTIVE"}
    return {
        "type": "PML",
        "id": f"selling-unit-tile-{ident}",
        "analytics": {"contexts": [{"schema": S, "data": {"recipe_id": RID, "selling_units": [unit]}}]},
        "pml": {"component": stack(stack(stack(text(name, "SUBTITLE1"), text("Marke")), stack(text(pack), text(need))))},
    }


def block(ident, *kids):
    return {"id": ident, "type": "PML", "pml": {"component": stack(*kids)}}


PAGE = {
    "body": [
        {"analytics": {"contexts": [{"schema": S, "data": {
            "recipe_id": RID, "recipe_name": "Nudeln mit Brokkoli", "portions": 4,
            "selling_units": [
                {"ingredient_id": "a-1", "selling_unit_id": "s1", "quantity": 2, "status": "ACTIVE"},
                {"ingredient_id": "a-2", "selling_unit_id": "s2", "quantity": 1, "status": "ACTIVE", "checked": False},
            ]}}]}},
        {"creator_type": "PIM", "sellable_name": "Nudeln mit Brokkoli", "default_portions": 4, "is_saved": True},
        {"id": "selling-group-details-image", "child": {"type": "IMAGE", "source": {"id": "recipes/abc"}}},
        block("selling-group-details-heading", {"type": "CONTAINER"}, text("#(#333333)Schnell gemacht.#(#333333)")),
        block("selling-group-time-and-price-section", stack(text("20 min"), text("Gesamt"))),
        ingredient("a-1", "s1", "#(#333333)Mie Nudeln#(#333333)", "250 g", "(300 g benötigt)"),
        ingredient("a-2", "s2", "Salz", "500 g", "nach Belieben"),
        {"type": "STATE_BOUNDARY", "id": "sellableContentState", "state": {"ingredientsState": [
            {"ingredientId": "a-2", "ingredientType": "CUPBOARD", "isAvailable": True}]}},
        block("instructions-section", stack(text("Schritt 1"), text("**300 g Nudeln** mit ** 1 EL Salz** kochen."))),
    ]
}


def test_recipe():
    r = p.recipe(RID, PAGE)
    assert (r["name"], r["portionen"], r["minuten"], r["bild"]) == ("Nudeln mit Brokkoli", 4, 20, "recipes/abc")
    assert r["beschreibung"] == "Schnell gemacht."
    assert r["schritte"] == ["**300 g Nudeln** mit **1 EL Salz** kochen."]
    assert [p.ingredient_text(z) for z in r["zutaten"]] == ["300 g Mie Nudeln", "nach Belieben Salz"]
    assert [z["art"] for z in r["zutaten"]] == ["CORE", "CUPBOARD"]
    assert [z["vorausgewaehlt"] for z in r["zutaten"]] == [True, False]


def test_saved():
    tile = {"type": "PML", "analytics": {"contexts": [{"schema": S, "data": {"recipe_id": RID}}]},
            "pml": stack(text("Neu"), text("Nudeln", "SUBTITLE1"))}
    assert p.saved_recipes([tile, tile]) == [{"id": RID, "name": "Nudeln"}]


def test_small():
    assert p.minutes("1 h 10 min") == 70 and p.minutes("15 + 25 min") == 40 and p.minutes("x") is None
    assert p.normalize("Käse-Rösti  mit Salat!") == p.normalize("käse rösti mit salat")


def test_ingredient_text():
    z = {"name": "Petersilie", "produkt": "s1", "packung": "40g", "anzahl": 1}
    for need, text_ in (("(0.63 Bund benötigt)", "0,63 Bund Petersilie"), ("Vegan", "Petersilie"), ("", "Petersilie")):
        assert p.ingredient_text({**z, "benoetigt": need}) == text_
