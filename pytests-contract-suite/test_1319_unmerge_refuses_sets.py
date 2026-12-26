"""Backlog #1319: `-C` refuses set targets that do not support unmerge.

`-C @system`, `-C @world`, `-C @installed` and `-C @selected` removed the set
members, while package sets whose kind only supports merging cannot be
unmerged as a set: Portage 327efffc9 refuses them in
`_emerge/actions.py` (`expand_set_arguments`, checking
`sets[s].supportsOperation("unmerge")`, whose classes in `portage/_sets/`
carry `_operations = ["merge"]` for `world`, `selected`, `system` and
`installed`) with `emerge: the given set '<name>' does not support unmerge
operations` and exit status 1, removing nothing. The atlas scenario
`g18_sets` showed all four removals on portuale and the refusals on Portage
(pinned 327efffc9, 2026-12-24). Charter property 4 keeps removing a single
named package allowed, and file-based sets support unmerge
(`StaticFileSet._operations = ["merge", "unmerge"]`).

Temporary roots and a generated repository. The oracle is the exit status,
the message words and the installed files, VDB entries and world file.
"""

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _scenario,
)

SYS_PKG = f"{CATEGORY}/p1319sys"
WORLD_PKG = f"{CATEGORY}/p1319world"


def _state(root):
    """VDB entries, merged files and world files, so any removal is visible."""
    paths = [p for top in ("var/db/pkg", "usr") for p in (root / top).rglob("*")]
    out = {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
        for p in paths
    }
    for name in ("world", "world_sets"):
        path = root / "var/lib/portage" / name
        if path.exists():
            out[f"var/lib/portage/{name}"] = path.read_bytes()
    return out


def _make_env(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path)
    env["CLEAN_DELAY"] = "0"
    repo = tmp_path / "repo"
    _ebuild(repo, "p1319sys", "1")
    _ebuild(repo, "p1319world", "1")
    (repo / "profiles/default/packages").write_text(f"*{SYS_PKG}\n")
    write_repo_categories(repo)
    for args in (
        ("--oneshot", "--nodeps", f"={SYS_PKG}-1"),
        (f"={WORLD_PKG}-1",),
    ):
        rc, out = _emerge(emerge_binary, env, *args)
        assert rc == 0, out
    assert (root / "var/lib/portage/world").read_text().split() == [WORLD_PKG]
    return root, env


@pytest.mark.parametrize("name", ["system", "world", "installed", "selected"])
@pytest.mark.parametrize("pretend", [False, True], ids=["real", "pretend"])
def test_unmerge_refuses_non_unmergeable_sets(
    emerge_binary, tmp_path, name, pretend
):
    root, env = _make_env(emerge_binary, tmp_path)
    before = _state(root)
    flags = ["--pretend"] if pretend else []
    rc, out = _emerge(emerge_binary, env, *flags, "-C", f"@{name}")
    assert rc == 1, out
    assert f"the given set '{name}'" in out, out
    assert "does not support unmerge operations" in out, out
    assert _state(root) == before, out
    assert (root / "usr/share/p1319sys/v").is_file(), out
    assert (root / "usr/share/p1319world/v").is_file(), out


def test_refused_set_beside_a_package_atom_removes_nothing(emerge_binary, tmp_path):
    root, env = _make_env(emerge_binary, tmp_path)
    before = _state(root)
    rc, out = _emerge(emerge_binary, env, "-C", "@system", WORLD_PKG)
    assert rc == 1, out
    assert "does not support unmerge operations" in out, out
    assert _state(root) == before, out


def test_custom_set_target_still_unmerges(emerge_binary, tmp_path):
    """Opposite: `-C @myset` works, and only removes the set's member."""
    root, env = _make_env(emerge_binary, tmp_path)
    sets_dir = tmp_path / "cfg/etc/portage/sets"
    sets_dir.mkdir(parents=True)
    (sets_dir / "myset").write_text(f"{WORLD_PKG}\n")
    rc, out = _emerge(emerge_binary, env, "-C", "@myset")
    assert rc == 0, out
    assert not _installed(root, "p1319world-1"), out
    assert not (root / "usr/share/p1319world/v").exists(), out
    assert _installed(root, "p1319sys-1"), out
    assert (root / "usr/share/p1319sys/v").is_file(), out


def test_named_system_member_still_unmerges_with_warning(emerge_binary, tmp_path):
    """Opposite: an explicit atom for a @system member warns but is allowed."""
    root, env = _make_env(emerge_binary, tmp_path)
    rc, out = _emerge(emerge_binary, env, "-C", SYS_PKG)
    assert rc == 0, out
    assert not _installed(root, "p1319sys-1"), out
    assert "is part of your system profile" in out, out
    assert _installed(root, "p1319world-1"), out
