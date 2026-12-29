"""Backlog #1408: with --keep-going a pkg_pretend failure drops only that
package and its dependents, and the rest is installed.

Portage 327efffc9's `_emerge/Scheduler.py` records failed `pkg_pretend`
entries (`_run_pkg_pretend` / `_record_pkg_failure`), removes them from the
saved merge list and lets the keep-going loop re-plan and merge the rest
(atlas fixture `g26_pretend` run 1, and Portage source in the pinned tree).

Temporary roots and a generated repository. The oracle is the exit status,
the installed database, the merged files, the world file and the output.
"""

import hashlib

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario

GOOD = "t1408good"
BAD = "t1408bad"
CHILD = "t1408child"


def _write_pkg(repo, name, version="1", rdepend="", pretend_fails=False):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\nS="${{WORKDIR}}"\n'
    )
    phases = "install"
    if pretend_fails:
        text += 'pkg_pretend() { eerror "pretend refused"; die "pretend failed"; }\n'
        phases = "pretend install"
    text += (
        "src_install() {\n\tdodir /usr/share/${PN}\n"
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n}\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES={phases}\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_pkg(repo, GOOD)
    _write_pkg(repo, BAD, pretend_fails=True)
    _write_pkg(repo, CHILD, rdepend=f"{CATEGORY}/{BAD}")
    return root, env


@pytest.mark.parametrize("flags", [["--keep-going"], ["--jobs=2", "--keep-going"]], ids=["serial", "jobs"])
@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"])
def test_keep_going_drops_the_failed_package_and_its_dependents(
    emerge_binary, tmp_path, flags, solver
):
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--color=n",
        *flags,
        *solver,
        f"{CATEGORY}/{GOOD}",
        f"{CATEGORY}/{BAD}",
        f"{CATEGORY}/{CHILD}",
    )
    assert rc == 1, out
    assert _installed(root, f"{GOOD}-1"), out
    assert (root / f"usr/share/{GOOD}/v").exists(), out
    assert not _installed(root, f"{BAD}-1"), out
    assert not _installed(root, f"{CHILD}-1"), out
    assert not (root / f"usr/share/{BAD}/v").exists(), out
    assert not (root / f"usr/share/{CHILD}/v").exists(), out
    world = (root / "var/lib/portage/world").read_text()
    assert f"{CATEGORY}/{GOOD}" in world, out
    assert f"{CATEGORY}/{BAD}" not in world, out
    # The note wraps with the root path, so drop the "*" line markers.
    flat = " ".join(word for word in out.split() if word != "*")
    assert "pretend refused" in flat, out
    assert "Failed to emerge" in flat and f"{BAD}-1" in flat, out
    assert f"{CHILD}-1" in flat and "dropped because" in flat, out
    assert "Resuming merge" in flat, out


def test_without_keep_going_a_pretend_failure_still_stops_the_run(emerge_binary, tmp_path):
    """Opposite: without --keep-going nothing merges after a pretend failure."""
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--color=n",
        f"{CATEGORY}/{GOOD}",
        f"{CATEGORY}/{BAD}",
        f"{CATEGORY}/{CHILD}",
    )
    assert rc == 1, out
    assert not _installed(root, f"{GOOD}-1"), out
    assert not _installed(root, f"{BAD}-1"), out
    assert not (root / f"usr/share/{GOOD}/v").exists(), out
    flat = " ".join(out.split())
    assert "pretend refused" in flat, out
    assert "Failed to emerge" in flat and f"{BAD}-1" in flat, out
    assert "Resuming merge" not in flat, out
