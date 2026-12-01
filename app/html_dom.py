from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable, Iterable, Optional

VOID_TAGS = frozenset(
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


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)
    parent: Optional[Node] = field(default=None, repr=False)

    def attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name.lower(), default)

    def classes(self) -> set[str]:
        raw = self.attrs.get("class", "")
        return {c for c in raw.split() if c}

    def has_class(self, cls: str) -> bool:
        return cls in self.classes()

    def text(self, sep: str = " ") -> str:
        parts: list[str] = []
        self._collect_text(parts)
        return re.sub(r"\s+", " ", sep.join(parts)).strip()

    def _collect_text(self, out: list[str]) -> None:
        if self.tag in {"script", "style"}:
            return
        for child in self.children:
            if isinstance(child, str):
                stripped = child.strip()
                if stripped:
                    out.append(stripped)
            else:
                child._collect_text(out)

    def iter_elements(self) -> Iterable[Node]:
        for child in self.children:
            if isinstance(child, Node):
                yield child
                yield from child.iter_elements()

    def find_all(
        self,
        tag: Optional[str] = None,
        *,
        predicate: Optional[Callable[[Node], bool]] = None,
    ) -> list[Node]:
        tag_low = tag.lower() if tag else None
        out: list[Node] = []
        for el in self.iter_elements():
            if tag_low and el.tag != tag_low:
                continue
            if predicate and not predicate(el):
                continue
            out.append(el)
        return out

    def find(
        self,
        tag: Optional[str] = None,
        *,
        predicate: Optional[Callable[[Node], bool]] = None,
    ) -> Optional[Node]:
        tag_low = tag.lower() if tag else None
        for el in self.iter_elements():
            if tag_low and el.tag != tag_low:
                continue
            if predicate and not predicate(el):
                continue
            return el
        return None


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node(tag="document")
        self._stack: list[Node] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_low = tag.lower()
        attr_map = {k.lower(): (v if v is not None else "") for k, v in attrs if k}
        node = Node(tag=tag_low, attrs=attr_map, parent=self._stack[-1])
        self._stack[-1].children.append(node)
        if tag_low not in VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_low = tag.lower()
        attr_map = {k.lower(): (v if v is not None else "") for k, v in attrs if k}
        node = Node(tag=tag_low, attrs=attr_map, parent=self._stack[-1])
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag_low = tag.lower()
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag_low:
                del self._stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if data:
            self._stack[-1].children.append(data)


def parse_html(html: str) -> Node:
    builder = _TreeBuilder()
    builder.feed(html or "")
    builder.close()
    return builder.root
