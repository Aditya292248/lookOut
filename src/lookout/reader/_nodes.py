"""A read-only view of schema.org data that remembers where every value came from.

JSON-LD blocks and microdata items are both turned into the same JSON shape, so one set
of selection rules serves both. Every value is paired with a `Loc`, which renders as an
evidence reference: the block (`ld+json[2]` is the third JSON-LD script on the page,
`microdata[0]` the first top-level microdata item) and a JSON Pointer (RFC 6901) into it.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal

from lookout.reader.models import Method

type Json = bool | int | Decimal | str | list[Json] | dict[str, Json] | None
type Scalar = bool | int | Decimal | str

_KEY_PREFIXES = ("", "schema:", "https://schema.org/", "http://schema.org/")
_MAX_DEPTH = 64


def type_name(raw: str) -> str:
    """`https://schema.org/Product`, `schema:Product` and `Product` all give `Product`."""
    raw = raw.strip()
    for sep in ("/", "#", ":"):
        raw = raw.rsplit(sep, 1)[-1]
    return raw


@dataclass(frozen=True, slots=True)
class Loc:
    method: Method
    block: int
    path: tuple[str | int, ...] = ()

    def child(self, key: str | int) -> "Loc":
        return Loc(self.method, self.block, (*self.path, key))

    @property
    def ref(self) -> str:
        prefix = "ld+json" if self.method == "json_ld" else "microdata"
        pointer = "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in self.path)
        return f"{prefix}[{self.block}]#{pointer}"


class Graph:
    """Resolves `{"@id": ...}` references across every block of one method."""

    def __init__(self) -> None:
        self._ids: dict[str, Node] = {}

    def index(self, value: Json, loc: Loc, depth: int = 0) -> None:
        if depth > _MAX_DEPTH:
            return
        if isinstance(value, list):
            for i, item in enumerate(value):
                self.index(item, loc.child(i), depth + 1)
        elif isinstance(value, dict):
            node_id = value.get("@id")
            if isinstance(node_id, str) and not _is_reference(value):
                self._ids.setdefault(node_id, Node(value, loc, self))
            for key, item in value.items():
                self.index(item, loc.child(key), depth + 1)

    def node(self, value: dict[str, Json], loc: Loc) -> "Node":
        if _is_reference(value):
            node_id = value["@id"]
            if isinstance(node_id, str) and node_id in self._ids:
                return self._ids[node_id]
        return Node(value, loc, self)


def _is_reference(value: dict[str, Json]) -> bool:
    return "@id" in value and set(value) <= {"@id", "@type"}


@dataclass(frozen=True, slots=True, eq=False)
class Node:
    data: dict[str, Json]
    loc: Loc
    graph: Graph = field(repr=False)

    @property
    def types(self) -> frozenset[str]:
        raw = self.data.get("@type")
        items = raw if isinstance(raw, list) else [raw]
        return frozenset(type_name(t) for t in items if isinstance(t, str))

    def is_a(self, names: frozenset[str]) -> bool:
        return not self.types.isdisjoint(names)

    def _key(self, key: str) -> str | None:
        for prefix in _KEY_PREFIXES:
            if prefix + key in self.data:
                return prefix + key
        return None

    def has(self, key: str) -> bool:
        return any(v is not None for v, _ in self.values(key))

    def values(self, key: str) -> list[tuple[Json, Loc]]:
        """Every value of a property; a JSON array gives one entry per element."""
        actual = self._key(key)
        if actual is None:
            return []
        raw = self.data[actual]
        loc = self.loc.child(actual)
        if isinstance(raw, list):
            return [(v, loc.child(i)) for i, v in enumerate(raw)]
        return [(raw, loc)]

    def nodes(self, key: str) -> list["Node"]:
        return [self.graph.node(v, loc) for v, loc in self.values(key) if isinstance(v, dict)]

    def scalars(self, key: str) -> Iterator[tuple[Scalar, Loc]]:
        for value, loc in self.values(key):
            if isinstance(value, dict) and "@value" in value:
                inner = value["@value"]
                if isinstance(inner, bool | int | Decimal | str):
                    yield inner, loc.child("@value")
            elif isinstance(value, bool | int | Decimal | str):
                yield value, loc

    def scalar(self, key: str) -> tuple[Scalar, Loc] | None:
        return next(self.scalars(key), None)

    def text(self, key: str) -> tuple[str, Loc] | None:
        """The first non-empty string (or number, as text) of a property."""
        for value, loc in self.scalars(key):
            if isinstance(value, bool):
                continue
            text = " ".join(str(value).split())
            if text:
                return text, loc
        return None

    def name(self, key: str) -> tuple[str, Loc] | None:
        """A property that is either a plain name or a thing with a `name` (brand, seller)."""
        found = self.text(key)
        if found is not None:
            return found
        for node in self.nodes(key):
            found = node.text("name")
            if found is not None:
                return found
        return None
