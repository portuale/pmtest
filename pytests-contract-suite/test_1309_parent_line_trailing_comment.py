"""Backlog #1309: a trailing `#` comment on a `parent` line is ignored.

Portage `LocationsManager._addProfile` reads `parent` with `grabfile`
(`lib/portage/package/ebuild/_config/LocationsManager.py:300` and
`lib/portage/util/__init__.py:171-200`, pinned Portage `327efffc9`):
`grabfile` splits each line on whitespace and stops collecting tokens at
the first token starting with `#`, discarding the line if nothing remains.

Captured with pinned Portage `327efffc9` (atlas scenario `g16_parents`,
run 14, 2026-12-26): `parent` holding `..  # comment` is accepted by
Portage, `emerge --pretend --verbose --color=n dev-libs/a` exits 0 and
plans `dev-libs/a-1`. Portuale before this fix failed rc 1 with
`# comment: No such file or directory`. Portuale also accepts it on the
real `emerge` CLI for `../p1  # comment` and loads `p1` (verified locally
with pinned Portage `327efffc9` `bin/emerge`, rc 0, `USE` containing the
parent's flag).

Opposite cases: a plain `parent` line (atlas `g16_parents` run 13,
`control: plain parent`) and full-line comments still work, and a `#`
embedded inside a path token is not treated as a comment separator.
"""

import hashlib
import os
import re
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
    (repo / "profiles/repo_name").write_text("t1309\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/info_vars").write_text("ZED\n")
    (repo / "profiles/p1/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE="p1flag"\nZED="p1-loaded"\n'
    )
    (repo / "profiles/p1/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1309\n\n[t1309]\nlocation = {repo}\n"
    )
    (repo / "profiles/top").mkdir(parents=True, exist_ok=True)
    (repo / "profiles/top/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/top/eapi").write_text("8\n")
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/top")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)

    text = 'EAPI=8\nDESCRIPTION="a"\nSLOT="0"\nIUSE="p1flag"\nKEYWORDS="amd64"\n'
    pkg = repo / "dev-libs/a"
    pkg.mkdir(parents=True)
    (pkg / "a-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True)
    (cache / "a-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=a\nEAPI=8\nIUSE=p1flag\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "USE",
        "ACCEPT_KEYWORDS", "ZED", "EROOT", "PORTDIR",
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


def _run(emerge_binary, env, *args):
    return subprocess.run(
        [emerge_binary, "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    "parent_text",
    [
        "../p1  # comment\n",
        "  ../p1\t# trailing comment with spaces\n",
        "# full line comment\n\n../p1   # trailing\n",
    ],
    ids=["atlas-shape", "tabs-and-leading-space", "mixed-with-full-comments"],
)
def test_parent_with_trailing_comment_loads_parent(
    emerge_binary, tree, solver, parent_text
):
    repo, _, env = tree
    (repo / "profiles/top/parent").write_text(parent_text)
    result = _run(emerge_binary, env, "-pv", *solver, "dev-libs/a")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "# comment" not in result.stderr and "No such file" not in result.stderr
    rows = [ln for ln in result.stdout.splitlines() if ln.startswith("[ebuild")]
    assert len(rows) == 1 and "dev-libs/a-1" in rows[0], result.stdout
    assert "p1flag" in rows[0] and "-p1flag" not in rows[0], rows[0]

    info = _run(emerge_binary, env, "--info")
    assert info.returncode == 0, info.stdout + info.stderr
    assert 'ZED="p1-loaded"' in info.stdout, info.stdout


def test_literal_atlas_dotdot_with_trailing_comment_works(emerge_binary, tree):
    """Exact atlas `g16_parents` run 14 shape: `..  # comment` resolves to
    the parent directory (`profiles/`), which exists and has no
    `make.defaults`."""
    repo, _, env = tree
    (repo / "profiles/top/parent").write_text("..  # comment")
    result = _run(emerge_binary, env, "--pretend", "--verbose", "--color=n", "dev-libs/a")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "# comment" not in result.stderr and "No such file" not in result.stderr
    rows = [ln for ln in result.stdout.splitlines() if ln.startswith("[ebuild")]
    assert len(rows) == 1 and "dev-libs/a-1" in rows[0], result.stdout


@pytest.mark.parametrize(
    "parent_text",
    ["../p1\n", "  ../p1  \n", "# comment line\n../p1\n"],
    ids=["plain", "plain-padded", "full-line-comment"],
)
def test_plain_parent_and_full_line_comments_unchanged(
    emerge_binary, tree, parent_text
):
    """Opposite (atlas run 13 `control: plain parent`): plain paths and
    full-line comments resolve as before."""
    repo, _, env = tree
    (repo / "profiles/top/parent").write_text(parent_text)
    result = _run(emerge_binary, env, "-pv", "dev-libs/a")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[ebuild" in result.stdout and "dev-libs/a-1" in result.stdout, result.stdout
    rows = [ln for ln in result.stdout.splitlines() if ln.startswith("[ebuild")]
    assert "p1flag" in rows[0] and "-p1flag" not in rows[0], rows[0]


def test_hash_inside_path_token_is_not_a_comment(emerge_binary, tree):
    """Opposite: like Portage `grabfile`, `#` only starts a comment at the
    start of a whitespace-delimited token, so `../p1#dir` names a literal
    directory rather than truncating to `../p1`."""
    repo, _, env = tree
    literal = repo / "profiles/p1#dir"
    literal.mkdir()
    (literal / "make.defaults").write_text('USE="p1flag"\nZED="hash-dir"\n')
    (repo / "profiles/top/parent").write_text("../p1#dir\n")
    result = _run(emerge_binary, env, "--info")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r'^ZED="hash-dir"$', result.stdout, re.M), result.stdout


def test_hash_inside_path_token_followed_by_comment(emerge_binary, tree):
    repo, _, env = tree
    literal = repo / "profiles/p1#dir"
    literal.mkdir()
    (literal / "make.defaults").write_text('USE="p1flag"\nZED="hash-dir"\n')
    (repo / "profiles/top/parent").write_text("../p1#dir # real comment\n")
    result = _run(emerge_binary, env, "--info")
    assert result.returncode == 0, result.stdout + result.stderr
    assert re.search(r'^ZED="hash-dir"$', result.stdout, re.M), result.stdout
