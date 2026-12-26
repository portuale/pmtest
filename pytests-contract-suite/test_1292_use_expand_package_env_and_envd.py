"""Backlog #1292: `USE_EXPAND` variables from `package.env` or `env.d` enable flags.

PMS 7.3.4 defines `USE_EXPAND` variable values as expanding to lowercase
`<name>_<value>` USE flags. `make.conf(5)` gives `package.env` env files the
format of `make.conf` applied per package (`pkg` in `USE_ORDER`), and `env.d`
(`<ROOT>/etc/profile.env`) is the `env.d` layer of `USE_ORDER`. Portage's
`config.regenerate()` (`lib/portage/package/ebuild/config.py:2965-3088`, pinned
Portage `327efffc9`) applies each `USE_ORDER` dict's `USE_EXPAND` variables to
that package's USE flags, after the same dict's `USE`.

Captured with pinned Portage `327efffc9` (2026-12-26) on this tree shape
(`USE_EXPAND="VIDEO_CARDS"`, `app-misc/b` with
`IUSE="foo bar baz qux video_cards_x video_cards_y"`):

- `package.env` naming an env file `VIDEO_CARDS="y"`:
  `setcpv("app-misc/b-1")` gives `PORTAGE_USE="video_cards_y"`, `VIDEO_CARDS="y"`.
- Same env file with `USE="-* baz"` and `VIDEO_CARDS="y"`:
  `PORTAGE_USE="baz video_cards_y"` (a tier's `USE` runs before its `USE_EXPAND`).
- `<ROOT>/etc/profile.env` with `export USE="foo"` and `export VIDEO_CARDS="y"`:
  `PORTAGE_USE="foo video_cards_y"`.

Charter property 1: dependencies gated on `video_cards_y` must see the flag the
user's configuration enables.
"""

import hashlib
import os
import re
import subprocess

import pytest

IUSE = "foo bar baz qux video_cards_x video_cards_y"


def _ebuild(repo, name, iuse=IUSE):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="test {package}"\nSLOT="0"\n'
        f'IUSE="{iuse}"\nKEYWORDS="amd64"\n'
    )
    pkg = repo / "app-misc" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=test {package}\nEAPI=8\nIUSE={iuse}\n"
        f"KEYWORDS=amd64\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1292\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE_EXPAND="VIDEO_CARDS"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1292\n\n[t1292]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "etc").mkdir(parents=True)
    _ebuild(repo, "b-1")

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "USE",
        "VIDEO_CARDS", "CFLAGS", "FEATURES",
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
    """Enabled flags of `group` (`USE` or `VIDEO_CARDS`) on the plan row."""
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
def test_package_env_video_cards_enables_flag(emerge_binary, tree, solver):
    _, cfg, _, env = tree
    (cfg / "etc/portage/env").mkdir()
    (cfg / "etc/portage/env/e").write_text('VIDEO_CARDS="y"\n')
    (cfg / "etc/portage/package.env").write_text("app-misc/b e\n")
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    vc = _flags(result.stdout, "VIDEO_CARDS")
    assert "y" in vc and "x" not in vc, result.stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_package_env_use_minus_star_does_not_drop_its_video_cards(emerge_binary, tree, solver):
    _, cfg, _, env = tree
    (cfg / "etc/portage/env").mkdir()
    (cfg / "etc/portage/env/e").write_text('USE="-* baz"\nVIDEO_CARDS="y"\n')
    (cfg / "etc/portage/package.env").write_text("app-misc/b e\n")
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    enabled = _flags(result.stdout, "USE") | _flags(result.stdout, "VIDEO_CARDS")
    assert "baz" in enabled and "foo" not in enabled, result.stdout
    assert _flags(result.stdout, "VIDEO_CARDS") == {"y"}, result.stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_envd_profile_env_video_cards_and_use_apply(emerge_binary, tree, solver):
    _, _, root, env = tree
    (root / "etc/profile.env").write_text('export USE="foo"\nexport VIDEO_CARDS="y"\n')
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "foo" in _flags(result.stdout, "USE"), result.stdout
    assert _flags(result.stdout, "VIDEO_CARDS") == {"y"}, result.stdout


def test_opposite_make_conf_and_package_use_video_cards_unchanged(emerge_binary, tree):
    """Nearest unchanged cases: `make.conf` `VIDEO_CARDS` still enables its flag,
    and a `package.use` line still turns off a profile `VIDEO_CARDS` default."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text('VIDEO_CARDS="y"\n')
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _flags(result.stdout, "VIDEO_CARDS") == {"y"}, result.stdout

    (cfg / "etc/portage/make.conf").write_text("")
    (cfg / "etc/portage/package.use").write_text("app-misc/b video_cards_x\n")
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _flags(result.stdout, "VIDEO_CARDS") == {"x"}, result.stdout


def test_opposite_plain_package_env_scalar_enables_no_use_flag(emerge_binary, tree):
    """An env file setting only an ordinary scalar (`CFLAGS`) enables no flag."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/env").mkdir()
    (cfg / "etc/portage/env/e").write_text('CFLAGS="-O0"\n')
    (cfg / "etc/portage/package.env").write_text("app-misc/b e\n")
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", "app-misc/b"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _flags(result.stdout, "VIDEO_CARDS") == set(), result.stdout
