"""Backlog #1294: package.use and package.env apply by atom specificity.

A more specific atom wins whatever its line in the file. Portage groups each
config file by atom and applies the matches through `ordered_by_atom_specificity`
(`lib/portage/package/ebuild/_config/helper.py:14-48`), ascending by
specificity so the most specific atom is applied last; the same function
orders repository package.use, profile package.use, user package.use,
package.env, and package.use.mask/force. `atom_specificity`
(`crates/portage-dep/src/specificity.rs`) ranks `=cpv-1` above `cp/pkg:0`
above `cp/pkg` above wildcards.

Equal specificity keeps file order (portuale's #959 decision: the later line
wins, as portage(5) describes sequential application).

Expected values captured with pinned Portage `327efffc9` (2026-12-26),
scenario `g16_order` / `g16_controls` in portage-atlas: `PORTAGE_USE` is
empty (foo off) for both line orders when one atom is more specific, and for
the profile package.use case; package.env gives the same result.
"""

import hashlib
import os
import re
import subprocess

import pytest


def _ebuild(repo, name, iuse="foo"):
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
    (repo / "profiles/repo_name").write_text("t1294\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1294\n\n[t1294]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a-1")

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "USE",
        "CFLAGS", "FEATURES",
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


def _row(stdout):
    rows = [
        line for line in stdout.splitlines()
        if line.startswith("[ebuild") and "app-misc/a-1" in line
    ]
    assert len(rows) == 1, stdout
    return rows[0]


def _enabled_flags(stdout):
    row = _row(stdout)
    match = re.search(r'\bUSE="([^"]*)"', row)
    assert match is not None, row
    cleaned = match.group(1).replace("(", " ").replace(")", " ")
    return {tok for tok in cleaned.split() if not tok.startswith("-")}


def _pretend(emerge_binary, env, solver):
    result = subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, "app-misc/a"],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    "lines",
    [
        # g16_order run 0: specific line first, wildcard after.
        "app-misc/a -foo\napp-misc/* foo\n",
        # g16_order run 1: exact-version atom before the plain atom.
        "=app-misc/a-1 -foo\napp-misc/a foo\n",
    ],
    ids=["specific-first", "version-first"],
)
def test_package_use_more_specific_atom_wins_whatever_its_line(
    emerge_binary, tree, solver, lines
):
    _, cfg, _, env = tree
    (cfg / "etc/portage/package.use").write_text(lines)
    stdout = _pretend(emerge_binary, env, solver)
    assert "foo" not in _enabled_flags(stdout), stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        # Equal specificity: line order wins, so the later `-foo` wins.
        (">=app-misc/a-0 foo\n<=app-misc/a-1 -foo\n", False),
        # Equal specificity, swapped: the later `foo` wins.
        ("<=app-misc/a-1 -foo\n>=app-misc/a-0 foo\n", True),
    ],
    ids=["later-disables", "later-enables"],
)
def test_package_use_equal_specificity_keeps_line_order(
    emerge_binary, tree, solver, lines, expected
):
    _, cfg, _, env = tree
    (cfg / "etc/portage/package.use").write_text(lines)
    stdout = _pretend(emerge_binary, env, solver)
    assert ("foo" in _enabled_flags(stdout)) is expected, stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_profile_package_use_more_specific_atom_wins(emerge_binary, tree, solver):
    repo, _, _, env = tree
    (repo / "profiles/default/package.use").write_text(
        "=app-misc/a-1 -foo\napp-misc/a foo\n"
    )
    stdout = _pretend(emerge_binary, env, solver)
    assert "foo" not in _enabled_flags(stdout), stdout


def _package_env(cfg, on_use, off_use):
    (cfg / "etc/portage/env").mkdir(exist_ok=True)
    (cfg / "etc/portage/env/on").write_text(f'USE="{on_use}"\nMYENVVAR="on"\n')
    (cfg / "etc/portage/env/off").write_text(f'USE="{off_use}"\nMYENVVAR="off"\n')


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    "lines",
    [
        # g16_controls run 2: specific line first, wildcard after.
        "app-misc/a off\napp-misc/* on\n",
        # Same, with the lines swapped.
        "app-misc/* on\napp-misc/a off\n",
    ],
    ids=["specific-first", "wildcard-first"],
)
def test_package_env_more_specific_atom_wins_whatever_its_line(
    emerge_binary, tree, solver, lines
):
    _, cfg, _, env = tree
    _package_env(cfg, "foo", "-foo")
    (cfg / "etc/portage/package.env").write_text(lines)
    stdout = _pretend(emerge_binary, env, solver)
    assert "foo" not in _enabled_flags(stdout), stdout


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        (">=app-misc/a-0 on\n<=app-misc/a-1 off\n", False),
        ("<=app-misc/a-1 off\n>=app-misc/a-0 on\n", True),
    ],
    ids=["later-disables", "later-enables"],
)
def test_package_env_equal_specificity_keeps_line_order(
    emerge_binary, tree, solver, lines, expected
):
    _, cfg, _, env = tree
    _package_env(cfg, "foo", "-foo")
    (cfg / "etc/portage/package.env").write_text(lines)
    stdout = _pretend(emerge_binary, env, solver)
    assert ("foo" in _enabled_flags(stdout)) is expected, stdout


def test_opposite_control_plain_before_version_package_use_still_updates(
    emerge_binary, tree
):
    """g16_order run 2 control: plain atom before the specific one keeps the
    specific atom's `-foo` last, so foo stays off."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/package.use").write_text("app-misc/a foo\n=app-misc/a-1 -foo\n")
    stdout = _pretend(emerge_binary, env, [])
    assert "foo" not in _enabled_flags(stdout), stdout
