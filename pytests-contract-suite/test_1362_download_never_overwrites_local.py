"""Backlog #1362: a download into `PKGDIR` never overwrites a local build of
the same name, and `$PKGDIR/Packages` stays right.

Ground: Portage's `bintree.get_local_repo_location` (`bintree.py:2760-2773` of
327efffc9) treats `location` unset under `PORTAGE_BINHOST` or equal to
`$PKGDIR` as "download into `$PKGDIR`"; `BinpkgFetcher` then allocates a new
path with `getname(..., allocate_new=True)` (`_allocate_filename_multi`,
`bintree.py:2613-2670`), which never reuses the path of an existing different
file (`_allocate_filename`'s own comment: "Do not create a new placeholder
to avoid overwriting existing binpkgs"), and `bintree.inject` /
`_inject_file` (`bintree.py:1913-2045`, `2214-2253`) moves the verified file
to that path and adds its own `Packages` stanza deduplicated by `PATH`, so
every file in `$PKGDIR` keeps a stanza with its own digests.

Observed reference run: portage-atlas `scenarios/cases/g21_binhostvar.py`
(`clash` and `location=PKGDIR` cases, Portage 327efffc9, 2026-12-25): Portage
saves the download as `dev-libs/a/a-1-2.gpkg.tar.partial`, leaves
`a-1-1.gpkg.tar` untouched, and writes `Packages` with two stanzas (the local
`USE=bar` build and the downloaded `USE=foo` build). Portage's `location`
man entry (`portage(5)` `binrepos.conf` section) also requires each
`location` to be a unique mirror directory; with `location = $PKGDIR` the
download shares `$PKGDIR` with local builds, so it must not clobber them.

Temporary roots and a generated repository with real md5-cache entries. The
oracle is the file bytes in `$PKGDIR`, the `Packages` stanzas and digests, and
the exit status and installed files of later offline `-K` runs.
"""

import hashlib
import os
import shutil
import subprocess
import time

import pytest

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1362clash"
PF = f"{PN}-1"
ATOM = f"{CATEGORY}/{PN}"


def _write_ebuild(repo, extra=""):
    text = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\nIUSE="foo bar"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/p1362\n"
        "\tif use foo; then\n"
        '\t\techo foo > "${ED}"/usr/share/p1362/value || die\n'
        "\telse\n"
        '\t\techo bar > "${ED}"/usr/share/p1362/value || die\n'
        "\tfi\n"
        "}\n" + extra
    )
    pkg_dir = repo / CATEGORY / PN
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / PF).write_text(
        f"DEFINED_PHASES=install{' pretend' if extra else ''}\nDESCRIPTION={PF}\nEAPI=8\nIUSE=foo bar\n"
        "KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    binhost = tmp_path / "binhost"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    for d in (pkgdir, root / "var/lib/portage", tmp_path / "pt", tmp_path / "dist"):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1362\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1362\n\n[t1362]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/package.use").write_text(f"{ATOM} bar -foo\n")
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
    for k in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES"):
        env.pop(k, None)
    return cfg, root, pkgdir, binhost, env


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


def _packages_stanzas(pkgdir):
    packages = pkgdir / "Packages"
    if not packages.exists():
        return []
    blocks = [b for b in packages.read_text().split("\n\n") if b.strip()]
    stanzas = []
    for block in blocks[1:]:
        d = {}
        for line in block.splitlines():
            if ": " in line:
                k, v = line.split(": ", 1)
                d[k] = v
        stanzas.append(d)
    return stanzas


def _only_gpkg_rel(pkgdir):
    files = [p for p in pkgdir.rglob("*.gpkg.tar") if p.is_file()]
    assert len(files) == 1, files
    return files[0].relative_to(pkgdir).as_posix()


def _assert_index_vouches_for_files(pkgdir):
    """Every stanza with a `PATH` names a live file whose digests match it, and
    every `.gpkg.tar` in `$PKGDIR` has a stanza naming its relative path."""
    stanzas = [s for s in _packages_stanzas(pkgdir) if s.get("PATH")]
    by_path = {s["PATH"]: s for s in stanzas}
    rels = [
        p.relative_to(pkgdir).as_posix()
        for p in pkgdir.rglob("*.gpkg.tar")
        if p.is_file()
    ]
    assert sorted(by_path) == sorted(rels), (sorted(by_path), sorted(rels))
    for rel, s in by_path.items():
        body = (pkgdir / rel).read_bytes()
        assert int(s["SIZE"]) == len(body), (rel, s, len(body))
        if "MD5" in s:
            assert s["MD5"] == hashlib.md5(body).hexdigest(), (rel, s)
        if "BLAKE2B" in s:
            assert s["BLAKE2B"] == hashlib.blake2b(body).hexdigest(), (rel, s)


def _publish_clash(emerge_binary, tmp_path, setup):
    """Publishes a foo build whose index `PATH` names the local bar build in
    `$PKGDIR`. Returns that relative path and the local bytes."""
    cfg, _root, pkgdir, binhost, env = setup
    rc, out = _emerge(emerge_binary, env, "-B", "--color=n", f"={ATOM}-1")
    assert rc == 0, out
    # Like g21_binhostvar's publish(): copy to `old` and empty $PKGDIR, so
    # the foo build is built with an empty $PKGDIR and lands on the same PATH.
    old = tmp_path / "old"
    shutil.copytree(pkgdir, old)
    local_rel = _only_gpkg_rel(pkgdir)
    local_bytes = (old / local_rel).read_bytes()
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()

    time.sleep(1.1)
    (cfg / "etc/portage/package.use").write_text(f"{ATOM} foo -bar\n")
    rc, out = _emerge(emerge_binary, env, "-B", "--color=n", f"={ATOM}-1")
    assert rc == 0, out
    remote_rel = _only_gpkg_rel(pkgdir)
    assert remote_rel == local_rel, (local_rel, remote_rel)
    assert (pkgdir / remote_rel).read_bytes() != local_bytes

    # Publish the foo build as the remote binhost, keep only bar in $PKGDIR.
    shutil.copytree(pkgdir, binhost)
    shutil.rmtree(pkgdir)
    shutil.copytree(old, pkgdir)
    pkglocal = pkgdir / local_rel
    assert pkglocal.read_bytes() == local_bytes
    return local_rel, local_bytes


def _use_binhost(cfg, pkgdir, binhost, how):
    if how == "binrepo_location":
        (cfg / "etc/portage/binrepos.conf").write_text(
            f"[h]\nsync-uri = file://{binhost}\nlocation = {pkgdir}\n"
            "verify-signature = false\n"
        )
    else:
        with (cfg / "etc/portage/make.conf").open("a") as f:
            f.write(
                f'PORTAGE_BINHOST="file://{binhost}"\n'
                'FEATURES="${FEATURES} binpkg-ignore-signature"\n'
            )


@pytest.mark.parametrize("how", ["binrepo_location", "portage_binhost"])
def test_download_into_pkgdir_preserves_local_build_and_index(emerge_binary, tmp_path, how):
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    local_rel, local_bytes = _publish_clash(
        emerge_binary, tmp_path, (cfg, root, pkgdir, binhost, env)
    )
    pkglocal = pkgdir / local_rel
    _use_binhost(cfg, pkgdir, binhost, how)
    rc, out = _emerge(
        emerge_binary,
        env,
        "-g",
        "-K",
        "-v",
        "--color=n",
        "--binpkg-respect-use=n",
        ATOM,
    )
    assert rc == 0, out
    assert (root / "usr/share/p1362/value").read_text().strip() == "foo", out
    # The local build of the same name is untouched, and Packages is consistent.
    assert pkglocal.read_bytes() == local_bytes, "download overwrote local build"
    _assert_index_vouches_for_files(pkgdir)
    stanzas = _packages_stanzas(pkgdir)
    assert any(s.get("PATH") == local_rel and "bar" in s.get("USE", "").split() for s in stanzas), stanzas

    # Offline local reinstall of the bar build: no download, no digest failure.
    rc, out = _emerge(emerge_binary, env, "--unmerge", "-q", "--color=n", ATOM)
    assert rc == 0, out
    shutil.rmtree(binhost)
    (cfg / "etc/portage/binrepos.conf").unlink(missing_ok=True)
    if how == "portage_binhost":
        text = (cfg / "etc/portage/make.conf").read_text()
        text = "\n".join(
            l
            for l in text.splitlines()
            if not l.startswith("PORTAGE_BINHOST=")
            and "binpkg-ignore-signature" not in l
        )
        (cfg / "etc/portage/make.conf").write_text(text + "\n")
    (cfg / "etc/portage/package.use").write_text(f"{ATOM} bar -foo\n")

    rc, out = _emerge(emerge_binary, env, "-K", "-v", "--color=n", ATOM)
    assert rc == 0, out
    assert "Digest verification failed" not in out, out
    # Multi-instance -K picks an indexed instance (Portage 327efffc9 picked
    # the foo `-2` build here); whichever it picks must pass its own digest
    # check and install its matching file content.
    content = (root / "usr/share/p1362/value").read_text().strip()
    assert content in ("bar", "foo"), out
    assert ('USE="foo -bar"' in out) == (content == "foo"), out


@pytest.mark.parametrize("identical_at_dest", [False, True])
def test_no_clash_keeps_remote_path_and_reuses_identical_file(
    emerge_binary, tmp_path, identical_at_dest
):
    """Opposite case: when `$PKGDIR` has no different file of that name (or
    already holds the exact remote bytes), the download lands at the remote
    `PATH` without renaming, and offline `-K` installs it."""
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    (cfg / "etc/portage/package.use").write_text(f"{ATOM} foo -bar\n")
    rc, out = _emerge(emerge_binary, env, "-B", "--color=n", f"={ATOM}-1")
    assert rc == 0, out
    shutil.copytree(pkgdir, binhost)
    rel = _only_gpkg_rel(pkgdir)
    remote_bytes = (binhost / rel).read_bytes()
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
    if identical_at_dest:
        (pkgdir / rel).parent.mkdir(parents=True, exist_ok=True)
        (pkgdir / rel).write_bytes(remote_bytes)
    (cfg / "etc/portage/binrepos.conf").write_text(
        f"[h]\nsync-uri = file://{binhost}\nlocation = {pkgdir}\n"
        "verify-signature = false\n"
    )

    rc, out = _emerge(
        emerge_binary,
        env,
        "-g",
        "-K",
        "-v",
        "--color=n",
        "--binpkg-respect-use=n",
        ATOM,
    )
    assert rc == 0, out
    assert (pkgdir / rel).read_bytes() == remote_bytes, (
        rel,
        _only_gpkg_rel(pkgdir),
    )
    assert sorted(p.relative_to(pkgdir).as_posix() for p in pkgdir.rglob("*.gpkg.tar")) == [rel]
    if (pkgdir / "Packages").exists():
        _assert_index_vouches_for_files(pkgdir)

    rc, out = _emerge(emerge_binary, env, "--unmerge", "-q", "--color=n", ATOM)
    assert rc == 0, out
    shutil.rmtree(binhost)
    (cfg / "etc/portage/binrepos.conf").unlink()
    rc, out = _emerge(emerge_binary, env, "-K", "-q", "--color=n", ATOM)
    assert rc == 0, out
    assert (root / "usr/share/p1362/value").read_text().strip() == "foo", out


FROM_BINHOST = ("-g", "-K", "--color=n", "--binpkg-respect-use=n", ATOM)


def test_a_clashing_download_is_saved_once(emerge_binary, tmp_path):
    """The `pkg_pretend` pass and the merge ask for the same remote file: the
    second one finds what the first saved under the new name."""
    setup = _setup(tmp_path)
    cfg, root, pkgdir, binhost, env = setup
    _write_ebuild(tmp_path / "repo", extra="pkg_pretend() { :; }\n")
    _publish_clash(emerge_binary, tmp_path, setup)
    _use_binhost(cfg, pkgdir, binhost, "binrepo_location")
    for _ in range(2):
        rc, out = _emerge(emerge_binary, env, *FROM_BINHOST)
        assert rc == 0, out
        assert (root / "usr/share/p1362/value").read_text().strip() == "foo", out
        assert len(list(pkgdir.rglob("*.gpkg.tar"))) == 2, out
    _assert_index_vouches_for_files(pkgdir)


def test_fetchonly_does_not_take_a_local_build_for_the_remote_one(emerge_binary, tmp_path):
    setup = _setup(tmp_path)
    cfg, _root, pkgdir, binhost, env = setup
    local_rel, local_bytes = _publish_clash(emerge_binary, tmp_path, setup)
    _use_binhost(cfg, pkgdir, binhost, "binrepo_location")
    for _ in range(2):
        rc, out = _emerge(emerge_binary, env, "-f", *FROM_BINHOST)
        assert rc == 0, out
        assert (pkgdir / local_rel).read_bytes() == local_bytes, out
        saved = [p.read_bytes() for p in pkgdir.rglob("*.gpkg.tar")]
        assert len(saved) == 2, out
        assert (binhost / local_rel).read_bytes() in saved, out
    # The saved download is still found when its first name is free again.
    (pkgdir / local_rel).unlink()
    rc, out = _emerge(emerge_binary, env, "-f", *FROM_BINHOST)
    assert rc == 0, out
    assert len(list(pkgdir.rglob("*.gpkg.tar"))) == 1, out
