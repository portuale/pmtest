"""Backlog #1380: a failure in the depend phase is reported.

A `depend` phase failure (an unfound eclass, a `die`) left the package out of
the candidate list without a word: `emerge -u` and `emerge -pu @world` exited 0
silent, and an explicit request failed only with "there are no ebuilds to
satisfy". Portage 327efffc9 (atlas scenario `g23_metafail`, row 175,
2026-12-25) prints the package's `ERROR: ... failed (depend phase)` block and
still exits 0 for the update/pretend runs; a request that needs the package
fails. Expected value from that premise and charter property 5: every error
names the package and says what can be done.

Temporary roots and a generated repository. The oracle is the exit status and
the package name in the output.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario


def _write(repo, name, version, body="", rdepend="", cache=True):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n{body}\n'
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    if cache:
        entry = repo / "metadata/md5-cache" / CATEGORY / pf
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(
            f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
            f"RDEPEND={rdepend}\nSLOT=0\n"
            f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
        )


def _upgrade_case(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write(repo, "t1380a", "1")
    _write(repo, "t1380a", "2", body="inherit nosuch", cache=False)
    write_repo_categories(repo)
    return root, env, repo


def _failed(out, cpv):
    return f"depend phase failed for {cpv}" in out


@pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)
def test_update_reports_the_depend_failure(emerge_binary, tmp_path, solver):
    root, env, _ = _upgrade_case(tmp_path)
    rc, out = _emerge(emerge_binary, env, *solver, "--oneshot", "=dev-libs/t1380a-1")
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text("dev-libs/t1380a\n")

    rc, out = _emerge(emerge_binary, env, *solver, "-u", "dev-libs/t1380a", "--color=n")
    assert rc == 0, out
    assert _failed(out, "dev-libs/t1380a-2"), out

    rc, out = _emerge(emerge_binary, env, *solver, "-pu", "@world", "--color=n")
    assert rc == 0, out
    assert _failed(out, "dev-libs/t1380a-2"), out


def test_explicit_broken_request_fails_with_the_package_name(emerge_binary, tmp_path):
    _, env, _ = _upgrade_case(tmp_path)
    rc, out = _emerge(emerge_binary, env, "=dev-libs/t1380a-2", "--color=n")
    assert rc != 0, out
    assert _failed(out, "dev-libs/t1380a-2"), out


def test_dependency_depend_failure_is_reported(emerge_binary, tmp_path):
    _, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write(repo, "t1380c", "1", body='die "boom global"', cache=False)
    _write(repo, "t1380b", "1", rdepend="dev-libs/t1380c")
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "dev-libs/t1380b", "--color=n")
    assert rc != 0, out
    assert _failed(out, "dev-libs/t1380c-1"), out


def test_valid_update_still_plans_without_a_failure_report(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write(repo, "t1380ok", "1")
    _write(repo, "t1380ok", "2")
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "--oneshot", "=dev-libs/t1380ok-1")
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text("dev-libs/t1380ok\n")
    rc, out = _emerge(emerge_binary, env, "-pu", "@world", "--color=n")
    assert rc == 0, out
    assert "dev-libs/t1380ok-2" in out, out
    assert "depend phase failed" not in out, out
