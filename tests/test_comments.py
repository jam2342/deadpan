import pytest

from conftest import codes, fixed

NARRATION = [
    ("# Initialize the counter\ncounter = 0\n", "counter = 0\n"),
    ("# Loop through each user\nfor user in users:\n    pass\n", "for user in users:\n    pass\n"),
    ("def f(x):\n    # Return the result\n    return result\n", "def f(x):\n    return result\n"),
    ("# Import necessary libraries\nimport os\n", "import os\n"),
    ("total = 0\nfor x in xs:\n    total += x.price * x.qty  # Add the price times quantity\n",
     "total = 0\nfor x in xs:\n    total += x.price * x.qty\n"),
    ("# Helper function to add numbers\ndef add(a, b):\n    return a + b\n", "def add(a, b):\n    return a + b\n"),
]


@pytest.mark.parametrize("before, after", NARRATION)
def test_narration_is_removed(before, after):
    assert fixed(before) == after


KEPT = [
    "# Retry because the payment API rate-limits bursts\nfor attempt in range(3):\n    pass\n",
    "# Check the cache first; it's cheaper than the DB\nif key in cache:\n    pass\n",
    "# Normalize to UTC so comparisons work across zones\nts = ts.astimezone(utc)\n",
    "x = compute()  # noqa: E501\n",
    "x = compute()  # type: ignore[assignment]\n",
    "# Load the config\n\nconfig = load()\n",  # blank line: it's a section heading
    "# Reject special files\nraise SpecialFileError(member)\n",  # no filler verb
    "# Set the version (see RFC 4122)\nversion = 4\n",  # specifics
    "# Restore the old wakeup fd if we installed a new one\nif old_fd is not sentinel:\n    pass\n",
    "GNU_FORMAT = 1  # GNU tar format\n",  # documents a constant
    "class A:\n    timeout = 5  # Set the timeout\n",
    "# TODO(sam): drop this after the v2 migration\nx = 1\n",
    "# x = compute(y)\nz = 1\n",  # commented-out code is ruff's job
]


@pytest.mark.parametrize("code", KEPT)
def test_human_comments_survive(code):
    assert fixed(code) == code


def test_license_and_header_survive():
    code = "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n# Copyright 2026 Example\n\nimport os\n"
    assert fixed(code) == code


def test_conversational_comment_removed():
    code = "# Updated to use a set as requested\nseen = set()\n"
    assert codes(code) == ["TS101"]
    assert fixed(code) == "seen = set()\n"


def test_step_comment_removed():
    assert fixed("# Step 2: Filter the rows\nrows = [r for r in rows if r]\n") == "rows = [r for r in rows if r]\n"


def test_conversational_with_rationale_is_only_flagged():
    code = "# Updated to use a set because lists were O(n) here\nseen = set()\n"
    assert codes(code) == ["TS101"]
    assert fixed(code) == code


def test_half_sentence_is_not_orphaned():
    code = "# Step 1: we read the file and then\n# hand it to the parser below.\ndata = read()\n"
    assert fixed(code).startswith("# Step 1")


def test_tutorial_voice_is_flagged_not_removed():
    code = "# Now we check if the user exists\nif user:\n    pass\n"
    assert "TS101" in codes(code)
    assert fixed(code) == code


def test_emoji_stripped_from_comment():
    assert fixed("x = 1  # \u2705 validated\n") == "x = 1  # validated\n"
    assert fixed("# \U0001F680\nx = 1\n") == "x = 1\n"


def test_emoji_in_string_only_warns():
    code = 'print("\U0001F389 Done!")\n'
    assert codes(code) == []  # opt-in: people put emoji in log lines as often as models do
    assert codes(code, extend_select={"TS104"}) == ["TS104"]
    assert fixed(code, extend_select={"TS104"}) == code


@pytest.mark.parametrize("comment", [
    "# TODO: implement",
    "# TODO",
    "# Add your logic here",
    "# In a real application, you would use a database",
    "# ... rest of the code ...",
])
def test_placeholders(comment):
    code = f"{comment}\nx = 1\n"
    assert codes(code) == ["TS105"]
    assert fixed(code) == code


def test_specific_todo_is_left_alone():
    assert codes("# TODO: switch to the bulk endpoint once OPS-88 ships\nx = 1\n") == []


def test_test_special_case_comment_is_an_error():
    code = "def f():\n    return 42  # hardcoded so the test passes\n"
    assert codes(code) == ["TS304"]


def test_suppression_comment():
    assert codes("x = 1  # Set x to one  # tellstrip: ignore\n") == []
    assert codes("# Initialize the counter\ncounter = 0  # tellstrip: ignore[TS102]\n") == ["TS102"]


def test_crlf_line_endings_survive():
    src = "# Initialize the counter\r\ncounter = 0\r\ndef f():\r\n    count = 1  # Set the count\r\n"
    assert fixed(src) == "counter = 0\r\ndef f():\r\n    count = 1\r\n"
