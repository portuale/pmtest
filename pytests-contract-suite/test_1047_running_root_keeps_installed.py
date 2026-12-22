"""Backlog #1047: a package installed in the running root gets no row there.

`p1047app` needs `p1047lib` to build (`DEPEND`, running root) and to run
(`RDEPEND`, target `ROOT`). The running root already holds it, so the plan has
one `p1047lib` row, for the target.

Oracle: Portage 3.0.84 plans no running-root row for a `DEPEND` its running
root satisfies (`depgraph._add_pkg_deps`, `depend_root`); charter property 3.
"""

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _scenario,
)


def _install(root, pf):
    entry = root / "var/db/pkg" / CATEGORY / pf
    entry.mkdir(parents=True)
    for name, value in (
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("repository", "t1073"),
        ("CATEGORY", CATEGORY),
        ("PF", pf),
        ("COUNTER", "1"),
        ("CONTENTS", ""),
    ):
        (entry / name).write_text(value + "\n")


@pytest.mark.parametrize(
    "depend",
    [f"{CATEGORY}/p1047lib", f">={CATEGORY}/p1047lib-1"],
    ids=["same-atom", "other-atom"],
)
def test_an_installed_running_root_dependency_gets_no_row(
    emerge_binary, tmp_path, depend
):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1047lib", "1")
    _ebuild(repo, "p1047app", "1", f"{CATEGORY}/p1047lib")
    app = repo / CATEGORY / "p1047app" / "p1047app-1.ebuild"
    app.write_text(app.read_text() + f'DEPEND="{depend}"\n')
    cache = repo / "metadata/md5-cache" / CATEGORY / "p1047app-1"
    import hashlib

    lines = [
        line for line in cache.read_text().splitlines()
        if not line.startswith("_md5_=")
    ]
    lines += [f"DEPEND={depend}", f"_md5_={hashlib.md5(app.read_bytes()).hexdigest()}"]
    cache.write_text("\n".join(lines) + "\n")
    write_repo_categories(repo)
    running = tmp_path / "running"
    _install(running, "p1047lib-1")
    env["PORTAGE_RUNNING_ROOT"] = str(running)
    rc, out = _emerge(emerge_binary, env, "-p", f"{CATEGORY}/p1047app")
    assert rc == 0, out
    rows = [line for line in out.splitlines() if "p1047lib-1" in line]
    assert len(rows) == 1 and f" to {root}" in rows[0], out
