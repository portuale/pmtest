"""Backlog #1117: hard links inside a package image stay hard links.

The image holds three names of one file. Whatever installs it (a source
merge, a gpkg or xpak binary package, a package rebuilt from the installed
files, the remote client merge), the three names on disk are one inode, and
`CONTENTS` records each as an ordinary `obj` line. A file already on disk
with the same content stays on its own.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario

NAME = "p1117"
FILES = [f"usr/share/{NAME}/{rel}" for rel in ("one", "two", "sub/three")]
CONTENT = b"payload\n"


def _linked_scenario(tmp_path, binpkg_format="gpkg"):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    pf = f"{NAME}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/${PN}/sub\n"
        '\tcd "${ED}"/usr/share/${PN} || die\n'
        "\techo payload > one || die\n"
        "\tln one two || die\n"
        "\tln one sub/three || die\n"
        "}\n"
    )
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    (repo / "metadata/md5-cache" / CATEGORY / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)
    env["BINPKG_FORMAT"] = binpkg_format
    return root, env


def _run(emerge_binary, env, *args):
    rc, out = _emerge(emerge_binary, env, *args)
    assert rc == 0, out


def _assert_linked(root):
    stats = [os.lstat(root / rel) for rel in FILES]
    assert len({(s.st_dev, s.st_ino) for s in stats}) == 1, stats
    assert stats[0].st_nlink == len(FILES), stats
    for rel in FILES:
        assert (root / rel).read_bytes() == CONTENT
    lines = (root / "var/db/pkg" / CATEGORY / f"{NAME}-1" / "CONTENTS").read_text()
    md5 = hashlib.md5(CONTENT).hexdigest()
    for rel in FILES:
        assert f"obj /{rel} {md5} {int(stats[0].st_mtime)}\n" in lines, lines


def _plant_unrelated(root):
    """A file with the package's own content that the merge must not link to."""
    path = root / "usr/share" / NAME / "unrelated"
    path.parent.mkdir(parents=True)
    path.write_bytes(CONTENT)
    return path


def test_a_source_merge_keeps_the_hard_links(emerge_binary, tmp_path):
    root, env = _linked_scenario(tmp_path)
    unrelated = _plant_unrelated(root)
    _run(emerge_binary, env, "--oneshot", f"={CATEGORY}/{NAME}-1")
    _assert_linked(root)
    assert os.lstat(unrelated).st_nlink == 1


@pytest.mark.parametrize("binpkg_format", ["gpkg", "xpak"])
def test_a_binary_merge_keeps_the_hard_links(emerge_binary, tmp_path, binpkg_format):
    root, env = _linked_scenario(tmp_path, binpkg_format)
    _run(emerge_binary, env, "--buildpkgonly", "--oneshot", f"={CATEGORY}/{NAME}-1")
    unrelated = _plant_unrelated(root)
    _run(emerge_binary, env, "--usepkgonly", "--oneshot", f"={CATEGORY}/{NAME}-1")
    _assert_linked(root)
    assert os.lstat(unrelated).st_nlink == 1


@pytest.mark.parametrize("binpkg_format", ["gpkg", "xpak"])
def test_a_package_of_installed_files_keeps_the_hard_links(
    emerge_binary, tmp_path, binpkg_format
):
    """`FEATURES=unmerge-backup` packages the installed files before removing
    them; merging that package links the names again."""
    root, env = _linked_scenario(tmp_path, binpkg_format)
    _run(emerge_binary, env, "--oneshot", f"={CATEGORY}/{NAME}-1")
    backup = dict(env, FEATURES="unmerge-backup")
    _run(emerge_binary, backup, "--unmerge", f"={CATEGORY}/{NAME}-1")
    assert not (root / FILES[0]).exists()
    _run(emerge_binary, env, "--usepkgonly", "--oneshot", f"={CATEGORY}/{NAME}-1")
    _assert_linked(root)


def test_a_remote_client_merge_keeps_the_hard_links(
    emerge_binary, mrg_binary, tmp_path
):
    root, env = _linked_scenario(tmp_path)
    _run(emerge_binary, env, "--buildpkgonly", "--oneshot", f"={CATEGORY}/{NAME}-1")
    unrelated = _plant_unrelated(root)
    run = subprocess.run(
        [
            str(mrg_binary), "--getbinpkgonly",
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(root),
            "--remote-workdir", str(tmp_path / "work"),
            "--remote-etc-portage", f"server:{tmp_path / 'cfg'}",
            f"={CATEGORY}/{NAME}-1",
        ],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    assert run.returncode == 0, (run.stdout, run.stderr)
    _assert_linked(root)
    assert os.lstat(unrelated).st_nlink == 1
