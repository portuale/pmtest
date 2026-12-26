"""Backlog #1382: a failed binhost download is kept under its failure name.

Expected behaviour, from Portage 327efffc9 `_emerge/BinpkgVerifier.py`
(`_start`, `_digest_exception`) and `lib/portage/package/ebuild/fetch.py`
(`_checksum_failure_temp_file`, which renames the file to
`<name>._checksum_failure_.<rand>`): a downloaded binpkg whose size or
digests fail the remote index record is renamed from `<file>.partial` to
`<file>.partial._checksum_failure_.<rand>`, leaving the bytes to inspect
and never a file under the real name. The atlas fixture `g21_remote`
(`corrupt` and `trunc`; Portage 327efffc9, 2026-12-25) leaves
`dl-h/dev-libs/a/a-1-1.gpkg.tar.partial._checksum_failure_.<rand>` and
prints `File renamed to '<path>'`, while portuale removed the `.partial`.

Temporary roots and a generated repository with real md5-cache entries.
The oracle is the exit status, the installed files and database, and the
files in the download directory.
"""

import hashlib
import os
import shutil
import subprocess

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1382fail"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"


def _write_ebuild(repo):
    text = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\nIUSE=""\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/t1382\n"
        '\techo ok > "${ED}"/usr/share/t1382/value || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / PN
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / PF).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={PF}\nEAPI=8\nIUSE=\n"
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
    (repo / "profiles/repo_name").write_text("t1382\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1382\n\n[t1382]\nlocation = {repo}\n"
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
    for k in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES"):
        env.pop(k, None)
    return cfg, root, pkgdir, binhost, env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--color=n", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=180,
    )
    return run.returncode, run.stdout + run.stderr


def _publish(cfg, pkgdir, binhost, env, emerge_binary, corrupt):
    rc, out = _emerge(emerge_binary, env, "-B", ATOM)
    assert rc == 0, out
    shutil.copytree(pkgdir, binhost)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
    rels = sorted(
        p.relative_to(binhost).as_posix()
        for p in binhost.rglob("*.gpkg.tar")
        if p.is_file()
    )
    assert len(rels) == 1, rels
    rel = rels[0]
    if corrupt:
        target = binhost / rel
        body = bytearray(target.read_bytes())
        body[len(body) // 2] ^= 1
        target.write_bytes(bytes(body))
    (cfg / "etc/portage/binrepos.conf").write_text(
        f"[h]\nsync-uri = file://{binhost}\nlocation = {pkgdir}\n"
        "verify-signature = false\n"
    )
    return rel


def test_a_failed_binhost_download_is_kept_under_its_failure_name(
    emerge_binary, tmp_path
):
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    rel = _publish(cfg, pkgdir, binhost, env, emerge_binary, corrupt=True)
    closed = (binhost / rel).read_bytes()
    rc, out = _emerge(emerge_binary, env, "-G", "-v", ATOM)
    assert rc == 1, out
    assert "mismatch" in out, out
    assert "_checksum_failure_" in out, out
    files = sorted(
        p.relative_to(pkgdir).as_posix() for p in pkgdir.rglob("*") if p.is_file()
    )
    failures = [f for f in files if f.endswith("_checksum_failure_") or "_checksum_failure_." in f]
    assert len(failures) == 1, files
    assert failures[0].startswith(f"{rel}.partial._checksum_failure_."), failures
    assert (pkgdir / failures[0]).read_bytes() == closed
    assert not (pkgdir / rel).exists(), files
    assert not (pkgdir / f"{rel}.partial").exists(), files
    assert not (pkgdir / "Packages").exists(), files
    assert not (root / "usr/share/t1382/value").exists(), out
    assert not (root / "var/db/pkg" / CATEGORY / PF).exists(), out


def test_a_verified_binhost_download_is_kept_under_its_real_name(
    emerge_binary, tmp_path
):
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    rel = _publish(cfg, pkgdir, binhost, env, emerge_binary, corrupt=False)
    source = (binhost / rel).read_bytes()
    rc, out = _emerge(emerge_binary, env, "-G", "-v", ATOM)
    assert rc == 0, out
    assert (root / "usr/share/t1382/value").read_text().strip() == "ok", out
    assert (pkgdir / rel).read_bytes() == source
    files = sorted(
        p.relative_to(pkgdir).as_posix() for p in pkgdir.rglob("*") if p.is_file()
    )
    assert not any("_checksum_failure_" in f or f.endswith(".partial") for f in files), files
    assert rel in files, files
    assert (pkgdir / "Packages").is_file(), files
