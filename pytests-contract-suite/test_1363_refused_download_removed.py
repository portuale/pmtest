"""Backlog #1363: a download refused as unsigned is removed from `PKGDIR`.

A host named only in `PORTAGE_BINHOST` verifies signatures by default
(`binrepos.conf` `verify-signature` defaults to true; `portage(5)`:
"Controls whether PGP signatures should be verified for binary packages from
this repository. Defaults to true."), and refusing the unsigned gpkg is the
owner's decision (backlog #1377). What must not happen next is leaving that
refused archive in `$PKGDIR`, where `emerge -K` (local binaries only, no
remote signature policy) installs it without the check. A package refused by
the configured signature policy must never reach the filesystem or the VDB
through the package manager itself (charter: a healthy installation).

The scenario mirrors the `refused then -K` steps of portage-atlas
`scenarios/cases/g21_binhostvar.py` (Portage 327efffc9 compared 2026-12-25):
build locally, publish to a binhost, download with `-g -K` (refused), delete
the binhost, then run `-K`. Portage 327efffc9 leaves no unverified local build
behind for a refused install; portuale's refusal wording is its own pinned
shape (`binpkg appears unsigned`, `GnuPG verification failed`).

Temporary roots and a generated repository with real md5-cache entries. The
oracle is the exit status, the message words, `$PKGDIR` contents, and the
installed files and database.
"""

import hashlib
import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

from conftest import write_repo_categories

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"

CATEGORY = "dev-libs"
PN = "p1363unsigned"
PF = f"{PN}-1"
ATOM = f"{CATEGORY}/{PN}"


def _write_ebuild(repo):
    text = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\nIUSE=""\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/p1363\n"
        '\techo unsigned > "${ED}"/usr/share/p1363/value || die\n'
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
    """Build a local gpkg, publish it to a `file://` binhost, empty `$PKGDIR`."""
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
    (repo / "profiles/repo_name").write_text("t1363\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1363\n\n[t1363]\nlocation = {repo}\n"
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


def _gpkgs(pkgdir):
    return sorted(p for p in pkgdir.rglob("*.gpkg.tar") if p.is_file())


def test_refused_unsigned_download_is_not_left_for_dash_K(emerge_binary, tmp_path):
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "-B", "--color=n", f"={ATOM}-1")
    assert rc == 0, out
    shutil.copytree(pkgdir, binhost)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
    with (cfg / "etc/portage/make.conf").open("a") as f:
        f.write(f'PORTAGE_BINHOST="file://{binhost}"\n')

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
    assert rc != 0, out
    assert "GnuPG verification failed" in out and "appears unsigned" in out, out
    assert not (root / "usr/share/p1363/value").exists(), out
    assert not (root / "var/db/pkg" / CATEGORY / PF).exists(), out
    # The refused archive and any index stanza vouching for it are gone.
    assert _gpkgs(pkgdir) == [], (pkgdir, _gpkgs(pkgdir))
    assert not [s for s in _packages_stanzas(pkgdir) if s.get("PATH")], out

    # Binhost goes away: the next local-only -K must not install it either.
    shutil.rmtree(binhost)
    rc, out = _emerge(emerge_binary, env, "-K", "-q", "--color=n", ATOM)
    assert rc != 0, out
    assert not (root / "usr/share/p1363/value").exists(), out
    assert not (root / "var/db/pkg" / CATEGORY / PF).exists(), out


def test_verify_signature_false_download_is_kept_and_reinstalls_offline(
    emerge_binary, tmp_path
):
    """Control step: a binrepo with `verify-signature = false` (and `location`
    in `$PKGDIR`) is not refused, keeps its verified download in `$PKGDIR`,
    and a later local `-K` installs it after the binhost is gone."""
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "-B", "--color=n", f"={ATOM}-1")
    assert rc == 0, out
    shutil.copytree(pkgdir, binhost)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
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
    assert (root / "usr/share/p1363/value").read_text().strip() == "unsigned", out
    assert _gpkgs(pkgdir), "accepted download stays in PKGDIR"

    rc, out = _emerge(emerge_binary, env, "--unmerge", "-q", "--color=n", ATOM)
    assert rc == 0, out
    shutil.rmtree(binhost)
    (cfg / "etc/portage/binrepos.conf").unlink()
    rc, out = _emerge(emerge_binary, env, "-K", "-q", "--color=n", ATOM)
    assert rc == 0, out
    assert (root / "usr/share/p1363/value").read_text().strip() == "unsigned", out


def _resign_without_image_signature(manifest, keyring):
    records = [
        line
        for line in manifest.decode().splitlines()
        if line.startswith("DATA ") and " image.tar.gz.sig " not in f"{line} "
    ]
    return subprocess.run(
        ["gpg", "--homedir", str(keyring), "--batch", "--clearsign"]
        + ["--pinentry-mode", "loopback", "--passphrase", "GentooTest"]
        + ["--digest-algo", "SHA512", "--output", "-"],
        input=("\n".join(records) + "\n").encode(),
        capture_output=True,
        check=True,
    ).stdout


def test_download_with_one_unsigned_member_is_not_left_for_dash_K(emerge_binary, tmp_path):
    """The signed Manifest verifies, but the signature of the image is gone:
    another refusal of the same policy, with other words."""
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    keyring = tmp_path / "keyring"
    shutil.copytree(FIXTURES / "helpers/gpg-keyring", keyring)
    keyring.chmod(0o700)
    env["BINPKG_GPG_VERIFY_GPG_HOME"] = str(keyring)
    rel = "dev-libs/gpgsignedpkg/gpgsignedpkg-1.0-1.gpkg.tar"
    stripped = binhost / rel
    stripped.parent.mkdir(parents=True)
    source = FIXTURES / "pkgdir/dev-libs/gpgsignedpkg-1.0.gpkg.tar"
    with tarfile.open(source) as signed, tarfile.open(stripped, "w") as out:
        for member in signed:
            if member.name.endswith("image.tar.gz.sig"):
                continue
            data = signed.extractfile(member).read()
            if member.name.endswith("/Manifest"):
                data = _resign_without_image_signature(data, keyring)
                member.size = len(data)
            out.addfile(member, io.BytesIO(data))
    body = stripped.read_bytes()
    (binhost / "Packages").write_text(
        "ARCH: amd64\nPACKAGES: 1\nTIMESTAMP: 1700000000\nVERSION: 0\n\n"
        "BUILD_ID: 1\nCPV: dev-libs/gpgsignedpkg-1.0\nEAPI: 8\nKEYWORDS: amd64\n"
        f"MD5: {hashlib.md5(body).hexdigest()}\nPATH: {rel}\n"
        f"SIZE: {len(body)}\nSLOT: 0\n\n"
    )
    with (cfg / "etc/portage/make.conf").open("a") as f:
        f.write(f'PORTAGE_BINHOST="file://{binhost}"\n')

    rc, out = _emerge(
        emerge_binary, env, "-g", "-K", "-v", "--color=n", "dev-libs/gpgsignedpkg"
    )
    assert rc != 0, out
    assert "signature not found" in out, out
    assert not (root / "var/db/pkg/dev-libs/gpgsignedpkg-1.0").exists(), out
    assert _gpkgs(pkgdir) == [], out
    assert not [s for s in _packages_stanzas(pkgdir) if s.get("PATH")], out
