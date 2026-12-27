"""Backlog #1429: `emerge --config name:slot` configures the matching slot.

Portage 327efffc9 `_emerge/actions.py` (`action_config`) matches the atom
through `vartree.dbapi.match`, whose `dep_expand` (`dbapi/dep_expand.py`)
qualifies a category-less atom (keeping its slot) and then matches it against
the installed database. The atlas scenario `g25_askno` (run 2026-12-25) showed
Portage configuring `dev-libs/c-2` (SLOT=2) for `emerge --config c:2` while
Portuale printed `No packages found.` and exited 0.

The opposites are the qualified `dev-libs/name:slot` form and a slot no
installed package has (`No packages found.`, exit 0, as Portage does).

Temporary roots and a generated repository. The oracle is the exit status,
the `Configuring pkg...` line and each `pkg_config`'s output marker.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

NAME = "p1429c"
PKG = f"{CATEGORY}/{NAME}"


def _write_ebuild(repo, name, version, slot, marker):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        "src_install() {\n"
        '\tdodir /usr/share/${PN}-${SLOT}\n'
        '\techo x > "${ED}/usr/share/${PN}-${SLOT}/v" || die\n'
        "}\n"
        f'pkg_config() {{ einfo {marker}; }}\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install config\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path, emerge_binary):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, NAME, "1", "0", "configured-one")
    _write_ebuild(repo, NAME, "2", "2", "configured-two")
    write_repo_categories(repo)
    for version in ("1", "2"):
        rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-{version}")
        assert rc == 0, out
    return root, env


def test_short_name_with_slot_configures_that_slot(emerge_binary, tmp_path):
    _root, env = _setup(tmp_path, emerge_binary)
    rc, out = _emerge(emerge_binary, env, "--config", f"{NAME}:2")
    assert rc == 0, out
    assert "Configuring pkg..." in out, out
    assert "configured-two" in out, out
    assert "configured-one" not in out, out


def test_qualified_name_with_slot_configures_that_slot(emerge_binary, tmp_path):
    """Opposite: the category-qualified form selects the same slot."""
    _root, env = _setup(tmp_path, emerge_binary)
    rc, out = _emerge(emerge_binary, env, "--config", f"{PKG}:0")
    assert rc == 0, out
    assert "Configuring pkg..." in out, out
    assert "configured-one" in out, out
    assert "configured-two" not in out, out


def test_unknown_slot_reports_no_packages_and_exits_zero(emerge_binary, tmp_path):
    """Opposite: no installed package has slot 3, so Portage exits 0."""
    _root, env = _setup(tmp_path, emerge_binary)
    rc, out = _emerge(emerge_binary, env, "--config", f"{NAME}:3")
    assert rc == 0, out
    assert "No packages found." in out, out
    assert "Configuring pkg..." not in out, out
