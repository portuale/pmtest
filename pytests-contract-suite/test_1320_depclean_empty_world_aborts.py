"""Backlog #1320: `--depclean` aborts when the `@world` set is completely empty.

With an empty world file and no `@system` (and no `@profile`) packages,
depclean has no protection roots and would remove every installed package.
Portage 327efffc9 aborts in `_emerge/actions.py` (`_calc_depclean`,
`actions.py:1229-1263`): it prints `!!! You have no system list.`,
`!!! You have no world file.`, `!!! Your @world set is empty.` and
`!!! Aborting due to set configuration errors displayed above.` and returns
exit status 1 with an empty cleanlist. `@world` itself combines `@profile`,
`@selected` and `@system` (`cnf/sets/portage.conf`), so a non-empty `@system`
or world file keeps depclean working. The atlas scenario `g18_sel`
(`depclean-empty-world`) showed portuale removing everything while Portage
aborted (pinned 327efffc9, 2026-12-24). Charter property 1 requires a
depclean to keep what the installation still names.

Temporary roots and a generated repository. The oracle is the exit status,
the message words and the installed files and VDB entries.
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


def _state(root):
    paths = [p for top in ("var/db/pkg", "usr") for p in (root / top).rglob("*")]
    out = {
        str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
        for p in paths
    }
    world = root / "var/lib/portage/world"
    if world.exists():
        out["var/lib/portage/world"] = world.read_bytes()
    return out


def _prepare(tmp_path, names):
    root, env = _scenario(tmp_path)
    env["CLEAN_DELAY"] = "0"
    repo = tmp_path / "repo"
    for name in names:
        _ebuild(repo, name, "1")
    write_repo_categories(repo)
    return root, env


@pytest.mark.parametrize("pretend", [False, True], ids=["real", "pretend"])
def test_depclean_with_empty_world_and_no_system_aborts(
    emerge_binary, tmp_path, pretend
):
    root, env = _prepare(tmp_path, ["p1320a"])
    rc, out = _emerge(
        emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1320a-1"
    )
    assert rc == 0, out
    assert (root / "var/lib/portage/world").read_text() == ""
    assert not (tmp_path / "repo/profiles/default/packages").exists()
    before = _state(root)

    flags = ["--pretend"] if pretend else []
    rc, out = _emerge(emerge_binary, env, *flags, "--depclean")
    assert rc == 1, out
    assert "Your @world set is empty" in out, out
    assert "Aborting due to set configuration errors" in out, out
    assert _state(root) == before, out
    assert _installed(root, "p1320a-1"), out
    assert (root / "usr/share/p1320a/v").is_file(), out


def test_normal_depclean_still_removes_only_the_orphan(emerge_binary, tmp_path):
    """Opposite: a normal depclean keeps world members and removes orphans."""
    root, env = _prepare(tmp_path, ["p1320keep", "p1320orphan"])
    for args in (
        (f"={CATEGORY}/p1320keep-1",),
        ("--oneshot", "--nodeps", f"={CATEGORY}/p1320orphan-1"),
    ):
        rc, out = _emerge(emerge_binary, env, *args)
        assert rc == 0, out
    assert (root / "var/lib/portage/world").read_text().split() == [
        f"{CATEGORY}/p1320keep"
    ]

    rc, out = _emerge(emerge_binary, env, "--depclean")
    assert rc == 0, out
    assert "Your @world set is empty" not in out, out
    assert _installed(root, "p1320keep-1"), out
    assert (root / "usr/share/p1320keep/v").is_file(), out
    assert not _installed(root, "p1320orphan-1"), out
    assert not (root / "usr/share/p1320orphan/v").exists(), out


def test_depclean_with_system_root_and_empty_world_file_still_works(
    emerge_binary, tmp_path
):
    """Opposite: empty world file but a non-empty `@system` does not abort."""
    root, env = _prepare(tmp_path, ["p1320sys", "p1320orphan"])
    (tmp_path / "repo/profiles/default/packages").write_text(
        f"*{CATEGORY}/p1320sys\n"
    )
    for name in ("p1320sys", "p1320orphan"):
        rc, out = _emerge(
            emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/{name}-1"
        )
        assert rc == 0, out
    assert (root / "var/lib/portage/world").read_text() == ""

    rc, out = _emerge(emerge_binary, env, "--depclean")
    assert rc == 0, out
    assert "Your @world set is empty" not in out, out
    assert _installed(root, "p1320sys-1"), out
    assert not _installed(root, "p1320orphan-1"), out
