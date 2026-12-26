"""Backlog #1375: a malformed, unindexed `.tbz2`/`.xpak` in `PKGDIR` is
skipped with a warning, and the ebuild serves the atom.

Ground: Portage 327efffc9 `bintree._populate_local` (`bintree.py:1138-1199`)
reads an unindexed binpkg's metadata through `_read_metadata`; a broken xpak
makes `tbz2.scan`/`get_data` return no metadata, which is its
`InvalidBinaryPackageFormat`/missing-metadata skip class: Portage prints
`!!! Invalid binary package: '<path>'` and keeps going, so the ebuild resolves
the atom. The atlas fixture `g21_bad` (row 170, 2026-12-25) shows the
difference: Portuale aborts the scan on the file. With `--usepkgonly` (`-K`)
there is no ebuild to fall back to, so the run must still fail and name the
file in its warning.

Temporary roots and a generated repository with real md5-cache entries. The
oracle is the plan rows, the warning, the exit code and the installed file.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "a"
PF = "a-1"
ATOM = f"{CATEGORY}/{PN}"


def _write_ebuild(repo):
    text = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/t1375\n"
        '\techo built > "${ED}"/usr/share/t1375/value || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / PN
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / PF).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={PF}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        pkgdir,
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1375\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1375\n\n[t1375]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
        'FEATURES="-news -sandbox -usersandbox -userpriv -userfetch -usersync '
        '-pid-sandbox -network-sandbox -ipc-sandbox -mount-sandbox"\n'
        'PORTAGE_COMPRESS=""\n'
    )
    (root / "var/lib/portage/world").write_text("")
    _write_ebuild(repo)
    write_repo_categories(repo)

    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        DISTDIR=str(tmp_path / "dist"),
        PKGDIR=str(pkgdir),
        NOCOLOR="yes",
    )
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES"):
        env.pop(key, None)
    return root, pkgdir, env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout, run.stderr


@pytest.mark.parametrize(
    "rel",
    ["dev-libs/a-1.tbz2", "dev-libs/a/a-1-1.xpak"],
    ids=["tbz2", "xpak"],
)
def test_malformed_unindexed_xpak_is_skipped(emerge_binary, tmp_path, rel):
    root, pkgdir, env = _setup(tmp_path)
    junk = pkgdir / rel
    junk.parent.mkdir(parents=True, exist_ok=True)
    junk.write_bytes(b"not an xpak binary package\n" * 4)
    assert not (pkgdir / "Packages").exists()

    # --usepkg resolves the atom from the ebuild after warning about the file.
    rc, out, err = _emerge(emerge_binary, env, "-k", "-p", "--color=n", ATOM)
    assert rc == 0, (out, err)
    assert "[ebuild" in out, out
    assert "[binary" not in out, out
    assert "Invalid binary package" in err, err
    assert str(junk) in err, err

    # Opposite: --usepkgonly alone has no ebuild to fall back to.
    rc, out, err = _emerge(emerge_binary, env, "-K", "--color=n", ATOM)
    assert rc == 1, (out, err)
    assert "Invalid binary package" in err, err
    assert str(junk) in err, err
    assert ">>> Emerging" not in out, out

    # The --usepkg merge really builds the ebuild.
    rc, out, err = _emerge(emerge_binary, env, "-k", "--color=n", ATOM)
    assert rc == 0, (out, err)
    assert ">>> Emerging (1 of 1)" in out, out
    assert ">>> Emerging binary" not in out, out
    assert (root / "usr/share/t1375/value").read_text().strip() == "built"
