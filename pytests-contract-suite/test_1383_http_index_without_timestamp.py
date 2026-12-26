"""Backlog #1383: an HTTP binhost index without `TIMESTAMP` uses `Last-Modified`.

Expected behaviour, from Portage 327efffc9 `lib/portage/dbapi/bintree.py`
(`_populate_remote_repo`): when the fetched index carries no `TIMESTAMP`
header, Portage takes the HTTP response's `Last-Modified` header as the
remote timestamp instead of dropping the index; only an index with neither
`TIMESTAMP` nor `Last-Modified` is rejected with
`!!! [<name>] Binhost package index  has no TIMESTAMP field.` The atlas
fixture `g21_idx` `no TIMESTAMP` (Portage 327efffc9, 2026-12-25) merges the
package from the server's `Last-Modified`, while portuale rejected the
index and exited 1.

Temporary roots, a generated repository with real md5-cache entries and a
loopback HTTP binhost. The oracle is the exit status, the installed file,
and the warning text.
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
PN = "p1383idx"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"


@contextlib.contextmanager
def _serve(directory, *, last_modified=True):
    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(directory), **kwargs)

        def log_message(self, *args):
            pass

        def send_header(self, keyword, value):
            if not last_modified and keyword.lower() == "last-modified":
                return
            super().send_header(keyword, value)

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
        "\tdodir /usr/share/t1383idx\n"
        '\techo ok > "${ED}"/usr/share/t1383idx/value || die\n'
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
    (repo / "profiles/repo_name").write_text("t1383\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1383\n\n[t1383]\nlocation = {repo}\n"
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


def _publish_without_timestamp(emerge_binary, cfg, pkgdir, binhost, env):
    rc, out = _emerge(emerge_binary, env, "-B", ATOM)
    assert rc == 0, out
    shutil.copytree(pkgdir, binhost)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
    index = binhost / "Packages"
    text = re.sub(r"(?m)^TIMESTAMP: .*\n", "", index.read_text())
    assert "TIMESTAMP:" not in text, text
    index.write_text(text)
    for extra in ("Packages.gz", "Packages.zst"):
        path = binhost / extra
        if path.exists():
            path.unlink()


def _write_binrepos(cfg, base, dl):
    (cfg / "etc/portage/binrepos.conf").write_text(
        f"[h]\nsync-uri = {base}\nlocation = {dl}\nverify-signature = false\n"
    )


@pytest.mark.parametrize(
    "solver_args", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"]
)
def test_http_index_without_timestamp_uses_last_modified(
    emerge_binary, tmp_path, solver_args
):
    cfg, root, pkgdir, binhost, dl, env = _setup(tmp_path)
    _publish_without_timestamp(emerge_binary, cfg, pkgdir, binhost, env)
    with _serve(binhost, last_modified=True) as base:
        _write_binrepos(cfg, base, dl)
        rc, out = _emerge(emerge_binary, env, "-g", "-K", "-v", *solver_args, ATOM)
    assert rc == 0, out
    assert "has no TIMESTAMP field" not in out, out
    assert (root / "usr/share/t1383idx/value").read_text().strip() == "ok", out
    assert (root / "var/db/pkg" / CATEGORY / PF).is_dir(), out


@pytest.mark.parametrize(
    "solver_args", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"]
)
def test_http_index_with_neither_timestamp_nor_last_modified_is_dropped(
    emerge_binary, tmp_path, solver_args
):
    """Opposite: with neither header the index is still rejected with
    Portage's warning and nothing is merged."""
    cfg, root, pkgdir, binhost, dl, env = _setup(tmp_path)
    _publish_without_timestamp(emerge_binary, cfg, pkgdir, binhost, env)
    with _serve(binhost, last_modified=False) as base:
        _write_binrepos(cfg, base, dl)
        rc, out = _emerge(emerge_binary, env, "-g", "-K", "-v", *solver_args, ATOM)
    assert rc == 1, out
    assert "has no TIMESTAMP field" in out, out
    assert not (root / "usr/share/t1383idx/value").exists(), out
