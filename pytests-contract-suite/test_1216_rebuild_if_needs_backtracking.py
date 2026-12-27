"""Backlog #1216: `--backtrack=0` refuses a `--rebuild-if-*` rebuild instead
of silently dropping it and exiting 0.

Expected behaviour, from Portage 3.0.84 (`g4_rebuild` atlas case,
2026-12-24): the `@world` update needs a restart to rebuild `dev-libs/b`,
and with no backtracking budget the run fails (rc 1). This port fails too,
saying why; with a backtrack budget the rebuild is planned, and an excluded
or unneeded rebuild still succeeds.
"""

import hashlib
import os
import subprocess

import pytest

CATEGORY = "dev-libs"


def _ebuild(repo, name, depend=""):
    package, version = name.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\nRDEPEND="{depend}"\n'
    )
    pkg = repo / CATEGORY / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDEPEND={depend}\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={depend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, depend=""):
    vdb = root / "var/db/pkg" / CATEGORY / name
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", CATEGORY),
        ("PF", name),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("DEPEND", depend),
        ("RDEPEND", depend),
        ("USE", ""),
        ("repository", "t1216"),
    ):
        (vdb / key).write_text(value + "\n")


def _env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1216\n")
    (repo / "profiles/categories").write_text(f"{CATEGORY}\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1216\n\n[t1216]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "c-1")
    _ebuild(repo, "c-2")
    _ebuild(repo, "b-1", f"{CATEGORY}/c")
    _installed(root, "c-1")
    _installed(root, "b-1", f"{CATEGORY}/c")
    runtime = root / "var/lib/portage"
    runtime.mkdir(parents=True)
    (runtime / "world").write_text(f"{CATEGORY}/b\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _run(env, emerge_binary, *args):
    result = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    return (
        result.returncode,
        result.stdout + result.stderr,
        [l for l in result.stdout.splitlines() if l.startswith(("[ebuild", "[binary"))],
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_backtrack_zero_fails_and_names_the_rebuild(emerge_binary, tmp_path, solver):
    env = _env(tmp_path)
    rc, out, _rows = _run(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        "--rebuild-if-unbuilt",
        "--backtrack=0",
        "@world",
    )
    assert rc == 1, out
    assert f"{CATEGORY}/b" in out, out
    assert "--backtrack=0" in out, out
    assert "rebuild" in out.lower(), out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_with_a_backtrack_budget_the_rebuild_is_planned(emerge_binary, tmp_path, solver):
    env = _env(tmp_path)
    rc, out, rows = _run(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        "--rebuild-if-unbuilt",
        "@world",
    )
    assert rc == 0, out
    assert len(rows) == 2, out
    assert rows[0].startswith("[ebuild") and f"{CATEGORY}/c-2" in rows[0], out
    assert rows[1].startswith("[ebuild") and f"{CATEGORY}/b-1" in rows[1], out
    assert "rR" in rows[1], out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_an_excluded_rebuild_still_succeeds_at_backtrack_zero(
    emerge_binary, tmp_path, solver
):
    env = _env(tmp_path)
    rc, out, rows = _run(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        "--rebuild-if-unbuilt",
        "--backtrack=0",
        f"--rebuild-exclude={CATEGORY}/b",
        "@world",
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild") and f"{CATEGORY}/c-2" in rows[0], out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_without_the_flag_backtrack_zero_still_upgrades(emerge_binary, tmp_path, solver):
    env = _env(tmp_path)
    rc, out, rows = _run(
        env,
        emerge_binary,
        *solver,
        "--update",
        "--deep",
        "--backtrack=0",
        "@world",
    )
    assert rc == 0, out
    assert len(rows) == 1, out
    assert rows[0].startswith("[ebuild") and f"{CATEGORY}/c-2" in rows[0], out
