"""Backlog #1369: the build directory and `WORKDIR` are 0700, not 0755.

Expected values:
- Portage 327efffc9 `lib/portage/package/ebuild/prepare_build_dirs.py`,
  `_prepare_workdir`: `workdir_mode = 0o700` by default, applied with
  `ensure_dirs(PORTAGE_BUILDDIR, mode=...)` and `ensure_dirs(WORKDIR,
  mode=...)`, so both directories are 0700 when a phase inspects them.
- The atlas scenario `g23_mode` (row 164, Portage 327efffc9, run 2026-12-25)
  records `modes 700 700` from a phase that runs `stat -c %a
  "${PORTAGE_BUILDDIR}"` and `stat -c %a "${WORKDIR}"`; Portuale printed
  `modes 755 755`.
- A demoted build user still works inside them: Portage's `prepare_build_dirs`
  hands the builddir spine to the portage uid/gid (`apply_secpass_permissions`)
  and `doebuild.py`'s `spawn` runs `unpack`/`prepare`/`configure`/`compile`/
  `test` as that user under `FEATURES=userpriv`.

Temporary roots and a generated repository. The oracle is the mode the phase
reads from the two directories and the files a demoted phase can create.
"""

import hashlib
import os
import pwd
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

NAME = "p1369"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"

BODY = (
    'S="${WORKDIR}"\n'
    "src_install() {\n"
    "\tinsinto /usr/share/${PN}\n"
    '\tprintf "%s %s\\n" "$(stat -c %a "${PORTAGE_BUILDDIR}")" '
    '"$(stat -c %a "${WORKDIR}")" > modes || die\n'
    "\tdoins modes || die\n"
    "}\n"
)

DEMOTED_BODY = (
    'S="${WORKDIR}"\n'
    "src_compile() {\n"
    '\tprintf "%s %s %s %s\\n" "$(stat -c %a "${PORTAGE_BUILDDIR}")" '
    '"$(stat -c %a "${WORKDIR}")" "$(id -u)" "$(umask)" > report || die\n'
    '\techo compiled > "${WORKDIR}/work-file" || die\n'
    '\techo temp > "${T}/t-file" || die\n'
    "}\n"
    "src_install() {\n"
    "\tinsinto /usr/share/${PN}\n"
    '\tdoins "${WORKDIR}/report" || die\n'
    '\tdoins "${WORKDIR}/work-file" || die\n'
    '\tdoins "${T}/t-file" || die\n'
    "}\n"
)


def _write_ebuild(repo, body, defined_phases):
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    text = (
        'EAPI=8\nDESCRIPTION="p1369"\nSLOT="0"\nKEYWORDS="amd64"\n' + body
    )
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / PF).write_text(
        f"DEFINED_PHASES={defined_phases}\n"
        "DESCRIPTION=p1369\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_build_directory_and_workdir_are_private(emerge_binary, tmp_path, solver):
    root, env = _scenario(tmp_path)
    _write_ebuild(tmp_path / "repo", BODY, "install")
    rc, out = _emerge(emerge_binary, env, *solver, "--oneshot", ATOM)
    assert rc == 0, out
    modes = (root / "usr/share" / NAME / "modes").read_text().strip()
    assert modes == "700 700", out


@pytest.mark.parametrize(
    "value,mode,warns",
    [("0750", "750 750", False), ("private", "700 700", True)],
    ids=["set", "no-mode"],
)
def test_the_configured_mode_is_used(emerge_binary, tmp_path, value, mode, warns):
    """`PORTAGE_WORKDIR_MODE` (make.conf(5)) is the user's own choice; a value
    that is no octal mode falls back to 0700 and is reported."""
    root, env = _scenario(tmp_path)
    env["PORTAGE_WORKDIR_MODE"] = value
    _write_ebuild(tmp_path / "repo", BODY, "install")
    rc, out = _emerge(emerge_binary, env, "--oneshot", ATOM)
    assert rc == 0, out
    assert (root / "usr/share" / NAME / "modes").read_text().strip() == mode, out
    assert ("PORTAGE_WORKDIR_MODE" in out) is warns, out


def _sudo():
    sudo = shutil.which("sudo")
    if sudo is None:
        pytest.skip("sudo unavailable")
    if (
        subprocess.run([sudo, "-n", "true"], capture_output=True, check=False).returncode
        != 0
    ):
        pytest.skip("passwordless sudo unavailable")
    try:
        portage = pwd.getpwnam("portage")
    except KeyError:
        pytest.skip("no portage user")
    return [sudo, "-n"], portage.pw_uid


def _write_demoted_scenario(base):
    root, env = _scenario(base)
    repo = base / "repo"
    _write_ebuild(repo, DEMOTED_BODY, "compile install")
    conf = base / "cfg/etc/portage/make.conf"
    conf.write_text(
        conf.read_text().replace(
            "-news -binpkg-multi-instance -network-sandbox -ipc-sandbox "
            "-pid-sandbox -usersandbox -userpriv -sandbox",
            "-news -binpkg-multi-instance -network-sandbox -ipc-sandbox "
            "-pid-sandbox -usersandbox -mount-sandbox -sandbox userpriv",
        )
    )
    (base / "home").mkdir()
    (base / "tmp").mkdir()
    return root, env


def test_demoted_build_user_can_work_in_the_private_directories(emerge_binary, tmp_path):
    """Opposite: the 0700 directories are owned by the build user before a
    demoted phase runs, so it can still read them and write its work there."""
    sudo, portage_uid = _sudo()
    base = Path(tempfile.mkdtemp(prefix="p1369-", dir="/tmp"))
    os.chmod(base, 0o755)
    try:
        root, env = _write_demoted_scenario(base)
        run_env = {
            "PATH": env.get("PATH", "/usr/sbin:/usr/bin:/sbin:/bin"),
            "EMERGE_LOG_DIR": env["EMERGE_LOG_DIR"],
            "HOME": str(base / "home"),
            "TMPDIR": str(base / "tmp"),
            "LANG": "C.UTF-8",
            "NOCOLOR": "yes",
            "PORTAGE_CONFIGROOT": env["PORTAGE_CONFIGROOT"],
            "ROOT": env["ROOT"],
            "PORTAGE_TMPDIR": env["PORTAGE_TMPDIR"],
            "DISTDIR": env["DISTDIR"],
            "PKGDIR": env["PKGDIR"],
            "PORTAGE_LOGDIR": "",
            "PORTUALE_DETERMINISTIC": env.get("PORTUALE_DETERMINISTIC", "1"),
            "PMTEST_REPOS_FILTER": "off",
            "PORTAGE_REPOSITORIES": (
                Path(env["PORTAGE_CONFIGROOT"]) / "etc/portage/repos.conf"
            ).read_text(),
        }
        result = subprocess.run(
            [
                *sudo,
                "env",
                *(f"{key}={value}" for key, value in run_env.items()),
                str(emerge_binary),
                "--color=n",
                "--oneshot",
                ATOM,
            ],
            capture_output=True,
            text=True,
            check=False,
            cwd=base,
            stdin=subprocess.DEVNULL,
            timeout=120,
        )
        out = result.stdout + result.stderr
        assert result.returncode == 0, out
        report = (root / "usr/share" / NAME / "report").read_text().split()
        assert report == ["700", "700", str(portage_uid), "0022"], out
        assert (root / "usr/share" / NAME / "work-file").read_text() == "compiled\n"
        assert (root / "usr/share" / NAME / "t-file").read_text() == "temp\n"
        assert stat.S_IMODE((root / "usr/share" / NAME / "report").stat().st_mode) == 0o644
    finally:
        subprocess.run(
            [*sudo, "rm", "-rf", str(base)],
            capture_output=True,
            check=False,
        )
