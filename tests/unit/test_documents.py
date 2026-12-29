from pathlib import Path

import pytest

from opsmind.retrieval.documents import (
    MAX_TOKENS,
    DocumentError,
    identifiers,
    parse,
    read_library,
    split,
)
from opsmind.retrieval.search import fuse

RUNBOOKS = Path("fixtures/runbooks")
HEADER = (
    "---\nid: demo\ntitle: Demo\nversion: 1\nowner: platform\n"
    "effective_from: 2026-01-01T00:00:00Z\n---\n"
)


def words(text: str) -> int:
    return len(text.split())


def test_passages_are_exact_lines_of_the_file() -> None:
    for document in read_library(RUNBOOKS):
        raw = (RUNBOOKS / document.path).read_text(encoding="utf-8").splitlines()
        for passage in split(document, words):
            assert "\n".join(raw[passage.start_line - 1 : passage.end_line]) == passage.text
            assert passage.text.strip() == passage.text


def test_warnings_and_steps_stay_in_one_passage() -> None:
    document = next(d for d in read_library(RUNBOOKS) if d.path.endswith("connections.v2.md"))
    passage = next(p for p in split(document, words) if "Restore" in p.heading)

    assert passage.heading == "Checkout database connections > Restore a previous setting"
    for part in ("Prerequisites:", "Warning:", "1. Record", "4. Continue"):
        assert part in passage.text


def test_long_sections_are_divided_between_steps() -> None:
    steps = "\n".join(f"{n}. " + "word " * 60 for n in range(1, 11))
    passages = split(parse("a.md", f"{HEADER}# Long\n\n{steps}"), words)

    assert len(passages) > 2
    assert all(p.tokens <= MAX_TOKENS and p.text[0].isdigit() for p in passages)
    assert not any(p.truncated for p in passages)
    assert [n for p in passages for n in range(p.start_line, p.end_line + 1)] == list(range(10, 20))


def test_text_longer_than_the_model_reads_is_flagged() -> None:
    (passage,) = split(parse("a.md", HEADER + "word " * 400), words)

    assert passage.truncated


def test_a_heading_inside_a_code_block_is_not_a_heading() -> None:
    (passage,) = split(parse("a.md", f"{HEADER}# Real\n\n```\n# not a heading\n\nx\n```"), words)

    assert passage.heading == "Real"
    assert passage.text.startswith("```")
    assert passage.text.endswith("```")


@pytest.mark.parametrize(
    "text",
    [
        "no header",
        HEADER.replace("version: 1", "version: x"),
        HEADER.replace("id:", "extra: 1\nid:"),
    ],
)
def test_bad_headers_are_refused(text: str) -> None:
    with pytest.raises(DocumentError, match=r"a\.md"):
        parse("a.md", text)


def test_only_small_plain_files_in_the_folder_are_read(tmp_path: Path) -> None:
    with pytest.raises(DocumentError, match="no runbooks"):
        read_library(tmp_path)
    (tmp_path / "big.md").write_text(HEADER + "x" * 200_000, encoding="utf-8")
    with pytest.raises(DocumentError, match="larger"):
        read_library(tmp_path)


def test_links_out_of_the_folder_are_refused(tmp_path: Path) -> None:
    folder = tmp_path / "library"
    folder.mkdir()
    (tmp_path / "secret.md").write_text(HEADER, encoding="utf-8")
    try:
        (folder / "a.md").symlink_to(tmp_path / "secret.md")
    except OSError:
        pytest.skip("Windows does not let this account create links; the container run covers it")
    with pytest.raises(DocumentError, match="links"):
        read_library(folder)


def test_identifiers() -> None:
    text = "DB_POOL_TIMEOUT after db.pool.max_connections changed, e.g. in SQL. See API docs."
    assert identifiers(text) == ["db.pool.max_connections", "db_pool_timeout"]


def test_fusion_prefers_agreement_and_is_stable() -> None:
    from uuid import UUID

    a, b, c = (UUID(int=n) for n in (1, 2, 3))
    assert fuse([a, b], [b, c]) == [b, a, c]
    assert fuse([b], [a]) == [a, b]  # equal scores are ordered by ID


def test_runbooks_do_not_name_the_datasets() -> None:
    for path in RUNBOOKS.iterdir():
        text = path.read_text(encoding="utf-8")
        for word in ("SIM-", "chg-", "cfg-58", "cat-5.4.0", "ord-3.2.0", "root cause"):
            assert word not in text
