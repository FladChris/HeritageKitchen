import json

import pytest

from app.services.recipe_import_service import parse_recipe_page

URL = "https://example.com/kuchen"


def page(*blocks: object) -> str:
    scripts = "".join(
        f'<script type="application/ld+json">{block if isinstance(block, str) else json.dumps(block)}</script>'
        for block in blocks
    )
    return f"<html><head>{scripts}</head><body></body></html>"


def recipe(**fields: object) -> dict:
    return {"@type": "Recipe", "name": "Kuchen", "recipeIngredient": ["250 g Mehl"], **fields}


def test_recipe_in_graph_is_read_without_generic_section_heading():
    draft = parse_recipe_page(page({"@graph": [{"@type": "WebPage"}, recipe(
        name="Apfel &amp; Zimt",
        description="<p>Saftig</p>",
        prepTime="PT30M",
        cookTime="PT1H0M",
        recipeYield=["4", "4 Portionen"],
        recipeIngredient=["3 große  Äpfel", "", "0.5 Pck.&nbsp;Backpulver"],
        recipeInstructions=[{"@type": "HowToSection", "name": "Zubereitung", "itemListElement": [
            {"@type": "HowToStep", "text": "Äpfel schälen.\n \nWürfeln."},
            {"@type": "HowToStep", "name": "Backen."},
        ]}],
    )]}), URL)
    assert draft.model_dump() == {
        "title": "Apfel & Zimt",
        "summary": "Saftig",
        "preparation_time": 30,
        "cooking_time": 60,
        "servings": 4,
        "ingredients": ["3 große Äpfel", "0.5 Pck. Backpulver"],
        "steps": [
            {"heading": None, "instruction": "Äpfel schälen.\nWürfeln."},
            {"heading": None, "instruction": "Backen."},
        ],
        "source_url": URL,
    }


@pytest.mark.parametrize("instructions", [
    "1. Teig rühren.\n2. Backen.",
    "<ol><li>Teig rühren.</li><li>Backen.</li></ol>",
    ["Teig rühren.", "Backen."],
    "Schritt 1\nTeig rühren.\nSchritt 2\nBacken.",
    {"@type": "ItemList", "itemListElement": [
        {"@type": "HowToStep", "text": "Teig rühren."}, {"@type": "HowToStep", "text": "Backen."},
    ]},
])
def test_instruction_variants_become_single_steps(instructions):
    draft = parse_recipe_page(page(recipe(recipeInstructions=instructions)), URL)
    assert [step.instruction for step in draft.steps] == ["Teig rühren.", "Backen."]


def test_several_sections_keep_their_heading_on_the_first_step():
    sections = [
        {"@type": "HowToSection", "name": name, "itemListElement": [{"text": "Eins"}, {"text": "Zwei"}]}
        for name in ("Teig", "Guss")
    ]
    draft = parse_recipe_page(page(recipe(recipeInstructions=sections)), URL)
    assert [step.heading for step in draft.steps] == ["Teig", None, "Guss", None]


def test_draft_respects_form_limits_and_keeps_long_instructions():
    words = ["Rühren"] * 600
    draft = parse_recipe_page(page(recipe(
        name="x" * 200, description="y" * 600, recipeInstructions=" ".join(words),
    )), URL)
    assert len(draft.title) == 150
    assert len(draft.summary) == 500
    assert all(len(step.instruction) <= 2000 for step in draft.steps)
    assert " ".join(step.instruction for step in draft.steps).split() == words


def test_broken_blocks_and_unusable_values_do_not_hide_a_recipe():
    draft = parse_recipe_page(page("{broken", "[" * 200_000, recipe(
        name=None, prepTime="30 Minuten", cookTime="PT0M", recipeYield="nach Belieben",
    )), URL)
    assert draft.ingredients == ["250 g Mehl"]
    assert (draft.title, draft.preparation_time, draft.cooking_time, draft.servings) == (None,) * 4


@pytest.mark.parametrize("html", [
    "",
    "<p>Kein Rezept</p>",
    page({"@type": "Article", "name": "Kuchen"}),
    page({"@type": "Recipe", "name": "Nur ein Titel"}),
    page("null", "3", '{"@type": 5}'),
])
def test_pages_without_usable_recipe_are_not_recognized(html):
    assert parse_recipe_page(html, URL) is None


def test_list_items_and_markup_within_ingredients_keep_every_entry():
    draft = parse_recipe_page(page(recipe(
        recipeIngredient=["100 g Mehl<br>2 Eier", "2 EL\n  Öl"],
        recipeInstructions={"@type": "ItemList", "itemListElement": [
            {"@type": "ListItem", "position": 1, "item": {"@type": "HowToStep", "text": "Sieben."}},
        ]},
    )), URL)
    assert draft.ingredients == ["100 g Mehl", "2 Eier", "2 EL Öl"]
    assert [step.instruction for step in draft.steps] == ["Sieben."]


def test_characters_that_cannot_be_stored_are_removed():
    draft = parse_recipe_page(page(recipe(name="Ku\ud800ch\x00en 🍋")), URL)
    assert draft.title == "Kuchen 🍋"


@pytest.mark.parametrize("fields", [
    {"recipeIngredient": ["1 Ei"] * 301}, {"recipeInstructions": ["Rühren."] * 201},
])
def test_drafts_too_large_for_the_form_are_not_recognized(fields):
    assert parse_recipe_page(page(recipe(**fields)), URL) is None


@pytest.mark.parametrize("author", [
    {"@type": "Person", "name": "Oma Erna"}, ["Oma Erna"], {"@id": "#erna"},
])
def test_additions_for_search_engines_are_left_out(author):
    draft = parse_recipe_page(page({"@graph": [recipe(
        name="Kuchen von Oma Erna", author=author, description="Sehr gut. ► Portionsrechner ► Kochbuch",
    ), {"@id": "#erna", "@type": "Person", "name": "Oma Erna"}]}), URL)
    assert (draft.title, draft.summary) == ("Kuchen", None)
    assert parse_recipe_page(page(recipe(name="Kuchen von Oma Erna")), URL).title == "Kuchen von Oma Erna"


@pytest.mark.parametrize(("description", "summary"), [
    ("Kuchen - saftig, lecker - gelingt immer. {ad}", "Saftig, lecker - gelingt immer."),
    ("Torte - saftig. {ad}", "Torte - saftig."),
    ("Kuchen - {ad}", None),
    ("Kuchen - saftig. Jetzt entdecken ► Kochbuch", None),
    ("Kuchen - Über 20 Bewertungen und für gut befunden.", "Kuchen - Über 20 Bewertungen und für gut befunden."),
])
def test_only_known_advertising_is_cut_from_the_description(description, summary):
    ad = "Über 1.577 Bewertungen und für sehr gut befunden. Mit ► Portionsrechner ► Video-Tipps!"
    draft = parse_recipe_page(page(recipe(description=description.format(ad=ad))), URL)
    assert draft.summary == summary
