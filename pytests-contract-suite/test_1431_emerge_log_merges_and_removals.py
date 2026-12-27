"""Backlog #1431: merges and removals are recorded in ``emerge.log``.

Portage appends one line per merge start, merge completion, explicit unmerge
and autoclean unmerge (`_emerge/emergelog.py`, `_emerge/MergeListItem.py:82-84`,
`_emerge/EbuildMerge.py:79-81`, `_emerge/unmerge.py:688-715`,
`dbapi/vartree.py:5156-5183`), and sestante's own reader
(`crates/sestante/src/applets/emergelog.rs`) parses exactly those prefixes,
so `genlop` and `qlop` can report history and times. Portuale wrote nothing.

Temporary roots and a generated repository. The log directory is the standard
`EMERGE_LOG_DIR` setting; the expected lines are checked verbatim and then
read back with the sestante `genlop` and `qlop` applets.
"""

import hashlib
import os
import re
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name, version):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    logdir = tmp_path / "log"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    (repo / "profiles/repo_name").write_text("t1431\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1431\n\n[t1431]\nlocation = {repo}\n"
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
    for name, version in (
        ("logpkg", "1"),
        ("logpkg", "2"),
        ("logdep", "1"),
        ("logbin", "1"),
    ):
        _ebuild(repo, name, version)
    write_repo_categories(repo)
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["EMERGE_LOG_DIR"] = str(logdir)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    env.pop("PORTAGE_BINHOST", None)
    return root, env, logdir / "emerge.log"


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


def _sestante(portuale_binary, *args):
    sestante = portuale_binary.resolve().parent / "sestante"
    assert sestante.is_file(), sestante
    run = subprocess.run(
        [str(sestante), *args],
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout + run.stderr


def _match(lines, pattern):
    """Index of the single line matching ``pattern``."""
    rx = re.compile(pattern)
    found = [i for i, line in enumerate(lines) if rx.match(line)]
    assert len(found) == 1, f"{pattern!r} matched {found}: {lines}"
    return found[0]


def _merge_line(kind, cur, maxval, cpv, root):
    return (
        rf"^\d+:  {kind} \({cur} of {maxval}\) {re.escape(cpv)} "
        rf"to {re.escape(str(root))}/$"
    )


def test_serial_merge_autoclean_and_removal_are_logged(
    emerge_binary, portuale_binary, tmp_path
):
    root, env, log = _scenario(tmp_path)

    rc, out = _emerge(emerge_binary, env, "=dev-libs/logpkg-1", "--color=n")
    assert rc == 0, out
    assert log.is_file(), "emerge.log was not created"
    lines = log.read_text().splitlines()
    start = _match(lines, _merge_line(">>> emerge", 1, 1, "dev-libs/logpkg-1", root))
    done = _match(
        lines, _merge_line("::: completed emerge", 1, 1, "dev-libs/logpkg-1", root)
    )
    assert start < done

    before = len(lines)
    rc, out = _emerge(
        emerge_binary, env, "=dev-libs/logpkg-2", "dev-libs/logdep", "--color=n"
    )
    assert rc == 0, out
    lines = log.read_text().splitlines()[before:]
    a2_start = _match(
        lines, _merge_line(">>> emerge", 1, 2, "dev-libs/logpkg-2", root)
    )
    autoclean = _match(
        lines, r"^\d+:  === Unmerging\.\.\. \(dev-libs/logpkg-1\)$"
    )
    autoclean_ok = _match(
        lines, r"^\d+:  >>> unmerge success: dev-libs/logpkg-1$"
    )
    a2_done = _match(
        lines, _merge_line("::: completed emerge", 1, 2, "dev-libs/logpkg-2", root)
    )
    dep_start = _match(lines, _merge_line(">>> emerge", 2, 2, "dev-libs/logdep-1", root))
    dep_done = _match(
        lines, _merge_line("::: completed emerge", 2, 2, "dev-libs/logdep-1", root)
    )
    assert a2_start < autoclean < autoclean_ok < a2_done < dep_start < dep_done

    before = len(lines)
    rc, out = _emerge(emerge_binary, env, "--unmerge", "dev-libs/logpkg", "--color=n")
    assert rc == 0, out
    lines = log.read_text().splitlines()[before:]
    unmerge = _match(
        lines, r"^\d+: === Unmerging\.\.\. \(dev-libs/logpkg-2\)$"
    )
    unmerge_ok = _match(
        lines, r"^\d+:  >>> unmerge success: dev-libs/logpkg-2$"
    )
    assert unmerge < unmerge_ok

    rc, out = _sestante(portuale_binary, "genlop", "-f", str(log), "-g", "-l")
    assert rc == 0, out
    for cpv in ("dev-libs/logpkg-1", "dev-libs/logpkg-2", "dev-libs/logdep-1"):
        assert cpv in out, out
    rc, out = _sestante(portuale_binary, "qlop", "-f", str(log), "-tMU")
    assert rc == 0, out
    assert "<<< dev-libs/logpkg" in out, out
    rc, out = _sestante(portuale_binary, "qlop", "-f", str(log), "-tMu")
    assert rc == 0, out
    assert "<<< dev-libs/logpkg" in out, out


def test_parallel_and_binary_merges_are_logged(
    emerge_binary, portuale_binary, tmp_path
):
    root, env, log = _scenario(tmp_path)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--jobs=2",
        "=dev-libs/logpkg-1",
        "=dev-libs/logdep-1",
        "--color=n",
    )
    assert rc == 0, out
    lines = log.read_text().splitlines()
    for cpv in ("dev-libs/logpkg-1", "dev-libs/logdep-1"):
        for kind in (">>> emerge", "::: completed emerge"):
            pattern = (
                rf"^\d+:  {kind} \([12] of 2\) {re.escape(cpv)} "
                rf"to {re.escape(str(root))}/$"
            )
            _match(lines, pattern)

    rc, out = _emerge(
        emerge_binary,
        env,
        "--buildpkgonly",
        "--oneshot",
        "--nodeps",
        "=dev-libs/logbin-1",
    )
    assert rc == 0, out
    before = len(log.read_text().splitlines())
    rc, out = _emerge(
        emerge_binary, env, "--usepkg", "--oneshot", "=dev-libs/logbin-1", "--color=n"
    )
    assert rc == 0, out
    lines = log.read_text().splitlines()[before:]
    _match(lines, _merge_line(">>> emerge", 1, 1, "dev-libs/logbin-1", root))
    _match(
        lines, _merge_line("::: completed emerge", 1, 1, "dev-libs/logbin-1", root)
    )


def test_existing_log_is_appended_not_truncated(emerge_binary, tmp_path):
    _, env, log = _scenario(tmp_path)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("1000: old line\n")
    rc, out = _emerge(emerge_binary, env, "=dev-libs/logpkg-1", "--color=n")
    assert rc == 0, out
    lines = log.read_text().splitlines()
    assert lines[0] == "1000: old line", lines
    assert any(">>> emerge (1 of 1) dev-libs/logpkg-1" in line for line in lines), lines


def test_pretend_does_not_write_emerge_log(emerge_binary, tmp_path):
    _, env, log = _scenario(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--pretend", "=dev-libs/logpkg-1")
    assert rc == 0, out
    assert not log.exists(), log.read_text()
