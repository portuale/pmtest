"""Backlog #1530: a build directory in use is not cleaned by another run.

Two `emerge` runs building one package shared `${PORTAGE_TMPDIR}/portage/
<category>/<pf>`: the later one removed the directory under the earlier
one's compiler. The test holds the build directory's lock the way another
package manager process would (Portage's `EbuildBuildDir` lock file), and
runs a real merge against it: nothing in the directory may be touched until
the lock is released. Both `flock` and `fcntl` record locks are taken, since
the two do not exclude each other on Linux.
"""

import contextlib
import fcntl
import hashlib
import os
import subprocess
import time

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/${PN}\n"
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path):
    """The tree, the config root, the target root and the child environment."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1530\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1530\n\n[t1530]\nlocation = {repo}\n"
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

    _ebuild(repo, "p1530a")
    _ebuild(repo, "p1530b")
    write_repo_categories(repo)

    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    env.pop("PORTAGE_BINHOST", None)
    return root, env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout + run.stderr


@contextlib.contextmanager
def _held(builddir):
    builddir.mkdir(parents=True)
    lock = builddir.parent / f".{builddir.name}.portage_lockfile"
    with open(lock, "a") as by_flock, open(lock, "a") as by_fcntl:
        fcntl.flock(by_flock, fcntl.LOCK_EX)
        fcntl.lockf(by_fcntl, fcntl.LOCK_EX)
        yield


def _installed(root, pf):
    return (root / "var/db/pkg" / CATEGORY / pf).is_dir()


@pytest.mark.parametrize("jobs", [[], ["--jobs=2"]], ids=["serial", "jobs"])
def test_a_merge_waits_for_a_held_build_directory(emerge_binary, tmp_path, jobs):
    """`p1530a`'s build directory is held: its run neither finishes nor
    removes a file there. With `--jobs` the other package still merges.
    Released, the run merges both. Charter property 1: no half-built package."""
    root, env = _scenario(tmp_path)
    builddir = tmp_path / "pt/portage" / CATEGORY / "p1530a-1"
    atoms = [f"{CATEGORY}/p1530b", f"{CATEGORY}/p1530a"]
    log = tmp_path / "emerge.log"
    with open(log, "w") as out:
        with _held(builddir):
            (builddir / "in-use").write_text("other run\n")
            run = subprocess.Popen(
                [str(emerge_binary), "--oneshot", *jobs, *atoms],
                stdout=out,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=env,
            )
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and not _installed(root, "p1530b-1"):
                time.sleep(0.2)
            time.sleep(3)
            kept = (builddir / "in-use").exists()
            waiting = run.poll() is None
        rc = run.wait(timeout=120)
    text = log.read_text()
    assert kept, text
    assert waiting, text
    assert rc == 0, text
    assert _installed(root, "p1530a-1") and _installed(root, "p1530b-1"), text
