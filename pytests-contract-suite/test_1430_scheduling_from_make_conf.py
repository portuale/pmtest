"""Backlog #1430: scheduling settings in make.conf reach the build.

`PORTAGE_NICENESS`, `PORTAGE_IONICE_COMMAND`, `PORTAGE_SCHEDULING_POLICY`
and `PORTAGE_SCHEDULING_PRIORITY` are read by Portage's `apply_priorities`
from the resolved settings (`settings.get(...)` in `_emerge/actions.py`),
so a value in `make.conf` works exactly like one in the environment.  In
portuale they were read from the process environment only, so the values
below were silently ignored when set in `make.conf`.

The merge runs a generated package whose `src_compile` prints the nice
level, I/O class and scheduling policy of the build child; the control
keeps the same values in the environment (the atlas case `g25_sched`'s
control step).  The oracle is the printed phase output and the warning
pair for an invalid value in `make.conf`.
"""

import hashlib
import os
import subprocess

from conftest import write_repo_categories

CATEGORY = "dev-libs"
ATOM = f"={CATEGORY}/p1430-1"

SCHEDULING_MAKE_CONF = (
    'PORTAGE_NICENESS="7"\n'
    'PORTAGE_IONICE_COMMAND="ionice -c 3 -p \\${PID}"\n'
    'PORTAGE_SCHEDULING_POLICY="batch"\n'
)


def _ebuild(repo):
    """One tree ebuild whose `src_compile` reports the scheduling state."""
    text = (
        'EAPI=8\n'
        'DESCRIPTION="fixture package: scheduling from make.conf"\n'
        'SLOT="0"\n'
        'KEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        'src_compile() {\n'
        '\teinfo "P1430 NICE=$(nice) IO=$(ionice -p $$) '
        'POL=$(chrt -p $$ | head -1 | cut -d: -f2)"\n'
        '}\n'
        'src_install() {\n'
        '\tdodir /usr/share/${PN}\n'
        '\techo ok > "${ED}/usr/share/${PN}/v" || die\n'
        '}\n'
    )
    pkg_dir = repo / CATEGORY / "p1430"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "p1430-1.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "p1430-1").write_text(
        "DEFINED_PHASES=compile install\n"
        "DESCRIPTION=fixture package: scheduling from make.conf\n"
        "EAPI=8\n"
        "KEYWORDS=amd64\n"
        "SLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path, make_conf_extra=""):
    """A temporary repo, config root and target root."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1430\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1430\n\n[t1430]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\n'
        f'DISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{tmp_path / "pkgdir"}"\n'
        'FEATURES="-news -binpkg-multi-instance -network-sandbox -ipc-sandbox '
        '-pid-sandbox -usersandbox -userpriv -sandbox"\n'
        'PORTAGE_COMPRESS=""\n'
        + make_conf_extra
    )
    for name in ("pt", "dist", "pkgdir"):
        (tmp_path / name).mkdir()
    _ebuild(repo)
    write_repo_categories(repo)
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    for key in (
        "PORTAGE_NICENESS",
        "PORTAGE_IONICE_COMMAND",
        "PORTAGE_SCHEDULING_POLICY",
        "PORTAGE_SCHEDULING_PRIORITY",
    ):
        env.pop(key, None)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["NOCOLOR"] = "yes"
    return env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout, run.stderr


def test_scheduling_settings_in_make_conf_reach_the_build(emerge_binary, tmp_path):
    """Portage `_emerge/actions.py::apply_priorities` reads its settings
    from `configdict` (calling env over make.conf), so make.conf values
    apply.  The build child reports nice 7, idle I/O and SCHED_BATCH."""
    env = _scenario(tmp_path, SCHEDULING_MAKE_CONF)
    rc, out, err = _emerge(emerge_binary, env, "--oneshot", ATOM)
    combined = out + err
    assert rc == 0, combined
    assert "P1430 NICE=7" in combined, combined
    assert "IO=idle" in combined, combined
    assert "POL= SCHED_BATCH" in combined, combined


def test_scheduling_settings_in_the_environment_still_apply(emerge_binary, tmp_path):
    """Control for the atlas case `g25_sched`: the same settings from the
    calling environment keep working after the make.conf fix."""
    env = _scenario(tmp_path)
    env["PORTAGE_NICENESS"] = "7"
    env["PORTAGE_IONICE_COMMAND"] = "ionice -c 3 -p ${PID}"
    env["PORTAGE_SCHEDULING_POLICY"] = "batch"
    rc, out, err = _emerge(emerge_binary, env, "--oneshot", ATOM)
    combined = out + err
    assert rc == 0, combined
    assert "P1430 NICE=7" in combined, combined
    assert "IO=idle" in combined, combined
    assert "POL= SCHED_BATCH" in combined, combined


def test_invalid_policy_in_make_conf_is_reported(emerge_binary, tmp_path):
    """An unknown `PORTAGE_SCHEDULING_POLICY` in make.conf prints Portage's
    eerror pair (`_emerge/actions.py::set_scheduling_policy`) and the plan
    still prints."""
    env = _scenario(tmp_path, 'PORTAGE_SCHEDULING_POLICY="turbo"\n')
    rc, out, err = _emerge(emerge_binary, env, "--pretend", "--oneshot", ATOM)
    assert rc == 0, out + err
    assert "Invalid policy in PORTAGE_SCHEDULING_POLICY." in err, err
    assert (
        "See the make.conf(5) man page for PORTAGE_SCHEDULING_POLICY usage instructions."
        in err
    ), err
    assert "[ebuild" in out, out


def test_invalid_priority_in_make_conf_is_reported(emerge_binary, tmp_path):
    """An out-of-range `PORTAGE_SCHEDULING_PRIORITY` in make.conf prints
    Portage's priority eerror pair; the run still proceeds."""
    env = _scenario(
        tmp_path,
        'PORTAGE_SCHEDULING_POLICY="batch"\n'
        'PORTAGE_SCHEDULING_PRIORITY="999999"\n',
    )
    rc, out, err = _emerge(emerge_binary, env, "--pretend", "--oneshot", ATOM)
    assert rc == 0, out + err
    assert "Invalid priority in PORTAGE_SCHEDULING_PRIORITY." in err, err
    assert "[ebuild" in out, out
