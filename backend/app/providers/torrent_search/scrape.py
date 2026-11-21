"""Readers for indexers that answer with markup instead of JSON.

Two of the indexers have no API: Nyaa publishes an RSS feed, and 1337x publishes
only its own search pages. Both therefore arrive as untrusted markup.

Everything here is `str` in, data out, with no I/O, so the awkward parts stay
testable on fixtures. `html.parser` does the tokenising, deliberately, even for
the RSS: it is in the standard library, it never resolves or expands entity
declarations -- so a hostile feed cannot mount an entity-expansion attack through
it -- and it treats unclosed markup as tag soup rather than raising, which is what
a truncated page needs. A real XML parser would buy stricter feed validation at
the cost of both of those properties.

Nothing here trusts a number, a unit, or a tag's presence; a record that does not
parse is dropped, never guessed at.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html.parser import HTMLParser

# Tags with no end tag, which must not be counted when tracking nesting depth.
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

# Both indexers write sizes the same way a torrent client does -- powers of 1024 --
# whether they spell the unit "GiB" (Nyaa) or "GB" (1337x).
_SIZE_UNITS = {
    "b": 1,
    "kb": 1024,
    "kib": 1024,
    "mb": 1024**2,
    "mib": 1024**2,
    "gb": 1024**3,
    "gib": 1024**3,
    "tb": 1024**4,
    "tib": 1024**4,
}
# The lookbehind stops a leading sign or a cut-off digit being skipped over: without
# it, "-4 GB" matches the "4 GB" inside it and a negative size reads as a positive one.
_SIZE_RE = re.compile(r"(?<![-+.0-9])([0-9][0-9,]*(?:\.[0-9]+)?)\s*([kmgt]?i?b)\b", re.IGNORECASE)

_MAGNET_HASH_RE = re.compile(r"urn:btih:([0-9a-f]{40})", re.IGNORECASE)
# A fallback for a page that labels the hash instead of linking a magnet.
_LABELLED_HASH_RE = re.compile(r"infohash.{0,80}?\b([0-9a-f]{40})\b", re.IGNORECASE | re.DOTALL)


def parse_size(text: str | None) -> int | None:
    """ "9.1 GiB" or "1.4 GB" as bytes, or None when there is no size to read."""
    if not text:
        return None
    match = _SIZE_RE.search(text)
    if match is None:
        return None
    try:
        amount = float(match.group(1).replace(",", ""))
    except ValueError:  # pragma: no cover - the pattern admits only valid numbers
        return None
    unit = _SIZE_UNITS.get(match.group(2).lower())
    if unit is None or amount <= 0:
        return None
    return int(amount * unit)


def parse_count(text: str | None) -> int | None:
    """A seeder or leecher count, or None when it is missing or not a number."""
    if not text:
        return None
    digits = text.replace(",", "").strip()
    return int(digits) if digits.isdigit() else None


def find_info_hash(markup: str) -> str | None:
    """The one info hash a torrent's own page advertises, lowercased."""
    match = _MAGNET_HASH_RE.search(markup) or _LABELLED_HASH_RE.search(markup)
    return match.group(1).lower() if match else None


class _FeedReader(HTMLParser):
    """Collects the wanted child tags of each `item_tag` element."""

    def __init__(self, item_tag: str, fields: frozenset[str]) -> None:
        super().__init__(convert_charrefs=True)
        self._item_tag = item_tag
        self._fields = fields
        self._item: dict[str, str] | None = None
        self._field: str | None = None
        self._buffer: list[str] = []
        self.items: list[dict[str, str]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == self._item_tag:
            self._item, self._field = {}, None
            return
        if self._item is not None and tag in self._fields:
            self._field, self._buffer = tag, []

    def handle_endtag(self, tag: str) -> None:
        if tag == self._item_tag:
            # An item without its closing tag is a truncated page: drop it.
            if self._item:
                self.items.append(self._item)
            self._item, self._field = None, None
        elif self._field == tag and self._item is not None:
            self._item[tag] = "".join(self._buffer).strip()
            self._field = None

    def handle_data(self, data: str) -> None:
        if self._field is not None:
            self._buffer.append(data)


def read_feed_items(markup: str, item_tag: str, fields: frozenset[str]) -> list[dict[str, str]]:
    """Each `item_tag` element in a flat feed, as its wanted fields.

    `item_tag` and `fields` must be lowercase, namespace prefix included, because
    `html.parser` lowercases every tag name it reads: `<nyaa:infoHash>` arrives as
    `nyaa:infohash`. Fields absent from an element are absent from its dict, so a
    caller always has to decide what a missing field means.
    """
    reader = _FeedReader(item_tag, fields)
    reader.feed(markup)
    reader.close()
    return reader.items


@dataclass(frozen=True, slots=True)
class ResultRow:
    """One row of a search-results table, before its info hash is known."""

    path: str
    name: str
    size_text: str
    seeders: int
    leechers: int


class _TableReader(HTMLParser):
    """Reads result rows out of a search page.

    Cells are keyed by every token in their `class`, not by column position, so
    the reader survives a column being added, removed, or reordered. Only text
    sitting directly in a cell counts: the size cell carries a nested span, and
    counting that too would run the two numbers together.
    """

    def __init__(self, link_prefix: str) -> None:
        super().__init__(convert_charrefs=True)
        self._link_prefix = link_prefix
        self._row_open = False
        self._path = ""
        self._name: list[str] = []
        self._in_name = False
        self._cells: dict[str, str] = {}
        self._cell_classes: list[str] = []
        self._cell_text: list[str] = []
        self._depth = 0
        self.rows: list[ResultRow] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._start_row()
            return
        if not self._row_open:
            return
        if tag in {"td", "th"}:
            self._close_cell()
            attributes = dict(attrs)
            self._cell_classes = (attributes.get("class") or "").split()
            self._cell_text, self._depth = [], 0
            return
        if tag == "a" and not self._path:
            href = dict(attrs).get("href") or ""
            if href.startswith(self._link_prefix):
                self._path, self._name, self._in_name = href, [], True
        if tag not in _VOID_TAGS and self._cell_classes:
            self._depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "tr":
            self._close_cell()
            self._emit_row()
            return
        if not self._row_open:
            return
        if tag in {"td", "th"}:
            self._close_cell()
            return
        if tag == "a":
            self._in_name = False
        if tag not in _VOID_TAGS and self._cell_classes and self._depth:
            self._depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._row_open:
            return
        if self._in_name:
            self._name.append(data)
        if self._cell_classes and self._depth == 0:
            self._cell_text.append(data)

    def _start_row(self) -> None:
        # A nested table resets the row rather than merging two rows together.
        self._reset_row()
        self._row_open = True

    def _reset_row(self) -> None:
        self._path, self._name, self._in_name = "", [], False
        self._cells, self._cell_classes, self._cell_text = {}, [], []
        self._depth = 0

    def _close_cell(self) -> None:
        if not self._cell_classes:
            return
        text = "".join(self._cell_text).strip()
        for token in self._cell_classes:
            self._cells.setdefault(token, text)
        self._cell_classes, self._cell_text = [], []
        self._depth = 0

    def _emit_row(self) -> None:
        name = "".join(self._name).strip()
        seeders = parse_count(self._cells.get("seeds"))
        leechers = parse_count(self._cells.get("leeches"))
        size = self._cells.get("size", "")
        if self._path and name and seeders is not None and leechers is not None:
            self.rows.append(
                ResultRow(
                    path=self._path,
                    name=name,
                    size_text=size,
                    seeders=seeders,
                    leechers=leechers,
                )
            )
        self._row_open = False
        self._reset_row()


def read_result_rows(markup: str, link_prefix: str) -> list[ResultRow]:
    """Every table row that links to a torrent under `link_prefix` and counts peers.

    A row missing its link, its name, or either peer count is dropped: those are
    the table's headers, its promotional rows, and anything the page changed
    shape on. Returning fewer rows beats inventing a number for one.
    """
    reader = _TableReader(link_prefix)
    reader.feed(markup)
    reader.close()
    return reader.rows
