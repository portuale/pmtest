"""Backlog #1311: an existing but empty profile `parent` file is rejected.

Portage `LocationsManager._addProfile` raises
`ParseError("Empty parent file: '<path>'")` when `parent` exists and
`grabfile(parentsFile)` returns no lines — i.e. for a zero-byte file or a
file holding only blank lines and `#` comments
(`lib/portage/package/ebuild/_config/LocationsManager.py:299-302`, pinned
Portage `327efffc9`). `load_profiles` then empties `settings.profiles` and
real `emerge` (via `profile_check`, `lib/_emerge/main.py:1237-1260`) exits 1
for `--pretend` with `!!! ParseError: Empty parent file: ...` and
`!!! Your current profile is invalid. ...` on stderr and no plan rows.

Captured on 2026-12-26 with pinned Portage `327efffc9` `bin/emerge
--pretend --verbose --color=n dev-libs/a` on a minimal profile carrying an
empty `parent` file (and, separately, a `#`-only `parent` file): exit code
1, no `[ebuild` rows, stderr containing `ParseError: Empty parent file:`
and `Your current profile is invalid`. PMS 5.2.1 makes `parent` optional
("A profile may contain a `parent` file") and gives each retained line one
relative parent path; Portage additionally treats an existing `parent`
file with zero remaining paths as a configuration error rather than
silently ignoring it.

Opposite cases: a profile with no `parent` file at all is valid (PMS 5.2.1:
"A profile may contain a `parent` file"), and a `parent` file with comments
or blank lines plus a real path is accepted.
"""

import hashlib
import os
import subprocess

import pytest


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/p1").mkdir(parents=True)
    (repo / "profiles/top").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1311\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/p1/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE="p1flag"\n'
    )
    (repo / "profiles/p1/eapi").write_text("8\n")
    (repo / "profiles/top/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE="topflag"\n'
    )
    (repo / "profiles/top/eapi").write_text("8\n")
    (repo / "profiles/top/parent").write_text("")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1311\n\n[t1311]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/top")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)

    text = 'EAPI=8\nDESCRIPTION="a"\nSLOT="0"\nIUSE="p1flag topflag"\nKEYWORDS="amd64"\n'
    pkg = repo / "dev-libs/a"
    pkg.mkdir(parents=True)
    (pkg / "a-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True)
    (cache / "a-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=a\nEAPI=8\nIUSE=p1flag topflag\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "USE",
        "ACCEPT_KEYWORDS", "EROOT", "PORTDIR",
    ):
        env.pop(key, None)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
    )
    (tmp_path / "tmp").mkdir()
    return repo, cfg, env


def _pretend(emerge_binary, env, *extra):
    return subprocess.run(
        [emerge_binary, "--pretend", "--verbose", "--color=n", *extra, "dev-libs/a"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    "content",
    ["", "\n  \n\t\n", "# comment only\n# another\n"],
    ids=["zero-byte", "blank-lines-only", "comments-only"],
)
def test_empty_parent_file_is_rejected(emerge_binary, tree, content):
    repo, _, env = tree
    parent = repo / "profiles/top/parent"
    parent.write_text(content)
    result = _pretend(emerge_binary, env)
    assert result.returncode == 1, f"rc={result.returncode}\n{result.stdout}\n{result.stderr}"
    assert result.stdout == "", result.stdout
    assert "[ebuild" not in result.stdout, result.stdout
    assert "ParseError" in result.stderr, result.stderr
    assert "Empty parent file" in result.stderr, result.stderr
    assert str(parent) in result.stderr, result.stderr
    assert "Your current profile is invalid" in result.stderr, result.stderr


def test_grandparent_empty_parent_file_is_also_rejected(emerge_binary, tree):
    """An empty `parent` file deeper in the chain invalidates the profile
    just the same (Portage walks every ancestor's `parent` in `_addProfile`)."""
    repo, _, env = tree
    (repo / "profiles/top/parent").write_text("../p1\n")
    (repo / "profiles/p1/parent").write_text("")
    result = _pretend(emerge_binary, env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout == "", result.stdout
    assert "Empty parent file" in result.stderr, result.stderr
    assert str(repo / "profiles/p1/parent") in result.stderr, result.stderr


def test_profile_without_parent_file_is_accepted(emerge_binary, tree):
    """Opposite (PMS 5.2.1 'A profile may contain a `parent` file'): no
    `parent` file means no parents, which is valid."""
    repo, _, env = tree
    (repo / "profiles/top/parent").unlink()
    result = _pretend(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    rows = [ln for ln in result.stdout.splitlines() if ln.startswith("[ebuild")]
    assert len(rows) == 1 and "dev-libs/a-1" in rows[0], result.stdout
    assert "topflag" in rows[0], rows[0]


def test_parent_with_comments_blank_lines_and_a_path_is_accepted(emerge_binary, tree):
    """Opposite: comments and blank lines are discarded, leaving one parent,
    which is non-empty and must be accepted."""
    repo, _, env = tree
    (repo / "profiles/top/parent").write_text("# inherit p1 below\n\n../p1\n\n")
    result = _pretend(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    rows = [ln for ln in result.stdout.splitlines() if ln.startswith("[ebuild")]
    assert len(rows) == 1 and "dev-libs/a-1" in rows[0], result.stdout
    assert "p1flag" in rows[0], rows[0]
