"""Backlog #1295: env.d variables are put in the phase environment.

PMS 11.1 (`ebuild-env-vars.tex`, `sec:ebuild-env-vars`) makes the env.d
layer part of the environment the package manager defines for the ebuild,
and Portage's `_get_env_d` (`lib/portage/package/ebuild/config.py`, pinned
327efffc9) reads `/etc/profile.env` from the build root as well as the
target root.  `g16_env.py` puts `export MYENVD='envd'` in the config
root's `etc/profile.env` while `ROOT` points at `target_root`; Portage's
phase sees `MYENVD` (atlas row 89, 2026-12-26).

The opposite controls keep a same-root `ROOT/etc/profile.env` variable
and show that a missing `profile.env` leaves `MYENVD` unset.
"""

import hashlib
import os
import subprocess

import pytest

CATEGORY = "dev-libs"
NAME = "p1295envd"

SETUP = (
    'pkg_setup() {\n'
    '\tif [ -n "${MYENVD+x}" ]; then echo "MYENVD=${MYENVD}"; else echo "MYENVD unset"; fi\n'
    '\tif compgen -e | grep -qx MYENVD; then echo "MYENVD exported"; else echo "MYENVD not-exported"; fi\n'
    '}\n'
)


def _write_ebuild(repo, eapi="8"):
    pf = f"{NAME}-1"
    text = (
        f'EAPI={eapi}\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f"S=${{WORKDIR}}\n{SETUP}"
    )
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    path = pkg_dir / f"{pf}.ebuild"
    path.write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=setup\nDESCRIPTION={pf}\nEAPI={eapi}\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    return path


def _scenario(tmp_path, profile_env=None, env_d_root="cfg"):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "target"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1295\n")
    (repo / "profiles/categories").write_text(f"{CATEGORY}\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1295\n\n[t1295]\nlocation = {repo}\n"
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
    if profile_env is not None:
        target = cfg if env_d_root == "cfg" else root
        (target / "etc").mkdir(parents=True, exist_ok=True)
        (target / "etc/profile.env").write_text(profile_env)

    ebuild = _write_ebuild(repo)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(cfg if env_d_root == "cfg" else root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    env.pop("PORTAGE_BINHOST", None)
    return ebuild, env


def _ebuild_setup(ebuild_binary, ebuild, env):
    run = subprocess.run(
        [str(ebuild_binary), str(ebuild), "setup"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def test_env_d_from_config_root_reaches_the_phase(ebuild_binary, tmp_path):
    ebuild, env = _scenario(
        tmp_path, profile_env="export MYENVD='envd'\n", env_d_root="cfg"
    )
    rc, out = _ebuild_setup(ebuild_binary, ebuild, env)
    assert rc == 0, out
    assert "MYENVD=envd" in out, out
    assert "MYENVD exported" in out, out


def test_env_d_under_root_reaches_the_phase(ebuild_binary, tmp_path):
    """Opposite: a same-root `ROOT/etc/profile.env` variable still arrives."""
    ebuild, env = _scenario(
        tmp_path, profile_env="export MYENVD='envd'\n", env_d_root="root"
    )
    rc, out = _ebuild_setup(ebuild_binary, ebuild, env)
    assert rc == 0, out
    assert "MYENVD=envd" in out, out
    assert "MYENVD exported" in out, out


def test_without_profile_env_the_variable_stays_unset(ebuild_binary, tmp_path):
    """Opposite: no env.d file means the variable is not invented."""
    ebuild, env = _scenario(tmp_path)
    rc, out = _ebuild_setup(ebuild_binary, ebuild, env)
    assert rc == 0, out
    assert "MYENVD unset" in out, out
    assert "MYENVD not-exported" in out, out
