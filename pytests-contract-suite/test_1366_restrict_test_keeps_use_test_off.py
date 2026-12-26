"""Backlog #1366: `RESTRICT=test` with `FEATURES=test` leaves `USE=test` off.

Expected values:
- Portage's `lib/portage/package/ebuild/config.py` `setcpv` (the
  `restrict_test` branch, ~2154-2200): when the evaluated `RESTRICT` contains
  `test` and the package's `FEATURES` has `test`, `-test` is added to the
  `pkginternal` USE tier, so `features`' `test` drops out. `ALLOW_TEST=all`
  and the `test_network`/`network` and `test_privileged`/`privileged` pairs
  lift the restriction.
- The atlas scenarios `g23_testdeps` (runs 1 and 2) and `g23_test` (run 1)
  run with Portage 327efffc9 on 2026-12-25: with `RESTRICT=test` the plan
  shows `dev-libs/a-1 ... USE="-test"` and pulls no `test?` dependency; an
  unsatisfiable `test?` dependency is not reported, the install sees
  `usex test` false, and the VDB `USE` is empty.

Temporary roots and a generated repository. The oracle is the plan rows, the
exit status, the phase output and the installed database.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _scenario,
)

NAME = "p1366a"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"


def _add_ebuild(repo, name, *, iuse="", depend="", restrict="", properties="", body=""):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'IUSE="{iuse}"\nDEPEND="{depend}"\nRESTRICT="{restrict}"\n'
        f'PROPERTIES="{properties}"\nS="${{WORKDIR}}"\n{body}\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        "DEFINED_PHASES=install\n"
        f"DEPEND={depend}\nDESCRIPTION={pf}\nEAPI=8\nIUSE={iuse}\n"
        "KEYWORDS=amd64\n"
        f"PROPERTIES={properties}\nRESTRICT={restrict}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    body = (
        'src_install() {\n'
        '\techo "@@ install usex=$(usex test yes no)"\n'
        '\tinsinto /usr/share/${PN}\n'
        '\techo ok > x\n'
        '\tdoins x\n'
        '}\n'
    )
    _add_ebuild(repo, "p1366dep")
    _add_ebuild(
        repo,
        NAME,
        iuse="test",
        depend="test? ( dev-libs/p1366dep )",
        restrict="test",
        body=body,
    )
    _add_ebuild(
        repo,
        "p1366missing",
        iuse="test",
        depend="test? ( dev-libs/nothere )",
        restrict="test",
        body=body,
    )
    _add_ebuild(
        repo,
        "p1366free",
        iuse="test",
        depend="test? ( dev-libs/p1366dep )",
        body=body,
    )
    write_repo_categories(repo)
    conf = tmp_path / "cfg/etc/portage/make.conf"
    conf.write_text(conf.read_text().replace('FEATURES="', 'FEATURES="test ', 1))
    return root, env


def test_restricted_package_plan_keeps_use_test_off_and_pulls_no_test_dep(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--pretend", "--verbose", ATOM)
    assert rc == 0, out
    rows = [line for line in out.splitlines() if line.startswith("[ebuild")]
    assert any(PF in row and 'USE="-test"' in row for row in rows), out
    assert not any("p1366dep-1" in row for row in rows), out


def test_restricted_package_does_not_want_an_unsatisfiable_test_dep(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--pretend", "--verbose", f"={CATEGORY}/p1366missing-1"
    )
    assert rc == 0, out
    assert "dev-libs/nothere" not in out, out
    assert "p1366missing-1" in out, out


@pytest.mark.parametrize("shell", ["bash", "brush"])
def test_restricted_package_installs_with_test_use_off(emerge_binary, tmp_path, shell):
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--shell", shell, "--oneshot", ATOM)
    assert rc == 0, out
    assert "@@ install usex=no" in out, out
    use = (root / "var/db/pkg" / CATEGORY / PF / "USE").read_text().split()
    assert use == [], out


def test_unrestricted_package_keeps_test_and_pulls_the_dep(emerge_binary, tmp_path):
    """Opposite: without `RESTRICT=test`, `FEATURES=test` enables `USE=test`
    and its `test?` dependency."""
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--pretend", "--verbose", f"={CATEGORY}/p1366free-1")
    assert rc == 0, out
    rows = [line for line in out.splitlines() if line.startswith("[ebuild")]
    assert any("p1366free-1" in row and 'USE="test"' in row for row in rows), out
    assert any("p1366dep-1" in row for row in rows), out
