"""Backlog #1257: `emerge --resume` orders the saved rows again.

Portage 3.0.84 `depgraph.py` (`_loadResumeCommand`) adds the loaded tasks to a
depgraph and calls `altlist()`, so the merge order is serialised afresh from
the dependencies in the tree today. In the g8_resume comparison the saved list
`dev-libs/a-1`, `dev-libs/c-1` where `a` DEPENDs on `c` is planned and merged
`c` first. A saved order that is already legal, and any `--nodeps` run, keep
the saved order.

Temporary roots and a generated repository. The oracle is the plan rows, the
merge order and the installed database.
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


def _setup(tmp_path, *pkgs):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1257a", DEPEND=f"c/p1257c")
    _ebuild(repo, "p1257c")
    write_repo_categories(repo)
    mtimedb = root / "var/cache/edb/mtimedb"
    mtimedb.parent.mkdir(parents=True, exist_ok=True)
    mtimedb.write_text(
        json.dumps(
            {
                "resume": {
                    "favorites": [],
                    "mergelist": [
                        ["ebuild", f"{root}/", f"{CATEGORY}/{name}-1", "merge"]
                        for name in pkgs
                    ],
                    "myopts": {},
                }
            }
        )
    )
    return root, env


def test_resume_orders_a_dependency_first(emerge_binary, tmp_path):
    root, env = _setup(tmp_path, "p1257a", "p1257c")
    rc, plan = _emerge(emerge_binary, env, "--resume", "--pretend", "--verbose")
    assert rc == 0, plan
    rows = _rows(plan)
    a = next(i for i, r in enumerate(rows) if f"{CATEGORY}/p1257a-1" in r)
    c = next(i for i, r in enumerate(rows) if f"{CATEGORY}/p1257c-1" in r)
    assert c < a, plan

    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 0, out
    assert _installed(root, "p1257a-1") and _installed(root, "p1257c-1"), out
    assert out.index(f"{CATEGORY}/p1257c-1") < out.index(f"{CATEGORY}/p1257a-1"), out


def test_resume_keeps_a_legal_saved_order(emerge_binary, tmp_path):
    root, env = _setup(tmp_path, "p1257c", "p1257a")
    rc, plan = _emerge(emerge_binary, env, "--resume", "--pretend", "--verbose")
    assert rc == 0, plan
    rows = _rows(plan)
    a = next(i for i, r in enumerate(rows) if f"{CATEGORY}/p1257a-1" in r)
    c = next(i for i, r in enumerate(rows) if f"{CATEGORY}/p1257c-1" in r)
    assert c < a, plan


def test_resume_nodeps_keeps_the_saved_order(emerge_binary, tmp_path):
    root, env = _setup(tmp_path, "p1257a", "p1257c")
    rc, plan = _emerge(
        emerge_binary, env, "--resume", "--pretend", "--verbose", "--nodeps"
    )
    assert rc == 0, plan
    rows = _rows(plan)
    a = next(i for i, r in enumerate(rows) if f"{CATEGORY}/p1257a-1" in r)
    c = next(i for i, r in enumerate(rows) if f"{CATEGORY}/p1257c-1" in r)
    assert a < c, plan
