"""Backlog #1376: a truncated gpkg, or one without `Manifest`, is skipped
with a warning and the ebuild is used.

Ground: Portage 327efffc9 `bintree._populate_local` (`bintree.py:1138-1199`)
reads the gpkg metadata through `gpkg.gpkg.get_metadata()` /
`unpack_metadata`, which calls `gpkg._verify_binpkg(metadata_only=True)`
(`lib/portage/gpkg.py:883-917,1673-1900`): a missing `Manifest` is
`MissingSignature`, an unreadable/truncated outer tar is
`InvalidBinaryPackageFormat`, and both are the skip class that prints
`!!! Invalid binary package: '<path>', <reason>` and lets the ebuild resolve
the atom. The atlas fixture `g22_tamper2` (row 171, 2026-12-25) shows
Portuale planning the binary and failing at merge instead. With
`--usepkgonly` (`-K`) there is no ebuild fallback, so it still fails and names
the file.

Temporary roots and a generated repository with real md5-cache entries; the
gpkg is built by `emerge --buildpkg` and its `Packages` index removed so the
file is unindexed, then damaged. The oracle is the plan rows, the warning, the
exit code and the installed file.
"""

import hashlib
import io
import os
import subprocess
import tarfile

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
        "\tdodir /usr/share/t1376\n"
        '\techo built > "${ED}"/usr/share/t1376/value || die\n'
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
    (repo / "profiles/repo_name").write_text("t1376\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1376\n\n[t1376]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
        'BINPKG_FORMAT="gpkg"\nBINPKG_COMPRESS=""\n'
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


def _build_gpkg(emerge_binary, env, pkgdir):
    rc, out, err = _emerge(emerge_binary, env, "-B", "--color=n", f"={PF}")
    assert rc == 0, (out, err)
    files = [p for p in pkgdir.rglob("*.gpkg.tar") if p.is_file()]
    assert len(files) == 1, files
    # Remove the index entry so the scan must parse the file itself.
    (pkgdir / "Packages").unlink(missing_ok=True)
    return files[0]


def _damage(built, damage):
    raw = built.read_bytes()
    if damage == "truncated":
        built.write_bytes(raw[: len(raw) // 2])
        return
    with tarfile.open(built) as container:
        members = [
            (m, container.extractfile(m).read() if m.isfile() else None)
            for m in container.getmembers()
            if not m.name.endswith("/Manifest")
        ]
    with tarfile.open(built, "w", format=tarfile.GNU_FORMAT) as container:
        for member, data in members:
            container.addfile(member, io.BytesIO(data) if data is not None else None)


@pytest.mark.parametrize("damage", ["truncated", "no_manifest"])
def test_truncated_or_manifestless_gpkg_is_skipped(
    emerge_binary, tmp_path, damage
):
    root, pkgdir, env = _setup(tmp_path)
    built = _build_gpkg(emerge_binary, env, pkgdir)
    _damage(built, damage)

    # --usepkg resolves the atom from the ebuild after warning about the file.
    rc, out, err = _emerge(emerge_binary, env, "-k", "-p", "--color=n", ATOM)
    assert rc == 0, (out, err)
    assert "[ebuild" in out, out
    assert "[binary" not in out, out
    assert "Invalid binary package" in err, err
    assert str(built) in err, err
    if damage == "no_manifest":
        assert "Manifest not found" in err, err

    # Opposite: --usepkgonly alone has no ebuild to fall back to.
    rc, out, err = _emerge(emerge_binary, env, "-K", "--color=n", ATOM)
    assert rc == 1, (out, err)
    assert "Invalid binary package" in err, err
    assert str(built) in err, err
    assert ">>> Emerging" not in out, out

    # The --usepkg merge really builds the ebuild.
    rc, out, err = _emerge(emerge_binary, env, "-k", "--color=n", ATOM)
    assert rc == 0, (out, err)
    assert ">>> Emerging (1 of 1)" in out, out
    assert ">>> Emerging binary" not in out, out
    assert (root / "usr/share/t1376/value").read_text().strip() == "built"
