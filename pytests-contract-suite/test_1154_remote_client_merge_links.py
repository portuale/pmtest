"""Backlog #1154: the remote client merge checks the inode of a link source.

Two image paths that reach one destination through a directory symlink can
replace the file an earlier hard-linked name points at.  A later name of the
hard link must keep the image content it had, not borrow the replacement.
Charter property 6 (a package's files are what its image holds).
"""

import hashlib

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario
from test_1167_remote_unmerge import _mrg


def _ebuild(repo, version, text):
    pf = f"p1154-{version}"
    pkg_dir = repo / CATEGORY / "p1154"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        "SLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _old_ebuild(repo):
    _ebuild(
        repo,
        "0",
        'EAPI=8\nDESCRIPTION="p1154 old"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/p1154\n"
        "\tdosym m /usr/share/p1154/z\n"
        "}\n",
    )


def _new_ebuild(repo):
    _ebuild(
        repo,
        "1",
        'EAPI=8\nDESCRIPTION="p1154 new"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/p1154/a /usr/share/p1154/m /usr/share/p1154/z\n"
        "\tprintf 'X\\n' > \"${ED}/usr/share/p1154/z/a\" || die\n"
        "\tln \"${ED}/usr/share/p1154/z/a\" \"${ED}/usr/share/p1154/a/b\" || die\n"
        "\tprintf 'Y\\n' > \"${ED}/usr/share/p1154/m/a\" || die\n"
        "}\n",
    )


def test_a_later_hard_link_keeps_its_content_after_a_symlink_replaces_the_first(
    emerge_binary, mrg_binary, tmp_path
):
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _old_ebuild(repo)
    _new_ebuild(repo)
    # The old package leaves z -> m on the client; the new image carries a
    # real z/ directory and files under both z/ and m/.
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1154-0")
    assert rc == 0, out
    assert (client / "usr/share/p1154/z").is_symlink(), out
    rc, out = _emerge(
        emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
        f"={CATEGORY}/p1154-1",
    )
    assert rc == 0, out
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    rc, _, out = _mrg(
        mrg_binary, dict(env, ROOT=str(server)), tmp_path, client,
        "--getbinpkgonly", f"={CATEGORY}/p1154-1",
    )
    assert rc == 0, out
    assert _installed(client, "p1154-1"), out
    assert (client / "usr/share/p1154/a/b").read_bytes() == b"X\n", out
    assert (client / "usr/share/p1154/m/a").read_bytes() == b"Y\n", out
