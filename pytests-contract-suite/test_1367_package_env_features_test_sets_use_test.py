"""Backlog #1367: `FEATURES=test` from `package.env` sets `USE=test`.

Expected values:
- Portage's `lib/portage/package/ebuild/config.py` `setcpv` (~2127-2136)
  reads `self.features` after `package.env` has layered its `FEATURES=` onto
  the package, appends `test` to the `features` USE tier when it contains
  `test`, and drops it when a per-package `FEATURES="-test"` cancels the
  global value. The `features` tier sits between `repo` and `pkginternal`,
  so the user `package.use` later in `USE_ORDER` still wins.
- The atlas scenario `g23_test` (runs 10 and 11) with Portage 327efffc9 on
  2026-12-25: `package.env` `FEATURES=test` runs the test phase, sets
  `usex test` true and records `USE=test` in the VDB; `FEATURES="-test"`
  over global `FEATURES=test` leaves `usex test` false and the VDB `USE`
  empty. The control run 4 (`package.use -test`) keeps `test` off.

Temporary roots and a generated repository. The oracle is the plan rows,
the exit status, the phase output and the installed database.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _scenario,
)

NAME = "p1367a"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"


def _add_ebuild(repo, name, *, iuse="", depend="", body=""):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'IUSE="{iuse}"\nDEPEND="{depend}"\nS="${{WORKDIR}}"\n{body}\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        "DEFINED_PHASES=install test\n"
        f"DEPEND={depend}\nDESCRIPTION={pf}\nEAPI=8\nIUSE={iuse}\n"
        "KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


BODY = (
    'src_test() { echo "@@ test runs"; }\n'
    'src_install() {\n'
    '\techo "@@ install usetest=$(usex test yes no)"\n'
    '\tinsinto /usr/share/${PN}\n'
    '\techo ok > x\n'
    '\tdoins x\n'
    '}\n'
)


def _setup(tmp_path, *, global_test=False):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _add_ebuild(repo, "p1367dep")
    _add_ebuild(
        repo,
        NAME,
        iuse="test",
        depend="test? ( dev-libs/p1367dep )",
        body=BODY,
    )
    write_repo_categories(repo)
    if global_test:
        conf = tmp_path / "cfg/etc/portage/make.conf"
        conf.write_text(conf.read_text().replace('FEATURES="', 'FEATURES="test ', 1))
    portage_dir = tmp_path / "cfg/etc/portage"
    (portage_dir / "env").mkdir(parents=True, exist_ok=True)
    (portage_dir / "package.env").write_text(f"dev-libs/{NAME} p1367env\n")
    (portage_dir / "env/p1367env").write_text('FEATURES="test"\n')
    return root, env, portage_dir


def test_package_env_features_test_sets_test_use_and_pulls_the_test_dep(
    emerge_binary, tmp_path
):
    root, env, _ = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--pretend", "--verbose", ATOM)
    assert rc == 0, out
    rows = [line for line in out.splitlines() if line.startswith("[ebuild")]
    assert any(PF in row and 'USE="test"' in row for row in rows), out
    assert any("p1367dep-1" in row for row in rows), out


@pytest.mark.parametrize("shell", ["bash", "brush"])
def test_package_env_features_test_builds_with_test_use(emerge_binary, tmp_path, shell):
    root, env, _ = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--shell", shell, "--oneshot", ATOM)
    assert rc == 0, out
    assert "@@ test runs" in out, out
    assert "@@ install usetest=yes" in out, out
    use = (root / "var/db/pkg" / CATEGORY / PF / "USE").read_text().split()
    assert use == ["test"], out


def test_package_env_features_minus_test_removes_the_global_test_flag(
    emerge_binary, tmp_path
):
    """Opposite: global `FEATURES=test` with a matched package.env
    `FEATURES="-test"` leaves `USE=test` off and pulls no test dependency."""
    root, env, portage_dir = _setup(tmp_path, global_test=True)
    (portage_dir / "env/p1367env").write_text('FEATURES="-test"\n')
    rc, out = _emerge(emerge_binary, env, "--pretend", "--verbose", ATOM)
    assert rc == 0, out
    rows = [line for line in out.splitlines() if line.startswith("[ebuild")]
    assert any(PF in row and 'USE="-test"' in row for row in rows), out
    assert not any("p1367dep-1" in row for row in rows), out


def test_user_package_use_minus_test_still_wins_over_feature_test(
    emerge_binary, tmp_path
):
    """Opposite: a `package.use` `-test` line sits above the `features`
    USE tier and keeps `USE=test` off."""
    root, env, portage_dir = _setup(tmp_path)
    (portage_dir / "package.use").write_text(f"dev-libs/{NAME} -test\n")
    rc, out = _emerge(emerge_binary, env, "--pretend", "--verbose", ATOM)
    assert rc == 0, out
    rows = [line for line in out.splitlines() if line.startswith("[ebuild")]
    assert any(PF in row and 'USE="-test"' in row for row in rows), out
    assert not any("p1367dep-1" in row for row in rows), out
