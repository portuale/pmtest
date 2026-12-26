"""Backlog #1393: an already-downloaded binary is left out of "Size of downloads".

Expected behaviour, from Portage 327efffc9
`lib/portage/dbapi/bintree.py` (`download_required`) and
`lib/_emerge/resolver/output.py` (`verbose_size` / `_calc_size`): a remote
binpkg record whose file already sits in its binrepo `location` with the
index's `SIZE` and mtime needs no download, so the `-v` row suffix and
`Size of downloads:` count 0 KiB. The atlas fixture `g21_idx` `ttl`
(Portage 327efffc9, 2026-12-25) shows Portage printing `0 KiB` after the
download while portuale still counted the index `SIZE` (10 KiB).

Temporary roots and a generated repository with real md5-cache entries.
The oracle is the plan row, the `Size of downloads:` value, the exit status
and the installed file, and both solvers (`--solver=portage` and
`--solver=pubgrub`) must produce the same 0 KiB plan. The `file://` case
checks that a plain copy also gets the index `MTIME`
(`BinpkgFetcher.sync_timestamp`).
"""

import contextlib
import hashlib
import http.server
import os
import re
import shutil
import subprocess
import threading

import pytest

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1393sz"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"


@contextlib.contextmanager
def _serve(directory):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _write_ebuild(repo):
    text = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        "src_install() {\n"
        "\tdodir /usr/share/t1393\n"
        '\techo ok > "${ED}"/usr/share/t1393/value || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / PN
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / PF).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={PF}\nEAPI=8\n"
        "KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    binhost = tmp_path / "binhost"
    dl = tmp_path / "dl"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        pkgdir,
        dl,
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1393\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1393\n\n[t1393]\nlocation = {repo}\n"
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
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        DISTDIR=str(tmp_path / "dist"),
        PKGDIR=str(pkgdir),
        NOCOLOR="yes",
    )
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES", "GENTOO_MIRRORS"):
        env.pop(key, None)
    return cfg, root, pkgdir, binhost, dl, env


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


def _size_line(out):
    match = re.search(r"Size of downloads: (\d+ KiB)", out)
    assert match, out
    return match.group(1)


@pytest.mark.parametrize(
    "solver_args", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"]
)
def test_downloaded_binary_is_not_counted_in_the_download_size(
    emerge_binary, tmp_path, solver_args
):
    cfg, root, pkgdir, binhost, dl, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "-B", ATOM)
    assert rc == 0, out
    shutil.copytree(pkgdir, binhost)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
    with _serve(binhost) as base:
        (cfg / "etc/portage/binrepos.conf").write_text(
            f"[h]\nsync-uri = {base}\nlocation = {dl}\nverify-signature = false\n"
        )
        # Control: the binary has not been downloaded yet and counts.
        rc, out = _emerge(
            emerge_binary, env, "-g", "-K", "-p", "-v", *solver_args, ATOM
        )
        assert rc == 0, out
        assert _size_line(out) != "0 KiB", out

        rc, out = _emerge(emerge_binary, env, "-g", "-K", "-v", *solver_args, ATOM)
        assert rc == 0, out
        assert (root / "usr/share/t1393/value").read_text().strip() == "ok", out
        downloaded = [p for p in dl.rglob("*.gpkg.tar") if p.is_file()]
        assert downloaded, list(dl.rglob("*"))

        rc, out = _emerge(
            emerge_binary, env, "-g", "-K", "-p", "-v", *solver_args, ATOM
        )
    assert rc == 0, out
    assert _size_line(out) == "0 KiB", out
    assert "Size of downloads: 0 KiB" in out, out


def test_file_scheme_download_gets_the_index_mtime(emerge_binary, tmp_path):
    """A `file://` copy also gets the index `MTIME` (Portage
    `BinpkgFetcher.sync_timestamp`), so the next plan counts 0 KiB."""
    cfg, root, pkgdir, binhost, dl, env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "-B", ATOM)
    assert rc == 0, out
    shutil.copytree(pkgdir, binhost)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
    (cfg / "etc/portage/binrepos.conf").write_text(
        f"[h]\nsync-uri = file://{binhost}\nlocation = {dl}\nverify-signature = false\n"
    )
    rc, out = _emerge(emerge_binary, env, "-g", "-K", "-v", ATOM)
    assert rc == 0, out
    assert [p for p in dl.rglob("*.gpkg.tar") if p.is_file()], list(dl.rglob("*"))
    rc, out = _emerge(emerge_binary, env, "-g", "-K", "-p", "-v", ATOM)
    assert rc == 0, out
    assert _size_line(out) == "0 KiB", out
