"""Backlog #1256: `emerge --resume --exclude` drops the excluded rows.

Portage 3.0.84 `depgraph.py` (`_loadResumeCommand`) skips a saved row when
`_frozen_config.excluded_pkgs` matches its package (built from `--exclude` in
`_frozen_depgraph_config`), before the graph is built. In the g8_resume
comparison, resuming a list holding `dev-libs/a-1` and `dev-libs/c-1` with
`--exclude=dev-libs/c` plans and merges only `dev-libs/a-1`.

Temporary roots and a generated repository. The oracle is the plan rows and
the installed database.
"""

import hashlib
import json

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _rows,
    _scenario,
)
from conftest import write_repo_categories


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


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1256a")
    _ebuild(repo, "p1256c")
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
                        for name in ("p1256a", "p1256c")
                    ],
                    "myopts": {},
                }
            }
        )
    )
    return root, env


def test_resume_exclude_drops_the_excluded_row(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, plan = _emerge(
        emerge_binary, env, "--resume", "--pretend", "--verbose",
        f"--exclude={CATEGORY}/p1256c",
    )
    assert rc == 0, plan
    rows = _rows(plan)
    assert any(f"{CATEGORY}/p1256a-1" in r for r in rows), plan
    assert not any(f"{CATEGORY}/p1256c-1" in r for r in rows), plan
    assert "is excluded by --exclude" in plan, plan

    rc, out = _emerge(
        emerge_binary, env, "--resume", f"--exclude={CATEGORY}/p1256c"
    )
    assert rc == 0, out
    assert _installed(root, "p1256a-1"), out
    assert not _installed(root, "p1256c-1"), out


def test_resume_exclude_accepts_a_bare_package_name(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, plan = _emerge(
        emerge_binary, env, "--resume", "--pretend", "--verbose",
        "--exclude=p1256c",
    )
    assert rc == 0, plan
    rows = _rows(plan)
    assert any(f"{CATEGORY}/p1256a-1" in r for r in rows), plan
    assert not any(f"{CATEGORY}/p1256c-1" in r for r in rows), plan


def test_resume_without_exclude_merges_both(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--resume")
    assert rc == 0, out
    assert _installed(root, "p1256a-1"), out
    assert _installed(root, "p1256c-1"), out
