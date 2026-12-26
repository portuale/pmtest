"""Backlog #1412: `sys-apps/portage` is self-protected only for `ROOT=/`.

Portage 327efffc9 protects `sys-apps/portage` in `_emerge/unmerge.py`
(`_unmerge_display`) only when `root_config.root == "/"`. In another ROOT
the package is an ordinary candidate, so `--depclean` selects it, counts it
in `Number to remove`, and removes it; `--unmerge` selects it too. The
atlas scenario `g25_depclean` run in a foreign ROOT showed portuale moving
it to `protected` and still counting it. Charter property 2 requires what
the plan says is removed to be what is removed.

Temporary roots and a generated repository. The oracle is the exit status,
the selection output and the installed VDB entries.
"""

import hashlib

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

PORTAGE_VDB = "var/db/pkg/sys-apps/portage-1"


def _add_portage_ebuild(repo):
    """A `sys-apps/portage-1` ebuild plus its md5-cache entry."""
    text = (
        'EAPI=8\nDESCRIPTION="portage"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/portage\n"
        '\techo ${PV} > "${ED}"/usr/share/portage/v || die\n'
        "}\n"
    )
    pkg = repo / "sys-apps" / "portage"
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / "portage-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/sys-apps"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / "portage-1").write_text(
        "DEFINED_PHASES=install\nDESCRIPTION=portage\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)


def _prepare(emerge_binary, tmp_path, world=("dev-libs/p1073sens",)):
    root, env = _scenario(tmp_path)
    _add_portage_ebuild(tmp_path / "repo")
    rc, out = _emerge(
        emerge_binary,
        env,
        "--oneshot",
        "--nodeps",
        f"={CATEGORY}/p1073sens-1",
        f"={CATEGORY}/p1073qt-1",
        "=sys-apps/portage-1",
    )
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text("".join(a + "\n" for a in world))
    return root, env


def test_foreign_root_depclean_selects_removes_and_counts_portage(
    emerge_binary, tmp_path
):
    root, env = _prepare(emerge_binary, tmp_path)

    rc, out = _emerge(emerge_binary, env, "--depclean", "--pretend")
    assert rc == 0, out
    assert "Not unmerging package sys-apps/portage" not in out, out
    selected = out.split("All selected packages:")[1].splitlines()[0]
    assert "=sys-apps/portage-1" in selected, out
    assert "=dev-libs/p1073qt-1" in selected, out
    assert "Number to remove:     2" in out, out

    rc, out = _emerge(emerge_binary, env, "--depclean")
    assert rc == 0, out
    assert "Number removed:       2" in out, out
    assert not (root / PORTAGE_VDB).exists(), out
    assert not (root / "usr/share/portage/v").exists(), out
    assert not _installed(root, "p1073qt-1"), out
    assert _installed(root, "p1073sens-1"), out


def test_foreign_root_unmerge_selects_portage(emerge_binary, tmp_path):
    root, env = _prepare(emerge_binary, tmp_path)

    rc, out = _emerge(emerge_binary, env, "--unmerge", "--pretend", "sys-apps/portage")
    assert rc == 0, out
    assert "All selected packages: =sys-apps/portage-1" in out, out
    assert "Not unmerging package sys-apps/portage" not in out, out
    assert (root / PORTAGE_VDB).is_dir(), out


def test_world_portage_is_still_kept_in_a_foreign_root(emerge_binary, tmp_path):
    """Opposite: world membership still protects `sys-apps/portage`."""
    root, env = _prepare(
        emerge_binary, tmp_path, world=("sys-apps/portage", f"{CATEGORY}/p1073sens")
    )

    rc, out = _emerge(emerge_binary, env, "--depclean", "--pretend")
    assert rc == 0, out
    assert "Number to remove:     1" in out, out
    assert "=sys-apps/portage-1" not in out.split("All selected packages:")[1], out
    assert (root / PORTAGE_VDB).is_dir(), out
