"""Backlog #1289: a shared profile `parent` is sourced on every visit.

PMS 5.2.1 (`parent` file): "Parents are handled depth first, left to right,
with duplicate parent paths being sourced for every time they are
encountered." Cycles are illegal ("It is illegal for a profile's parent
tree to contain cycles. Package manager behaviour upon encountering a
cycle is undefined").

Captured with pinned Portage `327efffc9` (atlas scenario `g16_parents`,
2026-12-26) on the diamond `top -> [b, c]`, `b -> [d]`, `c -> [d]` where
`d` sets `USE="foo"`, `ZED="from-d"`, `b` sets `USE="-foo"`, `ZED="from-b"`,
and `c` sets `USE="bar"`:

- Portage's `settings.profiles` is `['d', 'b', 'd', 'c', 'top']`, so its
  global `USE` is `'bar foo ...'` and `ZED` is `'from-d'`, and
  `emerge --pretend --verbose --color=n dev-libs/a` exits 0 and plans
  `dev-libs/a-1` with `foo` and `bar` enabled.
- Portuale before this fix deduplicated `d` via a global visited set and
  produced `USE` without `foo` and `ZED="from-b"`.

Opposite cases: a parent loop still ends (no hang, bounded output), and a
plain non-shared parent chain still lets the child override its parent.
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
    for prof in ("d", "b", "c", "top"):
        (repo / "profiles" / prof).mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1289\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/info_vars").write_text("ZED\n")
    (repo / "profiles/d/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE="foo"\nZED="from-d"\n'
    )
    (repo / "profiles/b/parent").write_text("../d\n")
    (repo / "profiles/b/make.defaults").write_text('USE="-foo"\nZED="from-b"\n')
    (repo / "profiles/c/parent").write_text("../d\n")
    (repo / "profiles/c/make.defaults").write_text('USE="bar"\n')
    (repo / "profiles/top/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/top/parent").write_text("../b\n../c\n")
    for prof in ("d", "b", "c", "top"):
        (repo / "profiles" / prof / "eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1289\n\n[t1289]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/top")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)

    text = 'EAPI=8\nDESCRIPTION="a"\nSLOT="0"\nIUSE="foo bar"\nKEYWORDS="amd64"\n'
    pkg = repo / "dev-libs/a"
    pkg.mkdir(parents=True)
    (pkg / "a-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True)
    (cache / "a-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=a\nEAPI=8\nIUSE=foo bar\nKEYWORDS=amd64\n"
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


def _run(emerge_binary, env, *args, timeout=30):
    return subprocess.run(
        [emerge_binary, "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _info_use_and_zed(emerge_binary, env):
    info = _run(emerge_binary, env, "--info")
    assert info.returncode == 0, info.stdout + info.stderr
    m_use = re.search(r'^USE="([^"]*)"', info.stdout, re.M)
    m_zed = re.search(r'^ZED="([^"]*)"', info.stdout, re.M)
    assert m_use and m_zed, info.stdout
    return set(m_use.group(1).split()), m_zed.group(1)


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_shared_parent_applies_each_time_it_is_reached(emerge_binary, tree, solver):
    _, _, env = tree
    result = _run(emerge_binary, env, "-pv", *solver, "dev-libs/a")
    assert result.returncode == 0, result.stdout + result.stderr
    rows = [ln for ln in result.stdout.splitlines() if ln.startswith("[ebuild")]
    assert len(rows) == 1 and "dev-libs/a-1" in rows[0], result.stdout

    use, zed = _info_use_and_zed(emerge_binary, env)
    assert {"foo", "bar"} <= use and "-foo" not in use, use
    assert zed == "from-d", zed


def test_single_chain_child_still_overrides_its_parent(emerge_binary, tree):
    """Opposite / control: without the shared second branch, `b` still wins
    over `d` (PMS depth-first left-to-right order on a plain chain)."""
    repo, _, env = tree
    (repo / "profiles/top/parent").write_text("../b\n")
    result = _run(emerge_binary, env, "-pv", "dev-libs/a")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "[ebuild" in result.stdout and "dev-libs/a-1" in result.stdout, result.stdout
    use, zed = _info_use_and_zed(emerge_binary, env)
    assert "bar" not in use and "foo" not in use and "-foo" not in use, use
    assert zed == "from-b", zed


@pytest.mark.parametrize(
    "loop_kind",
    ["two-node", "self-loop"],
    ids=["two-node", "self-loop"],
)
def test_a_real_parent_loop_still_ends(emerge_binary, tree, loop_kind):
    """Opposite: a real parent loop must terminate promptly and must not
    produce unbounded output (PMS 5.2.1 leaves cycle behaviour undefined,
    so the exit code itself is deliberately not pinned here)."""
    repo, _, env = tree
    if loop_kind == "two-node":
        (repo / "profiles/top/parent").write_text("../b\n")
        (repo / "profiles/b/parent").write_text("../top\n")
    else:
        (repo / "profiles/top/parent").write_text("../top\n")
    result = _run(emerge_binary, env, "-p", "dev-libs/a", timeout=15)
    assert len(result.stdout) + len(result.stderr) < 100_000
