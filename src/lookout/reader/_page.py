"""Pull embedded structured data and a few page facts out of HTML.

The parser is selectolax (Lexbor): a small, typed binding to a spec-compliant C HTML
parser, fast on multi-megabyte retail pages and with no transitive dependencies.
"""

import json
import re
from dataclasses import dataclass
from decimal import Decimal

from selectolax.lexbor import LexborHTMLParser, LexborNode

from lookout.reader._nodes import Json

_MAX_MICRODATA_DEPTH = 32
_WRAPPERS = re.compile(r"^\s*(?://\s*)?(?:<!--|<!\[CDATA\[)|(?://\s*)?(?:-->|\]\]>)\s*$")
_URL_TAGS = {"a": "href", "area": "href", "link": "href"}
_SRC_TAGS = frozenset({"audio", "embed", "iframe", "img", "source", "track", "video"})


@dataclass(frozen=True, slots=True)
class Page:
    json_ld: tuple[tuple[int, Json], ...]
    """Parsed JSON-LD blocks with their index among all ld+json scripts on the page."""
    malformed_json_ld: tuple[int, ...]
    microdata: tuple[dict[str, Json], ...]
    """Top-level microdata items, converted to JSON-LD-like objects."""
    canonical_url: str | None
    og_url: str | None
    site_name: str | None


def parse_page(html: str) -> Page:
    tree = LexborHTMLParser(html)
    root = tree.root
    if root is None:
        return Page((), (), (), None, None, None)

    blocks: list[tuple[int, Json]] = []
    malformed: list[int] = []
    scripts = [
        s
        for s in root.css("script[type]")
        if (s.attributes.get("type") or "").split(";")[0].strip().lower() == "application/ld+json"
    ]
    for index, script in enumerate(scripts):
        value = _load_json(script.text(deep=True))
        if value is None:
            malformed.append(index)
        else:
            blocks.append((index, value))

    items = tuple(
        _item(node, 0) for node in root.css("[itemscope]") if "itemprop" not in node.attributes
    )

    canonical = next(
        (
            link.attributes.get("href")
            for link in root.css("link[rel][href]")
            if "canonical" in (link.attributes.get("rel") or "").lower().split()
        ),
        None,
    )
    return Page(
        json_ld=tuple(blocks),
        malformed_json_ld=tuple(malformed),
        microdata=items,
        canonical_url=canonical,
        og_url=_meta(root, "og:url"),
        site_name=_meta(root, "og:site_name"),
    )


def _load_json(text: str) -> Json:
    """Parse a JSON-LD block. Floats become Decimal; NaN and Infinity are rejected."""
    text = _WRAPPERS.sub("", text).strip()
    if not text:
        return None
    try:
        return json.loads(text, strict=False, parse_float=Decimal, parse_constant=_reject)
    except ValueError:
        return None


def _reject(constant: str) -> Json:
    raise ValueError(f"non-finite number {constant}")


def _meta(root: LexborNode, prop: str) -> str | None:
    for node in root.css("meta[content]"):
        attrs = node.attributes
        if attrs.get("property") == prop or attrs.get("name") == prop:
            content = (attrs.get("content") or "").strip()
            if content:
                return content
    return None


def _item(node: LexborNode, depth: int) -> dict[str, Json]:
    """Convert one microdata item. A property with one value is a scalar, else a list."""
    data: dict[str, Json] = {}
    attrs = node.attributes
    itemtype = (attrs.get("itemtype") or "").split()
    if itemtype:
        data["@type"] = itemtype[0] if len(itemtype) == 1 else list[Json](itemtype)
    itemid = (attrs.get("itemid") or "").strip()
    if itemid:
        data["@id"] = itemid
    props: dict[str, list[Json]] = {}
    if depth < _MAX_MICRODATA_DEPTH:
        _collect(node, props, depth)
    for name, values in props.items():
        data[name] = values[0] if len(values) == 1 else values
    return data


def _collect(node: LexborNode, props: dict[str, list[Json]], depth: int) -> None:
    child = node.child
    while child is not None:
        if child.is_element_node:
            attrs = child.attributes
            names = (attrs.get("itemprop") or "").split()
            scope = "itemscope" in attrs
            if names:
                value = _item(child, depth + 1) if scope else _value(child)
                for name in names:
                    props.setdefault(name, []).append(value)
            if not scope:
                _collect(child, props, depth)
        child = child.next


def _value(node: LexborNode) -> Json:
    attrs = node.attributes
    tag = (node.tag or "").lower()
    # `content` is not in the microdata spec for most elements, but pages use it widely
    # (and search engines honor it) to give a machine-readable price next to display text.
    if attrs.get("content") is not None:
        return attrs.get("content")
    attr = _URL_TAGS.get(tag) or ("src" if tag in _SRC_TAGS else None)
    attr = attr or {"object": "data", "data": "value", "meter": "value"}.get(tag)
    if tag == "time" and attrs.get("datetime") is not None:
        attr = "datetime"
    if attr is not None and attrs.get(attr) is not None:
        return attrs.get(attr)
    return " ".join(node.text(deep=True).split())
