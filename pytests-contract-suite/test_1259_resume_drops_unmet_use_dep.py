"""Backlog #1259: `emerge --resume` drops a row whose USE dependency is unmet.

Portage 3.0.84 `depgraph._resume_depgraph` re-checks the saved rows: a row in
the list whose dependency `dev-libs/b[foo]` is not served by the other row
(`dev-libs/b-1` built with `foo` off, no installed copy) is dropped under
"One or more packages have been dropped due to masking or unsatisfied
dependencies", naming `dev-libs/a-1` and the atom. When `foo` is enabled the
row stays.

Temporary roots and a generated repository. The oracle is the plan rows, the
notice and the installed database.
"""

import hashlib
import json

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _rows,
    _scenario,
)

DROPPED = "masking or unsatisfied dependencies:"


def _ebuild(repo, name, **keys):
    pf = f"{name}-1"
    keys = {k: v.replace("c/", f"{CATEGORY}/") for k, v in keys.items()}
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        + "".join(f'{k}="{v}"\n' for k, v in keys.items())
        + "S=${WORKDIR}\n"
        "src_install() {\n\tdodir /usr/share/${PN}\n"
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n}\n'
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        "DEFINED_PHASES=install\n"
        f"DESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        + "".join(f"{k}={v}\n" for k, v in keys.items())
        + f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path, foo_on=False):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1259b", IUSE="foo")
    _ebuild(repo, "p1259a", RDEPEND="c/p1259b[foo]")
    write_repo_categories(repo)
    if foo_on:
        (tmp_path / "cfg/etc/portage/package.use").write_text(
            f"{CATEGORY}/p1259b foo\n"
        )
    mtimedb = root / "var/cache/edb/mtimedb"
    mtimedb.parent.mkdir(parents=True, exist_ok=True)
    mtimedb.write_text(
        json.dumps(
            {
                "resume": {
                    "favorites": [],
                    "mergelist": [
                        ["ebuild", f"{root}/", f"{CATEGORY}/{name}-1", "merge"]
                        for name in ("p1259b", "p1259a")
                    ],
                    "myopts": {},
                }
            }
        )
    )
    return root, env


def test_resume_drops_the_row_whose_use_dependency_is_unmet(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path)
    rc, plan = _emerge(emerge_binary, env, "--resume", "--pretend", "--verbose")
    assert rc == 0, plan
    assert DROPPED in plan, plan
    assert f"{CATEGORY}/p1259a-1 requires {CATEGORY}/p1259b[foo]" in plan, plan
    rows = _rows(plan)
    assert any(f"{CATEGORY}/p1259b-1" in r for r in rows), plan
    assert not any(f"{CATEGORY}/p1259a-1" in r for r in rows), plan

    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 0, out
    assert _installed(root, "p1259b-1"), out
    assert not _installed(root, "p1259a-1"), out


def test_resume_keeps_both_rows_when_the_flag_is_enabled(emerge_binary, tmp_path):
    root, env = _setup(tmp_path, foo_on=True)
    rc, plan = _emerge(emerge_binary, env, "--resume", "--pretend", "--verbose")
    assert rc == 0, plan
    assert DROPPED not in plan, plan
    rows = _rows(plan)
    assert any(f"{CATEGORY}/p1259b-1" in r for r in rows), plan
    assert any(f"{CATEGORY}/p1259a-1" in r for r in rows), plan
