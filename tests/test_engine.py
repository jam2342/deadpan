import ast

import pytest

from conftest import fixed, source
from straightface.config import Config
from straightface.core import Edit, SourceFile
from straightface.engine import Region, UnsafeFix, _pick, _verify, check, fix


def test_fixture_matches_golden_output(fixtures):
    before = (fixtures / "sloppy.py").read_text(encoding="utf-8")
    expected = (fixtures / "sloppy.expected.py").read_text(encoding="utf-8")
    src = SourceFile("sloppy.py", before, Config())
    out = fix(src, lambda t: SourceFile("sloppy.py", t, Config()))
    assert out.text == expected


def test_fix_is_idempotent(fixtures):
    once = (fixtures / "sloppy.expected.py").read_text(encoding="utf-8")
    assert fixed(once) == once


def test_comment_fixes_never_change_the_ast(fixtures):
    before = (fixtures / "sloppy.py").read_text(encoding="utf-8")
    src = SourceFile("sloppy.py", before, Config())
    out = fix(src, lambda t: SourceFile("sloppy.py", t, Config()))
    old_body = ast.parse(before).body
    new_body = ast.parse(out.text).body
    # The only statements that may go are the trailing example-usage block.
    assert [ast.dump(s) for s in new_body] == [ast.dump(s) for s in old_body[: len(new_body)]]


def test_verify_rejects_an_edit_that_changes_code():
    src = source("x = 1  # set x\n")
    bad = Edit(0, 5, "x = 2")
    with pytest.raises(UnsafeFix):
        _verify(src.tree, "x = 2  # set x\n", [bad], "mod.py")


def test_verify_rejects_broken_syntax():
    src = source("if x:\n    # only comment\n    pass\n")
    with pytest.raises(UnsafeFix):
        _verify(src.tree, "if x:\n", [Edit(6, 30)], "mod.py")


def test_overlapping_edits_keep_the_wider_one():
    assert _pick([Edit(10, 20), Edit(0, 50), Edit(60, 70)]) == [Edit(0, 50), Edit(60, 70)]


def test_select_and_ignore():
    code = "# Initialize the counter\ncounter = 0\nprocessed_list = []\n"
    assert [f.code for f in check(source(code, ignore={"SF4"}))] == ["SF102"]
    assert [f.code for f in check(source(code, select={"SF401"}))] == ["SF401"]


def test_syntax_error_is_reported_not_crashed():
    with pytest.raises(SyntaxError):
        source("def broken(:\n").tree


def test_region_follows_deleted_lines():
    src = source("a = 1\nb = 2\nc = 3\nd = 4\n")
    region = Region.from_lines(src, {3, 4})  # "c = 3\nd = 4\n" -> chars 12..24
    assert region.ranges == [(12, 24)]
    # Deleting line 1 (6 chars) moves the region up by 6.
    assert region.shifted([Edit(0, 6)]).ranges == [(6, 18)]
    # An edit inside the region shrinks it.
    assert region.shifted([Edit(12, 18)]).ranges == [(12, 18)]
