"""Backlog #1359: a phase that calls `exit 0` fails instead of succeeding.

An upgrade whose `src_install` runs `exit 0` must not merge an empty image,
remove the old version's files and return 0.

Expected values:
- The Gentoo Devmanual's ebuild-phase rule that a phase aborts with `die`,
  never `exit`: `exit` ends the shell before the phase runner finishes, so
  the package image is incomplete and the phase has failed.
- Portage's `lib/_emerge/AbstractEbuildProcess.py` (`_async_wait`,
  `_unexpected_exit`, :425-434 and :345-370): without the IPC daemon, the
  runner points `PORTAGE_EBUILD_EXIT_FILE` at `${PORTAGE_BUILDDIR}/.exit_status`,
  removes it before spawning, and treats a missing file after exit as an
  unexpected exit with returncode 1 and the message "The ebuild phase
  '<phase>' has exited unexpectedly ... `exit` when it should have called
  `die` instead". `__ebuild_main` touches the file only after the phase
  completes (`bin/phase-functions.sh`), and `die` touches it before exiting
  (`bin/isolated-functions.sh`), so normal phases and `die` keep their
  own outcome and text.
- Verified against Portage 327efffc9 (the portage-atlas pinned tree) by
  `scenarios/run.py --backlog 1359` (case `g23_exit0_empty`), 2026-12-26:
  `die stop` and `exit 0` both exit 1 and leave `a-1` and `/usr/s/x` in
  place; `exit 0` prints the unexpected-exit text. `g23_exit0.py` supplies
  the `return 0` control.

Temporary roots and a generated repository. The oracle is the exit status,
the output, the files under ROOT and the installed database.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"
NAME = "p1359exit"
ATOM_V1 = f"={CATEGORY}/{NAME}-1"
ATOM_V2 = f"={CATEGORY}/{NAME}-2"

INSTALL_V1 = "insinto /usr/s; echo install v1 >x; doins x; "
INSTALL_V2 = "insinto /usr/s; echo install v2 >x; doins x; "


def _write_ebuild(repo, version, src_install):
    pf = f"{NAME}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'S="${{WORKDIR}}"\nsrc_install() {{ {src_install}}}\n'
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
    (repo / "profiles/repo_name").write_text("t1359\n")
    (repo / "profiles/categories").write_text(f"{CATEGORY}\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1359\n\n[t1359]\nlocation = {repo}\n"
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

    _write_ebuild(repo, "1", INSTALL_V1)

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
    return repo, root, env


def _emerge(emerge_binary, env, shell, atom):
    run = subprocess.run(
        [str(emerge_binary), "--color=n", "--shell", shell, atom],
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


@pytest.mark.parametrize("shell", ["bash", "brush"])
def test_exit0_in_src_install_fails_and_keeps_the_old_install(
    emerge_binary, tmp_path, shell
):
    repo, root, env = _scenario(tmp_path)
    rc, out = _emerge(emerge_binary, env, shell, ATOM_V1)
    assert rc == 0, out

    _write_ebuild(repo, "2", "exit 0; " + INSTALL_V2)
    rc, out = _emerge(emerge_binary, env, shell, ATOM_V2)

    assert rc == 1, out
    assert "has exited unexpectedly" in out, out
    assert "`exit`" in out, out
    assert "`die`" in out, out
    # The summary at the end of the run repeats it under the package's name.
    summary = out[out.index(f"Messages for package {ATOM_V2.lstrip('=')}"):]
    assert "has exited unexpectedly" in summary, out
    assert (root / "usr/s/x").read_text() == "install v1\n", out
    assert _installed_vdbs(root) == [f"{NAME}-1"], out


@pytest.mark.parametrize("shell", ["bash", "brush"])
@pytest.mark.parametrize("body", [INSTALL_V2, INSTALL_V2 + "return 0; "], ids=["plain", "return0"])
def test_a_normal_phase_still_succeeds(emerge_binary, tmp_path, shell, body):
    repo, root, env = _scenario(tmp_path)
    rc, out = _emerge(emerge_binary, env, shell, ATOM_V1)
    assert rc == 0, out

    _write_ebuild(repo, "2", body)
    rc, out = _emerge(emerge_binary, env, shell, ATOM_V2)

    assert rc == 0, out
    assert "has exited unexpectedly" not in out, out
    assert (root / "usr/s/x").read_text() == "install v2\n", out
    assert _installed_vdbs(root) == [f"{NAME}-2"], out


@pytest.mark.parametrize("shell", ["bash", "brush"])
def test_die_in_src_install_is_unchanged(emerge_binary, tmp_path, shell):
    repo, root, env = _scenario(tmp_path)
    rc, out = _emerge(emerge_binary, env, shell, ATOM_V1)
    assert rc == 0, out

    _write_ebuild(repo, "2", "die stop; " + INSTALL_V2)
    rc, out = _emerge(emerge_binary, env, shell, ATOM_V2)

    assert rc == 1, out
    assert "stop" in out, out
    assert "has exited unexpectedly" not in out, out
    assert (root / "usr/s/x").read_text() == "install v1\n", out
    assert _installed_vdbs(root) == [f"{NAME}-1"], out
