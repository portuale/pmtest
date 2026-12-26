"""Backlog #1365: with `keepwork` or `ebuild <file> install`, an edited ebuild runs.

An edited ebuild in a kept build directory still ran the old `src_install`:
`${T}/environment` kept the old saved shell functions and `USE`, and the kept
phase stamps skipped the phases whose definitions had changed. The atlas
scenario `g23_edit` (row 160, Portage 327efffc9, run 2026-12-25) shows Portage
running the edited `src_install` (`@@ install v2`, `/usr/s/x = 'install v2'`)
for both the `FEATURES=keepwork` emerge rebuild and the direct `ebuild <file>
install` sequence; its `bin/ebuild` stale-env path records `.ebuild_changed`
and `bin/ebuild.sh` re-sources the ebuild. Expected value from that premise
and the task's rule: a changed ebuild invalidates the kept phase stamps, so
`compile` and `install` both run from the edited ebuild and the installed
file carries `v2` from both.

Temporary roots and a generated repository. The oracle is the installed file
and the build-phase markers.
"""

import hashlib
import subprocess

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _scenario,
)

NAME = "p1365"
PF = f"{NAME}-1"
ATOM = f"={CATEGORY}/{PF}"


def _body(tag):
    return (
        'S="${WORKDIR}"\n'
        f'src_compile() {{ echo {tag} > obj; echo {tag} >> "${{WORKDIR}}/compile-ran"; }}\n'
        f'src_install() {{ echo "@@ install {tag}"; insinto /usr/share/${{PN}}; '
        f'{{ echo "install {tag}"; cat obj; }} > x; doins x; }}\n'
    )


def _write_ebuild(repo, tag, update_cache=True):
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    text = (
        'EAPI=8\nDESCRIPTION="p1365"\nSLOT="0"\nKEYWORDS="amd64"\n' + _body(tag)
    )
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    entry = cache / PF
    if update_cache or not entry.exists():
        entry.write_text(
            "DEFINED_PHASES=compile install\n"
            "DESCRIPTION=p1365\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
            f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
        )


def _setup(tmp_path, keepwork):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, "v1")
    write_repo_categories(repo)
    if keepwork:
        conf = tmp_path / "cfg/etc/portage/make.conf"
        conf.write_text(conf.read_text().replace('FEATURES="', 'FEATURES="keepwork ', 1))
    return root, env, repo


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_keepwork_emerge_uses_the_edited_ebuild(emerge_binary, tmp_path, solver):
    root, env, repo = _setup(tmp_path, keepwork=True)
    rc, out = _emerge(emerge_binary, env, *solver, "--oneshot", ATOM)
    assert rc == 0, out
    x = root / "usr/share" / NAME / "x"
    assert x.read_text() == "install v1\nv1\n", out
    builddir = tmp_path / "pt/portage" / CATEGORY / PF
    assert (builddir / ".compiled").is_file(), out

    _write_ebuild(repo, "v2", update_cache=False)
    rc, out = _emerge(emerge_binary, env, *solver, "--oneshot", ATOM)
    assert rc == 0, out
    assert x.read_text() == "install v2\nv2\n", out
    assert (builddir / "work/compile-ran").read_text() == "v2\n", out
    assert "install v2" in out, out


def test_unchanged_ebuild_with_keepwork_keeps_the_stamps(emerge_binary, tmp_path):
    """Opposite: a rebuild with the same ebuild keeps its phase stamps."""
    root, env, _ = _setup(tmp_path, keepwork=True)
    rc, out = _emerge(emerge_binary, env, "--oneshot", ATOM)
    assert rc == 0, out
    builddir = tmp_path / "pt/portage" / CATEGORY / PF
    assert (builddir / "work/compile-ran").read_text() == "v1\n", out

    rc, out = _emerge(emerge_binary, env, "--oneshot", ATOM)
    assert rc == 0, out
    assert "'compile' has already executed for" in out, out
    assert (builddir / "work/compile-ran").read_text() == "v1\n", out
    assert (root / "usr/share" / NAME / "x").read_text() == "install v1\nv1\n", out


def _ebuild(ebuild_binary, env, ebuild, *args):
    return subprocess.run(
        [str(ebuild_binary), str(ebuild), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_direct_ebuild_install_uses_the_edited_ebuild(ebuild_binary, tmp_path):
    root, env, repo = _setup(tmp_path, keepwork=False)
    ebuild = repo / CATEGORY / NAME / f"{PF}.ebuild"
    for args in (("manifest",), ("compile",)):
        r = _ebuild(ebuild_binary, env, ebuild, *args)
        assert r.returncode == 0, (args, r.stdout, r.stderr)
    builddir = tmp_path / "pt/portage" / CATEGORY / PF
    assert (builddir / "work/compile-ran").read_text() == "v1\n"
    assert (builddir / ".compiled").is_file()

    _write_ebuild(repo, "v2", update_cache=False)
    for args in (("manifest",), ("install",), ("qmerge",)):
        r = _ebuild(ebuild_binary, env, ebuild, *args)
        assert r.returncode == 0, (args, r.stdout, r.stderr)
    assert (root / "usr/share" / NAME / "x").read_text() == "install v2\nv2\n"


def test_direct_ebuild_repeated_compile_keeps_its_stamp(ebuild_binary, tmp_path):
    """Opposite: an unchanged direct `ebuild compile` skips its stamped phase."""
    _, env, repo = _setup(tmp_path, keepwork=False)
    ebuild = repo / CATEGORY / NAME / f"{PF}.ebuild"
    for _ in range(2):
        r = _ebuild(ebuild_binary, env, ebuild, "compile")
        assert r.returncode == 0, (r.stdout, r.stderr)
    builddir = tmp_path / "pt/portage" / CATEGORY / PF
    assert (builddir / "work/compile-ran").read_text() == "v1\n"
    assert "'compile' has already executed for" in r.stdout, r.stdout
