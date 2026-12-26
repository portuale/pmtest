"""Backlog #1394: `--usepkg-exclude` with `-K` reports masked binaries.

Expected behaviour, from Portage 327efffc9 `lib/_emerge/depgraph.py`
(`_show_unsatisfied_dep`): when the only candidates are binary packages
dropped by `--usepkg-exclude` (or `--usepkg-include`) under `--usepkgonly`,
the abort is Portage's "All binary packages that could satisfy ... have been
masked." block listing each dropped package, not the plain "there are no
binary packages to satisfy" miss. The atlas fixture `g21_select`
`exclude-include` (Portage 327efffc9, 2026-12-25) prints the masked block
for a remote binary; portuale said there were no binary packages. Owner
decision for this entry: the mask row names the option that dropped it
(`(masked by: --usepkg-exclude)`), so the user sees the cause.

Temporary roots and a generated repository with real md5-cache entries.
The oracle is the exit status, the masked rows and the header wording, and
both solvers (`--solver=portage` and `--solver=pubgrub`) report the same
masked block.
"""

import hashlib
import os
import shutil
import subprocess

import pytest

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1394sel"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"


def _write_ebuild(repo):
    text = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        "src_install() {\n"
        "\tdodir /usr/share/t1394\n"
        '\techo ok > "${ED}"/usr/share/t1394/value || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / PN
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / PF).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={PF}\nEAPI=8\n"
        "KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    binhost = tmp_path / "binhost"
    dl = tmp_path / "dl"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        pkgdir,
        dl,
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1394\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1394\n\n[t1394]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
        'FEATURES="-news -sandbox -usersandbox -userpriv -userfetch -usersync '
        '-pid-sandbox -network-sandbox -ipc-sandbox -mount-sandbox"\n'
        'PORTAGE_COMPRESS=""\n'
    )
    (root / "var/lib/portage/world").write_text("")
    _write_ebuild(repo)
    write_repo_categories(repo)

    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        DISTDIR=str(tmp_path / "dist"),
        PKGDIR=str(pkgdir),
        NOCOLOR="yes",
    )
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES", "GENTOO_MIRRORS"):
        env.pop(key, None)
    return cfg, root, pkgdir, binhost, dl, env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--color=n", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=180,
    )
    return run.returncode, run.stdout + run.stderr


def _publish(emerge_binary, cfg, pkgdir, binhost, dl, env):
    rc, out = _emerge(emerge_binary, env, "-B", ATOM)
    assert rc == 0, out
    shutil.copytree(pkgdir, binhost)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
    (cfg / "etc/portage/binrepos.conf").write_text(
        f"[h]\nsync-uri = file://{binhost}\nlocation = {dl}\nverify-signature = false\n"
    )


@pytest.mark.parametrize(
    "solver_args", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"]
)
def test_usepkg_exclude_remote_binary_reports_masked(
    emerge_binary, tmp_path, solver_args
):
    cfg, root, pkgdir, binhost, dl, env = _setup(tmp_path)
    _publish(emerge_binary, cfg, pkgdir, binhost, dl, env)
    rc, out = _emerge(
        emerge_binary,
        env,
        "-g",
        "-K",
        "-p",
        "-v",
        *solver_args,
        "--usepkg-exclude",
        CATEGORY + "/" + PN,
        ATOM,
    )
    assert rc == 1, out
    assert "All binary packages that could satisfy" in out, out
    assert "have been masked." in out, out
    assert f"- {CATEGORY}/{PF}" in out, out
    assert "(masked by: --usepkg-exclude)" in out, out
    assert "there are no binary packages to satisfy" not in out, out


@pytest.mark.parametrize(
    "solver_args", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"]
)
def test_without_usepkg_exclude_remote_binary_is_planned(
    emerge_binary, tmp_path, solver_args
):
    """Opposite: the same remote binary without `--usepkg-exclude` is planned."""
    cfg, root, pkgdir, binhost, dl, env = _setup(tmp_path)
    _publish(emerge_binary, cfg, pkgdir, binhost, dl, env)
    rc, out = _emerge(emerge_binary, env, "-g", "-K", "-p", "-v", *solver_args, ATOM)
    assert rc == 0, out
    rows = [line for line in out.splitlines() if line.startswith("[binary")]
    assert len(rows) == 1 and f"{CATEGORY}/{PF}" in rows[0], out
    assert "masked" not in out, out
