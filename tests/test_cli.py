import json
import sys
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from straightface.cli import main

SLOPPY = "# Initialize the counter\ncounter = 0\n"
CLEAN = "counter = 0\n"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout

    git("init", "-q", "-b", "main")
    (tmp_path / "base.py").write_text(CLEAN)
    git("add", ".")
    git("commit", "-q", "-m", "base")
    return SimpleNamespace(path=tmp_path, git=git)


def run(capsys, *args):
    code = main(list(args))
    out, err = capsys.readouterr()
    return code, out, err


def test_check_exits_1_on_fixable(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(SLOPPY)
    code, out, _ = run(capsys, "a.py")
    assert code == 1
    assert "a.py:1:1: SF102 narration-comment" in out


def test_warnings_alone_exit_0_unless_strict(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("# TODO: implement\nx = 1\n")
    assert run(capsys, "a.py")[0] == 0
    assert run(capsys, "a.py", "--strict")[0] == 1
    assert run(capsys, "a.py", "--strict", "--exit-zero")[0] == 0


def test_dry_run_prints_diff_and_changes_nothing(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(SLOPPY)
    code, out, _ = run(capsys, "a.py", "--dry-run")
    assert "-# Initialize the counter" in out
    assert (tmp_path / "a.py").read_text() == SLOPPY


def test_fix_writes_and_exits_0(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(SLOPPY)
    code, out, _ = run(capsys, "a.py", "--fix")
    assert code == 0
    assert (tmp_path / "a.py").read_text() == CLEAN
    assert "Fixed 1 issue." in out


def test_fix_keeps_encoding_and_bom(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    raw = "﻿# Initialize the name\r\nname = 'café'\r\n".encode("utf-8")
    (tmp_path / "a.py").write_bytes(raw)
    run(capsys, "a.py", "--fix")
    assert (tmp_path / "a.py").read_bytes() == "﻿name = 'café'\r\n".encode("utf-8")


def test_changed_is_the_default_scope(repo, capsys):
    (repo.path / "new.py").write_text(SLOPPY)
    code, out, _ = run(capsys)
    assert "new.py" in out and "base.py" not in out


def test_staged_reads_the_index_not_the_worktree(repo, capsys):
    (repo.path / "a.py").write_text(SLOPPY)
    repo.git("add", "a.py")
    (repo.path / "a.py").write_text(CLEAN)  # fixed on disk, but the commit would still carry the slop
    code, out, _ = run(capsys, "--staged")
    assert code == 1 and "a.py:1:1" in out


def test_staged_fix_refuses_files_with_unstaged_changes(repo, capsys):
    (repo.path / "a.py").write_text(SLOPPY)
    repo.git("add", "a.py")
    (repo.path / "a.py").write_text(SLOPPY + "x = 1\n")
    code, _, err = run(capsys, "--staged", "--fix")
    assert code == 2 and "unstaged changes" in err
    assert (repo.path / "a.py").read_text() == SLOPPY + "x = 1\n"


def test_since_covers_the_branch(repo, capsys):
    repo.git("checkout", "-q", "-b", "feature")
    (repo.path / "feat.py").write_text(SLOPPY)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "feat")
    code, out, _ = run(capsys, "--since", "main")
    assert "feat.py" in out and "base.py" not in out


def test_outside_git_without_paths_is_a_clear_error(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    code, _, err = run(capsys)
    assert code == 2 and "git repository" in err


def test_config_excludes_and_ignores(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[tool.straightface]\nexclude = ["gen/"]\nignore = ["SF401"]\n')
    (tmp_path / "gen").mkdir()
    (tmp_path / "gen" / "a.py").write_text(SLOPPY)
    (tmp_path / "b.py").write_text("processed_list = []\n")
    code, out, _ = run(capsys, ".")
    assert code == 0 and "No AI-style artifacts found in 1 file." in out


def test_unknown_config_key_is_an_error(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".straightface.toml").write_text('exlude = ["x"]\n')
    code, _, err = run(capsys, ".")
    assert code == 2 and "exlude" in err


def test_markdown_report(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(SLOPPY + "processed_list = []\n")
    _, out, _ = run(capsys, "a.py", "--dry-run", "--format", "markdown")
    assert out.startswith("<!-- straightface-report -->")
    assert "| `SF102` narration-comment | 1 | 1 |" in out
    assert "```diff" in out


def test_github_annotations(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(SLOPPY)
    _, out, _ = run(capsys, "a.py", "--format", "github")
    assert out.startswith("::warning file=a.py,line=1,col=1,title=SF102 narration-comment::")


def test_github_annotations_spread_over_levels_and_report_overflow(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fruit = "apple berry cherry date elder fig grape guava kiwi lemon lime mango olive peach pear".split()
    body = "".join(f"# Set the {name} count\n{name}_count = 0\n" for name in fruit)  # 15 fixable
    body += "try:\n    x()\nexcept Exception:\n    pass\n" * 12  # 12 judgement calls
    body += "import sys\nif 'pytest' in sys.modules:\n    pass\n"  # 1 error
    (tmp_path / "a.py").write_text(body)
    _, out, _ = run(capsys, "a.py", "--format", "github")
    lines = out.splitlines()
    assert sum(l.startswith("::error") for l in lines) == 1
    assert sum(l.startswith("::warning") for l in lines) == 10
    assert sum(l.startswith("::notice file=") for l in lines) == 9
    assert lines[-1].startswith("::notice title=straightface::8 more findings")


def test_json_report(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text(SLOPPY)
    _, out, _ = run(capsys, "a.py", "--format", "json")
    data = json.loads(out)
    assert data["findings"][0]["code"] == "SF102" and data["findings"][0]["fixable"]


def test_invalid_python_is_skipped(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.py").write_text("def broken(:\n")
    code, _, err = run(capsys, "a.py")
    assert code == 0 and "not valid Python" in err


def test_module_entry_point():
    proc = subprocess.run([sys.executable, "-m", "straightface", "--list-rules"], capture_output=True, text=True,
                          cwd=Path(__file__).parent.parent)
    assert proc.returncode == 0 and "SF101" in proc.stdout


OLD = "# Initialize the total\ntotal = 0\n\n\ndef load():\n    pass\n"


def test_only_changed_lines_are_reported(repo, capsys):
    (repo.path / "m.py").write_text(OLD)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "old slop")
    (repo.path / "m.py").write_text(OLD + "\n\n# Initialize the counter\ncounter = 0\n")
    code, out, _ = run(capsys)
    assert "m.py:9:1" in out and "m.py:1:1" not in out
    _, whole, _ = run(capsys, "--whole-file")
    assert "m.py:1:1" in whole and "m.py:9:1" in whole


def test_fix_only_touches_changed_lines_across_passes(repo, capsys):
    (repo.path / "m.py").write_text(OLD)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "old slop")
    # Two passes: the Step line goes first, which exposes the narration under it.
    new = OLD + "\n\n# Step 1: Load the config.\n# Load the config\nconfig = load_config()\n"
    (repo.path / "m.py").write_text(new)
    run(capsys, "--fix")
    assert (repo.path / "m.py").read_text() == OLD + "\n\nconfig = load_config()\n"


def test_since_reports_only_the_branch_lines(repo, capsys):
    (repo.path / "m.py").write_text(OLD)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "old slop")
    repo.git("checkout", "-q", "-b", "feature")
    (repo.path / "m.py").write_text(OLD.replace("    pass\n", "    # Return the data\n    return data\n"))
    repo.git("commit", "-qam", "feat")
    code, out, _ = run(capsys, "--since", "main")
    assert "m.py:6:5" in out and "m.py:1:1" not in out


def test_staged_hunks_come_from_the_index(repo, capsys):
    (repo.path / "m.py").write_text(OLD)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "old")
    (repo.path / "m.py").write_text("# Set the flag\nflag = True\n" + OLD)
    repo.git("add", "m.py")
    code, out, _ = run(capsys, "--staged")
    assert "m.py:1:1" in out and "m.py:3:1" not in out


# SF701 across files

HELPER = '''def load_rows(path):
    rows = []
    with open(path) as fh:
        for line in fh:
            rows.append(line.split(","))
    return rows
'''
COPY = HELPER.replace("load_rows", "read_records").replace("rows", "records")


def test_duplicate_in_another_file_is_reported_on_the_new_copy(repo, capsys):
    (repo.path / "util.py").write_text(HELPER)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "helper")
    (repo.path / "feature.py").write_text("import os\n\n\n" + COPY)
    code, out, _ = run(capsys, "--changed", "--select", "SF701")
    assert "feature.py:4:1: SF701" in out
    assert "util.py:1" in out
    assert "util.py:1:1: SF701" not in out  # the old copy isn't part of the change


def test_untouched_copies_are_not_reported(repo, capsys):
    (repo.path / "util.py").write_text(HELPER)
    (repo.path / "feature.py").write_text(COPY)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "both")
    with (repo.path / "feature.py").open("a") as fh:
        fh.write("\nVERSION = 2\n")
    code, out, _ = run(capsys, "--changed", "--select", "SF701")
    assert "SF701" not in out
    assert not (repo.path / ".straightface_cache").exists()  # no new function, so no index


def test_test_files_are_not_duplicates(repo, capsys):
    (repo.path / "tests").mkdir()
    (repo.path / "tests" / "test_a.py").write_text(HELPER)
    (repo.path / "tests" / "test_b.py").write_text(COPY)
    code, out, _ = run(capsys, "--all", "--select", "SF701")
    assert "SF701" not in out


def test_fingerprint_cache_is_written_and_invalidated(repo, capsys):
    (repo.path / "util.py").write_text(HELPER)
    (repo.path / "feature.py").write_text(COPY)
    assert "SF701" in run(capsys, "--all", "--select", "SF701")[1]
    cache = repo.path / ".straightface_cache"
    assert (cache / "fingerprints.json").exists()
    assert (cache / ".gitignore").read_text().strip() == "*"
    assert "straightface_cache" not in repo.git("status", "--porcelain")
    (repo.path / "util.py").write_text(HELPER.replace('","', '";"') + "\n")  # stale entry must not match
    assert "SF701" not in run(capsys, "--all", "--select", "SF701")[1]


# SF503 long-file

LONG = "".join(f"x{i} = {i}\n" for i in range(30))


@pytest.fixture
def long_repo(repo):
    (repo.path / "pyproject.toml").write_text("[tool.straightface]\nmax-file-lines = 20\n")
    (repo.path / "big.py").write_text(LONG)
    repo.git("add", ".")
    repo.git("commit", "-q", "-m", "big")
    return repo


def test_growing_a_long_file_is_reported(long_repo, capsys):
    (long_repo.path / "big.py").write_text(LONG + "y = 1\nz = 2\n")
    code, out, _ = run(capsys, "--changed", "--select", "SF503")
    assert "big.py:31:1: SF503" in out
    assert "32 lines (limit 20)" in out and "adds 2 more" in out


def test_shrinking_or_editing_a_long_file_is_fine(long_repo, capsys):
    lines = LONG.splitlines(keepends=True)
    (long_repo.path / "big.py").write_text("".join(lines[5:]) + "y = 1\n")  # -5 +1
    assert "SF503" not in run(capsys, "--changed", "--select", "SF503")[1]
    (long_repo.path / "big.py").write_text(LONG.replace("x3 = 3", "x3 = 4"))  # net 0
    assert "SF503" not in run(capsys, "--changed", "--select", "SF503")[1]


def test_new_long_file_counts_as_all_growth(long_repo, capsys):
    (long_repo.path / "new.py").write_text(LONG)
    code, out, _ = run(capsys, "--changed", "--select", "SF503")
    assert "new.py:1:1: SF503" in out and "adds 30 more" in out


def test_long_file_needs_a_git_scope(long_repo, capsys):
    assert "SF503" not in run(capsys, "big.py", "--select", "SF503")[1]


def test_long_file_growth_survives_a_rename(long_repo, capsys):
    long_repo.git("mv", "big.py", "huge.py")
    (long_repo.path / "huge.py").write_text(LONG + "y = 1\n")
    long_repo.git("add", "huge.py")
    code, out, _ = run(capsys, "--staged", "--select", "SF503")
    assert "huge.py:31:1: SF503" in out and "adds 1 more" in out
