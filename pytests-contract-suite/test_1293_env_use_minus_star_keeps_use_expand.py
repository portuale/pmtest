"""Backlog #1293: `VIDEO_CARDS` from the environment survives `USE="-* ..."`.

`USE_EXPAND` variables are not in Portage's `const.INCREMENTALS`
(`lib/portage/const.py:125-138`), and `USE` and `VIDEO_CARDS` set in the calling
environment live in the SAME `env` `USE_ORDER` dict. Portage's `regenerate()`
(`lib/portage/package/ebuild/config.py:2980-3088`, pinned `327efffc9`) walks
each tier's `USE` tokens first (`-*` clears USE, `baz` adds it) and then applies
that tier's `USE_EXPAND` variables (replacing `<prefix>_*` flags with the
variable's value). So `VIDEO_CARDS="y"` in the environment expands after that
same environment's `USE="-* baz"`, not in the weaker `conf` tier where `env`'s
`-*` would wipe it.

Captured with pinned Portage `327efffc9` (2026-12-26) on profile
`USE_EXPAND="VIDEO_CARDS"`, `USE="foo"` and `app-misc/b` with
`IUSE="foo bar baz video_cards_x video_cards_y"`:
with `USE="-* baz"` and `VIDEO_CARDS="y"` in the process environment,
`setcpv("app-misc/b-1")` gives `PORTAGE_USE="baz video_cards_y"` and
`VIDEO_CARDS="y"` (atlas fixture `g16_incr` `env USE=-* plus VIDEO_CARDS`).

Charter property 1: the environment's explicit `VIDEO_CARDS` choice must not be
silently dropped, which would break `video_cards_y` USE-conditional dependencies.
"""

import hashlib
import os
import re
import subprocess

import pytest

IUSE = "foo bar baz video_cards_x video_cards_y"


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1293\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE_EXPAND="VIDEO_CARDS"\nUSE="foo"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1293\n\n[t1293]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)

    text = (
        'EAPI=8\nDESCRIPTION="b"\nSLOT="0"\n'
        f'IUSE="{IUSE}"\nKEYWORDS="amd64"\n'
    )
    pkg = repo / "app-misc/b"
    pkg.mkdir(parents=True)
    (pkg / "b-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True)
    (cache / "b-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=b\nEAPI=8\nIUSE={IUSE}\n"
        f"KEYWORDS=amd64\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "USE",
        "VIDEO_CARDS", "FEATURES",
    ):
        env.pop(key, None)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
    )
    (tmp_path / "tmp").mkdir()
    return repo, cfg, root, env


def _flags(pretend_stdout, group):
    rows = [
        line for line in pretend_stdout.splitlines()
        if line.startswith("[ebuild") and "app-misc/b-1" in line
    ]
    assert len(rows) == 1, pretend_stdout
    match = re.search(rf'\b{group}="([^"]*)"', rows[0])
    assert match is not None, rows[0]
    cleaned = match.group(1).replace("(", " ").replace(")", " ")
    return {tok for tok in cleaned.split() if not tok.startswith("-")}


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_env_video_cards_survives_env_use_minus_star(emerge_binary, tree, solver):
    _, _, _, env = tree
    env.update(USE="-* baz", VIDEO_CARDS="y")
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    enabled = _flags(result.stdout, "USE") | _flags(result.stdout, "VIDEO_CARDS")
    assert "baz" in enabled and "foo" not in enabled, result.stdout
    assert _flags(result.stdout, "VIDEO_CARDS") == {"y"}, result.stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_make_conf_use_minus_star_plus_video_cards_control(emerge_binary, tree, solver):
    """Control step from `g16_incr` (`conf USE=-* plus VIDEO_CARDS`)."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text('USE="-* baz"\nVIDEO_CARDS="y"\n')
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "baz" in _flags(result.stdout, "USE") and "foo" not in _flags(result.stdout, "USE"), result.stdout
    assert _flags(result.stdout, "VIDEO_CARDS") == {"y"}, result.stdout


def test_env_use_without_dash_star_keeps_profile_video_cards(emerge_binary, tree):
    """Nearest unchanged case: a plain env `USE` without `-*` adds flags and
    keeps the profile's `VIDEO_CARDS` default."""
    _, _, _, env = tree
    (tree[0] / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE_EXPAND="VIDEO_CARDS"\n'
        'USE="foo"\nVIDEO_CARDS="x"\n'
    )
    env["USE"] = "baz"
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    enabled = _flags(result.stdout, "USE") | _flags(result.stdout, "VIDEO_CARDS")
    assert {"foo", "baz"} <= enabled, result.stdout
    assert _flags(result.stdout, "VIDEO_CARDS") == {"x"}, result.stdout
