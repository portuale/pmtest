"""Backlog #1368: `ebuild <file> compile` checks REQUIRED_USE.

A forbidden flag combination was built. Expected behaviour from PMS 8.3.4 /
EAPI 8: an ebuild whose REQUIRED_USE is unsatisfied must not run its phases.
Portage 327efffc9 (atlas scenario `g23_requse`, row 163, 2026-12-25) refuses
`ebuild <file> compile` with exit 1 and the `REQUIRED_USE` constraints text,
both with and without a `metadata/md5-cache` entry; a satisfying USE compiles.

Temporary roots and a generated repository. The oracle is the exit status, the
message and whether the compile phase wrote its marker.
"""

import hashlib
import subprocess

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _scenario

NAME = "t1368"
PF = f"{NAME}-1"
EBUILD = (
    'EAPI=8\nDESCRIPTION="t1368"\nSLOT="0"\nKEYWORDS="amd64"\n'
    'IUSE="x"\nREQUIRED_USE="x"\nS="${WORKDIR}"\n'
    'src_compile() { echo built > "${WORKDIR}/built"; }\n'
)


def _setup(tmp_path, cache, use=None):
    _, env = _scenario(tmp_path)
    if use is not None:
        env["USE"] = use
    repo = tmp_path / "repo"
    ebuild = repo / CATEGORY / NAME / f"{PF}.ebuild"
    ebuild.parent.mkdir(parents=True, exist_ok=True)
    ebuild.write_text(EBUILD)
    if cache:
        entry = repo / "metadata/md5-cache" / CATEGORY / PF
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_text(
            "DEFINED_PHASES=compile\nDESCRIPTION=t1368\nEAPI=8\nIUSE=x\n"
            "KEYWORDS=amd64\nREQUIRED_USE=x\nSLOT=0\n"
            f"_md5_={hashlib.md5(EBUILD.encode()).hexdigest()}\n"
        )
    write_repo_categories(repo)
    return env, ebuild


def _run(ebuild_binary, env, ebuild, *args):
    return subprocess.run(
        [str(ebuild_binary), str(ebuild), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@pytest.mark.parametrize(
    "cache", [False, True], ids=["no-md5-cache", "with-md5-cache"]
)
def test_compile_refuses_unsatisfied_required_use(ebuild_binary, tmp_path, cache):
    env, ebuild = _setup(tmp_path, cache)
    manifest = _run(ebuild_binary, env, ebuild, "manifest")
    assert manifest.returncode == 0, manifest.stdout + manifest.stderr
    result = _run(ebuild_binary, env, ebuild, "compile")
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "The following REQUIRED_USE flag constraints are unsatisfied:" in out, out
    assert "\n    x\n" in out, out
    marker = tmp_path / "pt/portage" / CATEGORY / PF / "work/built"
    assert not marker.exists(), out


def test_compile_runs_when_required_use_is_satisfied(ebuild_binary, tmp_path):
    env, ebuild = _setup(tmp_path, cache=True, use="x")
    manifest = _run(ebuild_binary, env, ebuild, "manifest")
    assert manifest.returncode == 0, manifest.stdout + manifest.stderr
    result = _run(ebuild_binary, env, ebuild, "compile")
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    marker = tmp_path / "pt/portage" / CATEGORY / PF / "work/built"
    assert marker.read_text() == "built\n", out


def test_emerge_still_refuses_unsatisfied_required_use(emerge_binary, tmp_path):
    env, _ = _setup(tmp_path, cache=True)
    result = subprocess.run(
        [str(emerge_binary), "=dev-libs/t1368-1", "--color=n"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "REQUIRED_USE" in out, out
