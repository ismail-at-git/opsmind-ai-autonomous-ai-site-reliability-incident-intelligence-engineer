"""Reads runbooks from one trusted folder and splits them into passages with exact line numbers."""

import hashlib
import re
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError

from opsmind.domain.evidence import Name

# Change this whenever splitting changes, so that the library is indexed again.
CHUNKER_VERSION = "1"
MAX_FILES = 200
MAX_FILE_BYTES = 100_000
MAX_TOKENS = 240  # the embedding model reads 256, including its own markers

HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
FENCE = re.compile(r"^\s*(```|~~~)")
LIST_ITEM = re.compile(r"^(\d+\.|[-*])\s")
# Error codes such as DB_POOL_TIMEOUT and settings such as db.pool.max_connections.
IDENTIFIER = re.compile(
    r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b|\b[a-z][a-z0-9_]+(?:\.[a-z0-9_]{2,}){1,6}\b"
)

CountTokens = Callable[[str], int]


class DocumentError(ValueError):
    """A runbook cannot be used. Nothing is indexed until it is fixed."""


class Header(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Name
    title: Annotated[str, Field(min_length=1, max_length=120)]
    version: Annotated[int, Field(ge=1)]
    owner: Name
    service: Name | None = None  # None: applies to every service
    environment: Name | None = None  # None: applies to every environment
    effective_from: AwareDatetime
    effective_to: AwareDatetime | None = None


@dataclass(frozen=True)
class Document:
    header: Header
    path: str
    lines: list[str]
    body_starts: int  # index of the first line after the header

    @property
    def content(self) -> str:
        return "\n".join(self.lines)

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.content.encode()).hexdigest()


@dataclass(frozen=True)
class Passage:
    """`text` is exactly lines `start_line` to `end_line` of the document, counted from 1."""

    heading: str
    start_line: int
    end_line: int
    text: str
    tokens: int
    truncated: bool  # longer than the model reads, so its end does not influence the search


def identifiers(text: str) -> list[str]:
    return sorted({match.lower() for match in IDENTIFIER.findall(text)})


def read_library(folder: Path) -> list[Document]:
    """Read every .md and .txt file directly in the folder. It does not follow links."""
    root = folder.resolve()
    paths = sorted(path for path in root.glob("*") if path.suffix in {".md", ".txt"})
    if not paths:
        raise DocumentError(f"no runbooks in {folder}")
    if len(paths) > MAX_FILES:
        raise DocumentError(f"more than {MAX_FILES} runbooks")
    documents = [_read(path, root) for path in paths]
    seen: set[tuple[str, int]] = set()
    for document in documents:
        key = (document.header.id, document.header.version)
        if key in seen:
            raise DocumentError(f"{document.path}: {key[0]} version {key[1]} exists twice")
        seen.add(key)
    return documents


def _read(path: Path, root: Path) -> Document:
    if path.is_symlink() or path.resolve().parent != root or not path.is_file():
        raise DocumentError(f"{path.name}: links and folders are not allowed")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise DocumentError(f"{path.name}: larger than {MAX_FILE_BYTES} bytes")
    try:
        return parse(path.name, path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        raise DocumentError(f"{path.name}: not UTF-8 text") from None


def parse(name: str, text: str) -> Document:
    lines = text.replace("\r\n", "\n").rstrip("\n").split("\n")
    if "\x00" in text or lines[0] != "---" or "---" not in lines[1:]:
        raise DocumentError(f"{name}: must be text that starts with a header between --- lines")
    end = lines.index("---", 1)
    values: dict[str, str] = {}
    for line in lines[1:end]:
        key, separator, value = line.partition(":")
        if not separator or key in values:
            raise DocumentError(f"{name}: the header line {line[:40]!r} is not valid")
        values[key.strip()] = value.strip()
    try:
        header = Header.model_validate(values)
    except ValidationError as error:
        fields = ", ".join(str(item["loc"][0]) for item in error.errors())
        raise DocumentError(f"{name}: check these header fields: {fields}") from None
    return Document(header, name, lines, end + 1)


def split(document: Document, count: CountTokens) -> list[Passage]:
    """One passage per section. A long section is divided between paragraphs or list items."""
    passages: list[Passage] = []
    for headings, start, end in _sections(document):
        heading = " > ".join(headings) or document.header.title
        budget = MAX_TOKENS - count(heading)
        for first, last in _pack(document.lines, start, end, budget, count):
            text = "\n".join(document.lines[first:last])
            tokens = count(embedded_text(heading, text))
            passages.append(
                Passage(heading, first + 1, last, text, tokens, truncated=tokens > MAX_TOKENS + 2)
            )
    return passages


def embedded_text(heading: str, text: str) -> str:
    """What the models read. The heading gives a divided section its context back."""
    return f"{heading}\n{text}"


def _sections(document: Document) -> Iterator[tuple[list[str], int, int]]:
    headings: list[tuple[int, str]] = []
    start = document.body_starts
    fenced = False
    for index in range(document.body_starts, len(document.lines)):
        line = document.lines[index]
        if FENCE.match(line):
            fenced = not fenced
        found = None if fenced else HEADING.match(line)
        if found is None:
            continue
        yield [name for _, name in headings], start, index
        level = len(found[1])
        headings = [item for item in headings if item[0] < level] + [(level, found[2])]
        start = index + 1
    yield [name for _, name in headings], start, len(document.lines)


def _pack(
    lines: Sequence[str], start: int, end: int, budget: int, count: CountTokens
) -> Iterator[tuple[int, int]]:
    """Fill each passage with whole blocks, without blank lines at its edges."""
    first: int | None = None
    last = start
    for block_start, block_end in _blocks(lines, start, end):
        if first is not None and count("\n".join(lines[first:block_end])) > budget:
            yield first, last
            first = None
        if first is None:
            first = block_start
        last = block_end
    if first is not None:
        yield first, last


def _blocks(lines: Sequence[str], start: int, end: int) -> Iterator[tuple[int, int]]:
    """Paragraphs, list items with their continuation lines, and whole code blocks."""
    begin: int | None = None
    fenced = False
    for index in range(start, end):
        line = lines[index]
        boundary = not fenced and (not line.strip() or LIST_ITEM.match(line) is not None)
        if boundary and begin is not None:
            yield begin, index
            begin = None
        if FENCE.match(line):
            fenced = not fenced
        if begin is None and line.strip():
            begin = index
    if begin is not None:
        while not lines[end - 1].strip():
            end -= 1
        yield begin, end
