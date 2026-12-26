"""Backlog #1386: success hooks run after a merge and bashrc runs for cleanrm.

Portage 327efffc9 (the atlas's pinned tree):
- `lib/portage/dbapi/vartree.py`, `dblink.merge` runs the
  `MiscFunctionsProcess` command `success_hooks` after a successful merge
  (and `bin/misc-functions.sh`, `success_hooks`, runs every function
  registered with `register_success_hook`).
- `lib/portage/dbapi/vartree.py`, `dblink.unmerge` starts the `cleanrm`
  phase after a successful removal (`doebuild.py`, `_doebuild_spawn`, runs
  `ebuild.sh clean` with `EBUILD_PHASE=cleanrm`), so `bashrc` is sourced
  with `EBUILD_PHASE=cleanrm`.

The atlas fixture `g23_hooks` (2026-12-25) recorded `@@ success hook
phase=` after the merge and `@@ bashrc phase=cleanrm` on the unmerge from
Portage while portuale printed neither. The controls keep a success-less
hook registration silent and a removal without bashrc clean.

Temporary roots and a generated repository. The oracle is the exit
status, the hook lines, the installed files and the installed database.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"
NAME = "p1386hooks"
ATOM = f"={CATEGORY}/{NAME}-1"

BASHRC = r'''echo "@@ bashrc phase=${EBUILD_PHASE}"
my_succ() { echo "@@ success hook phase=${EBUILD_PHASE}"; }
[[ ${EBUILD_PHASE} != depend ]] && register_success_hook my_succ
true
'''

DIE_ONLY_BASHRC = r'''echo "@@ bashrc phase=${EBUILD_PHASE}"
my_die() { echo "@@ die hook phase=${EBUILD_PHASE}"; }
[[ ${EBUILD_PHASE} != depend ]] && register_die_hook my_die
true
'''


def _write_ebuild(repo, version):
    pf = f"{NAME}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        'src_install() {\n'
        '\tinsinto /usr/s\n'
        '\techo install >x\n'
        '\tdoins x\n'
        '}\n'
    )
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1386\n")
    (repo / "profiles/categories").write_text(f"{CATEGORY}\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1386\n\n[t1386]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{tmp_path / "pkgdir"}"\n'
        'FEATURES="-news -binpkg-multi-instance -network-sandbox -ipc-sandbox '
        '-pid-sandbox -usersandbox -userpriv -sandbox"\n'
        'PORTAGE_COMPRESS=""\n'
    )
    for name in ("pt", "dist", "pkgdir"):
        (tmp_path / name).mkdir()
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    _write_ebuild(repo, "1")

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    env.pop("PORTAGE_BINHOST", None)
    return cfg, root, env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def _installed_vdbs(root):
    pkg_dir = root / "var/db/pkg" / CATEGORY
    return sorted(p.name for p in pkg_dir.glob(f"{NAME}-*")) if pkg_dir.exists() else []


def test_success_hook_runs_and_cleanrm_sources_bashrc(emerge_binary, tmp_path):
    cfg, root, env = _scenario(tmp_path)
    (cfg / "etc/portage/bashrc").write_text(BASHRC)

    rc, out = _emerge(emerge_binary, env, "--color=n", "--quiet-build=n", ATOM)
    assert rc == 0, out
    assert "@@ success hook phase=" in out, out
    assert (root / "usr/s/x").read_text() == "install\n", out
    assert _installed_vdbs(root) == [f"{NAME}-1"], out

    rc, out = _emerge(emerge_binary, env, "--unmerge", f"{CATEGORY}/{NAME}", "--color=n")
    assert rc == 0, out
    assert "@@ bashrc phase=cleanrm" in out, out
    assert "@@ success hook" not in out, out
    assert not (root / "usr/s/x").exists(), out
    assert _installed_vdbs(root) == [], out


def test_a_die_hook_only_is_not_run_as_a_success_hook(emerge_binary, tmp_path):
    """Opposite: registering only a die hook runs no success hook."""
    cfg, root, env = _scenario(tmp_path)
    (cfg / "etc/portage/bashrc").write_text(DIE_ONLY_BASHRC)

    rc, out = _emerge(emerge_binary, env, "--color=n", "--quiet-build=n", ATOM)
    assert rc == 0, out
    assert "@@ bashrc phase=" in out, out
    assert "@@ success hook" not in out, out
    assert "@@ die hook" not in out, out
    assert (root / "usr/s/x").read_text() == "install\n", out
    assert _installed_vdbs(root) == [f"{NAME}-1"], out


def test_removal_without_bashrc_stays_clean(emerge_binary, tmp_path):
    """Opposite: a removal with no bashrc still succeeds silently."""
    _cfg, root, env = _scenario(tmp_path)

    rc, out = _emerge(emerge_binary, env, "--color=n", "--quiet-build=n", ATOM)
    assert rc == 0, out

    rc, out = _emerge(emerge_binary, env, "--unmerge", f"{CATEGORY}/{NAME}", "--color=n")
    assert rc == 0, out
    assert "@@ bashrc" not in out, out
    assert not (root / "usr/s/x").exists(), out
    assert _installed_vdbs(root) == [], out
