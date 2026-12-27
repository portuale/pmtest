"""Backlog #1222: a binary consumer's stale `:=` binding is solved in one
backtrack.

Expected behaviour, from Portage 3.0.84 `_slot_conflict_backtrack_abi` and
`_slot_operator_update_probe` (`lib/_emerge/depgraph.py`): the binary
`dev-libs/p-1` built against `dev-libs/a:0/1=` gives way to its ebuild, which
binds `dev-libs/a:=`, so `dev-libs/a-2` (0/2) merges and `p-1` is built from
source alongside it within `--backtrack=1`. The fixture is `g1_abi_binary`
run with `/usr/bin/emerge` 3.0.84 (2026-12-24); the installed-parent control
is `g1_abi_binary_ctl`.
"""

import hashlib
import os
import subprocess

import pytest

CATEGORY = "dev-libs"


def _ebuild(repo, name, version, slot="0", depend="", rdepend=""):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\nRDEPEND="{rdepend}"\n'
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDEPEND={depend}\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, version, slot="0", depend="", rdepend=""):
    pf = f"{name}-{version}"
    vdb = root / "var/db/pkg" / CATEGORY / pf
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", CATEGORY),
        ("PF", pf),
        ("SLOT", slot),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("DEPEND", depend),
        ("RDEPEND", rdepend),
        ("USE", ""),
        ("repository", "t1222"),
    ):
        (vdb / key).write_text(value + "\n")


def _packages_index(pkgdir, entries):
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(entries)]
    for name, version, slot, depend, rdepend in entries:
        blocks.append(
            f"CPV: {CATEGORY}/{name}-{version}\nDEFINED_PHASES: -\n"
            f"DESCRIPTION: {name}-{version}\nEAPI: 8\nIUSE:\n"
            f"KEYWORDS: amd64\nDEPEND: {depend}\nRDEPEND: {rdepend}\n"
            f"REPO: t1222\nSLOT: {slot}\nUSE:\nBUILD_ID: 1\nBUILD_TIME: 1\n"
        )
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _env(tmp_path, *, binaries, installed):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1222\n")
    (repo / "profiles/categories").write_text(f"{CATEGORY}\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1222\n\n[t1222]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()
    _ebuild(repo, "a", "1", slot="0/1")
    _ebuild(repo, "a", "2", slot="0/2")
    _ebuild(repo, "p", "1", depend=f"{CATEGORY}/a:=", rdepend=f"{CATEGORY}/a:=")
    _ebuild(repo, "q", "1", rdepend=f">={CATEGORY}/a-2")
    if binaries:
        _packages_index(
            pkgdir,
            [
                ("p", "1", "0", f"{CATEGORY}/a:0/1=", f"{CATEGORY}/a:0/1="),
                ("a", "1", "0/1", "", ""),
            ],
        )
    for args in installed:
        _installed(root, *args)
    runtime = root / "var/lib/portage"
    runtime.mkdir(parents=True)
    (runtime / "world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(pkgdir)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _rows(env, emerge_binary, *args):
    result = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    out = result.stdout + result.stderr
    return result.returncode, out, [
        line for line in result.stdout.splitlines() if line.startswith("[")
    ]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_binary_consumer_is_solved_within_one_backtrack(
    emerge_binary, tmp_path, solver
):
    env = _env(tmp_path, binaries=True, installed=[])
    rc, out, rows = _rows(
        env,
        emerge_binary,
        *solver,
        "--usepkg",
        "--backtrack=1",
        f"{CATEGORY}/q",
        f"{CATEGORY}/p",
    )
    assert rc == 0, out
    assert len(rows) == 3, out
    assert all(row.startswith("[ebuild") for row in rows), out
    joined = "\n".join(rows)
    for cpv in (f"{CATEGORY}/a-2", f"{CATEGORY}/q-1", f"{CATEGORY}/p-1"):
        assert cpv in joined, out
    assert "[binary" not in out, out
    assert "slot conflict" not in out.lower(), out
    assert "Backtracking did not find a solution" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_the_installed_parent_control_still_rebuilds_in_one_backtrack(
    emerge_binary, tmp_path, solver
):
    env = _env(
        tmp_path,
        binaries=False,
        installed=[
            ("p", "1", "0", f"{CATEGORY}/a:0/1=", f"{CATEGORY}/a:0/1="),
            ("a", "1", "0/1"),
        ],
    )
    rc, out, rows = _rows(
        env,
        emerge_binary,
        *solver,
        "--backtrack=1",
        f"{CATEGORY}/q",
        f"{CATEGORY}/p",
    )
    assert rc == 0, out
    assert len(rows) == 3, out
    joined = "\n".join(rows)
    for cpv in (f"{CATEGORY}/a-2", f"{CATEGORY}/q-1", f"{CATEGORY}/p-1"):
        assert cpv in joined, out
    assert "slot conflict" not in out.lower(), out
