import json
import re
from collections.abc import Iterator
from html import unescape
from html.parser import HTMLParser
from textwrap import wrap
from typing import Any
from urllib.parse import urldefrag

from fastapi import HTTPException, status

from app.api.schemas.recipe_import_schema import RecipeImportResponse, RecipeImportStep
from app.services.public_page_service import (
    InvalidPageAddress,
    PageUnavailable,
    fetch_public_page,
)

# Limits of the recipe form, so that an unchanged draft can be saved.
MAX_TITLE_LENGTH = 150
MAX_SUMMARY_LENGTH = 500
MAX_HEADING_LENGTH = 100
MAX_INSTRUCTION_LENGTH = 2000
MAX_MINUTES = 14 * 24 * 60
MAX_SERVINGS = 1000
# More entries than any real recipe has would only freeze the form.
MAX_INGREDIENTS = 300
MAX_STEPS = 200


class _JsonLdParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[str] = []
        self._active = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        kind = (dict(attrs).get("type") or "").split(";")[0].strip().lower()
        self._active = tag == "script" and kind == "application/ld+json"
        if self._active:
            self.blocks.append("")

    def handle_endtag(self, tag: str) -> None:
        self._active = False

    def handle_data(self, data: str) -> None:
        if self._active:
            self.blocks[-1] += data


def _has_type(node: Any, name: str) -> bool:
    if not isinstance(node, dict):
        return False
    return any(
        isinstance(kind, str) and re.split(r"[/#:]", kind)[-1] == name
        for kind in _as_list(node.get("@type"))
    )


def _as_list(value: Any) -> list:
    if isinstance(value, list):
        return value
    return [] if value is None else [value]


def _list_items(node: dict) -> list:
    return [
        item["item"] if _has_type(item, "ListItem") and "item" in item else item
        for item in _as_list(node.get("itemListElement"))
    ]


def _find_recipes(node: Any) -> Iterator[dict]:
    if isinstance(node, list):
        for item in node:
            yield from _find_recipes(item)
    elif isinstance(node, dict):
        if _has_type(node, "Recipe"):
            yield node
        for value in node.values():
            yield from _find_recipes(value)


def _lines(value: Any) -> list[str]:
    if isinstance(value, int | float) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return []
    # Lone surrogates and NUL are valid in JSON but cannot be sent or stored.
    value = re.sub(r"[\x00\ud800-\udfff]", "", unescape(value))
    text = re.sub(r"<(?:br|/p|/li|/div|/h[1-6])\b[^<>]*>", "\n", value, flags=re.IGNORECASE)
    text = re.sub(r"</?[a-z][^<>]*>", "", text, flags=re.IGNORECASE)
    return [line for raw in text.splitlines() if (line := " ".join(raw.split()))]


def _text(value: Any, max_length: int) -> str | None:
    text = " ".join(_lines(value))
    if len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"
    return text or None


def _find_name(node: Any, node_id: str) -> Any:
    if isinstance(node, dict) and node.get("@id") == node_id and node.get("name"):
        return node["name"]
    children = node if isinstance(node, list) else node.values() if isinstance(node, dict) else ()
    return next((name for child in children if (name := _find_name(child, node_id))), None)


def _title(recipe: dict, data: Any) -> str | None:
    title = " ".join(_lines(recipe.get("name")))
    for author in _as_list(recipe.get("author")):
        if isinstance(author, dict):
            # The author may only be a reference to another entry of the page.
            author_id = author.get("@id")
            author = author.get("name") or (author_id and _find_name(data, author_id))
        name = " ".join(_lines(author))
        # Some pages append the author to the name for search engines.
        if name:
            title = title.removesuffix(f" von {name}")
    return _text(title, MAX_TITLE_LENGTH)


def _summary(value: Any, title: str | None) -> str | None:
    text = " ".join(_lines(value))
    # These arrows mark advertising for search results around the description.
    if "►" in text:
        text = re.sub(r"(?:^| )Über [0-9.]+ Bewertung(?:en)? und für [^.►]+ befunden[.] Mit ►.*$", "", text)
        text = text.removeprefix(f"{title} -").strip()
        text = text[:1].upper() + text[1:]
    # Unknown advertising cannot be separated reliably.
    return None if "►" in text else _text(text, MAX_SUMMARY_LENGTH)


def _minutes(value: Any) -> int | None:
    match = re.fullmatch(
        r"P(?:(\d{1,4})D)?(?:T(?:(\d{1,4})H)?(?:(\d{1,5})M)?(?:\d{1,6}(?:\.\d+)?S)?)?",
        value.strip().upper() if isinstance(value, str) else "",
        flags=re.ASCII,
    )
    if match is None:
        return None
    days, hours, minutes = (int(part or 0) for part in match.groups())
    total = days * 24 * 60 + hours * 60 + minutes
    return total if 0 < total <= MAX_MINUTES else None


def _servings(value: Any) -> int | None:
    for item in _as_list(value):
        match = re.search(r"\d+", " ".join(_lines(item))[:100], flags=re.ASCII)
        if match and 1 <= int(match.group()) <= MAX_SERVINGS:
            return int(match.group())
    return None


def _instructions(node: Any) -> list[str]:
    if isinstance(node, str):
        # Plain text may hold several steps, one per line and often numbered.
        numbered = (
            re.sub(r"^(?:(?:Schritt|Step)\s+\d+\s*[.:)]?|\d+[.)])(?:\s+|$)", "", line, flags=re.IGNORECASE)
            for line in _lines(node)
        )
        return [line for line in numbered if line]
    if not isinstance(node, dict):
        return []
    if text := "\n".join(_lines(node.get("text"))):
        return [text]
    nested = [
        text for item in _list_items(node) for text in _instructions(item)
    ]
    name = "\n".join(_lines(node.get("name")))
    return nested or ([name] if name else [])


def _steps(value: Any) -> list[RecipeImportStep]:
    items: list = []
    for item in _as_list(value):
        # Some pages wrap all steps in an ItemList.
        items.extend(_list_items(item) if _has_type(item, "ItemList") else [item])
    steps: list[RecipeImportStep] = []
    for item in items:
        heading = None
        children = [item]
        if _has_type(item, "HowToSection"):
            children = _list_items(item) or [item.get("text")]
            # The name of an only section just says that these are the instructions.
            if len(items) > 1:
                heading = _text(item.get("name"), MAX_HEADING_LENGTH)
        for instruction in (text for child in children for text in _instructions(child)):
            too_long = len(instruction) > MAX_INSTRUCTION_LENGTH
            for part in wrap(instruction, MAX_INSTRUCTION_LENGTH) if too_long else [instruction]:
                steps.append(RecipeImportStep(heading=heading, instruction=part))
                heading = None
    return steps


def _ingredients(recipe: dict) -> list[str]:
    value = recipe.get("recipeIngredient") or recipe.get("ingredients")
    if isinstance(value, str):
        return _lines(value)
    # Only markup separates ingredients within an entry; plain line breaks are formatting.
    return [
        line
        for item in _as_list(value)
        for line in _lines(" ".join(item.split()) if isinstance(item, str) else item)
    ]


def parse_recipe_page(page: str, source_url: str) -> RecipeImportResponse | None:
    parser = _JsonLdParser()
    parser.feed(page)
    parser.close()
    for block in parser.blocks:
        try:
            data = json.loads(block, strict=False)
            for recipe in _find_recipes(data):
                ingredients = _ingredients(recipe)
                steps = _steps(recipe.get("recipeInstructions"))
                if len(ingredients) > MAX_INGREDIENTS or len(steps) > MAX_STEPS:
                    continue
                if ingredients or steps:
                    title = _title(recipe, data)
                    return RecipeImportResponse(
                        title=title,
                        summary=_summary(recipe.get("description"), title),
                        preparation_time=_minutes(recipe.get("prepTime")),
                        cooking_time=_minutes(recipe.get("cookTime")),
                        servings=_servings(recipe.get("recipeYield")),
                        ingredients=ingredients,
                        steps=steps,
                        source_url=source_url,
                    )
        except (ValueError, RecursionError):
            continue
    return None


def import_recipe(url: str) -> RecipeImportResponse:
    try:
        url = urldefrag(url).url
        page = fetch_public_page(url)
    except (InvalidPageAddress, ValueError) as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid recipe address."
        ) from exc
    except PageUnavailable as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Recipe page could not be accessed."
        ) from exc
    recipe = parse_recipe_page(page, url)
    if recipe is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "No recipe found on this page."
        )
    return recipe
