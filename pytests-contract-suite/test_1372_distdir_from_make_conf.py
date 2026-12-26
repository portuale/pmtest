"""Backlog #1372: a source merge reads `DISTDIR` from `make.conf`.

Expected behaviour, from Portage's configuration chain (`lib/portage/package/
ebuild/config.py`: the `env` layer above `make.conf`, `cnf/make.globals`'s
default below it) and the atlas fixture `g22_distdir` (row 167, 2026-12-25):
- a `RESTRICT=fetch` distfile placed in the `make.conf` `DISTDIR` is found by
  a source merge when the calling environment sets no `DISTDIR`;
- `emerge -f` fetches into the `make.conf` `DISTDIR` and the following source
  merge reuses that file without downloading it again;
- the calling environment still wins over `make.conf` when both set `DISTDIR`.

Temporary roots and a generated repository with real md5-cache entries. The
oracle is the exit status, the installed file, `$DISTDIR` and the number of
HTTP requests.
"""

import contextlib
import hashlib
import http.server
import os
import subprocess
import threading

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1372d"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"
DISTFILE = "portuale-t1372-distdir-probe.bin"
GOOD = b"G" * 5000


@contextlib.contextmanager
def _serve(body):
    requests = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _manifest():
    return (
        f"DIST {DISTFILE} {len(GOOD)} "
        f"BLAKE2B {hashlib.blake2b(GOOD).hexdigest()} "
        f"SHA512 {hashlib.sha512(GOOD).hexdigest()}\n"
    )


def _setup(tmp_path, url, restrict_fetch=False):
    restrict = 'RESTRICT="fetch"\n' if restrict_fetch else ""
    restrict_cache = "RESTRICT=fetch\n" if restrict_fetch else ""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        repo / CATEGORY / PN,
        repo / "metadata/md5-cache" / CATEGORY,
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
        tmp_path / "pkgdir",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1372\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1372\n\n[t1372]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{tmp_path / "pkgdir"}"\n'
        'FEATURES="-news -sandbox -usersandbox -userpriv -userfetch -usersync '
        '-pid-sandbox -network-sandbox -ipc-sandbox -mount-sandbox"\n'
        'GENTOO_MIRRORS=""\n'
        'PORTAGE_COMPRESS=""\n'
    )
    ebuild = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'{restrict}'
        f'SRC_URI="{url}/{DISTFILE}"\n'
        'S="${WORKDIR}"\n'
        "src_unpack() { :; }\n"
        "src_install() {\n"
        "\tinsinto /usr/share/t1372\n"
        f'\tdoins "${{DISTDIR}}/{DISTFILE}" || die\n'
        "}\n"
    )
    (repo / CATEGORY / PN / f"{PF}.ebuild").write_text(ebuild)
    (repo / "metadata/md5-cache" / CATEGORY / PF).write_text(
        f"DEFINED_PHASES=install unpack\nDESCRIPTION={PF}\nEAPI=8\n"
        f"KEYWORDS=amd64\n{restrict_cache}SLOT=0\nSRC_URI={url}/{DISTFILE}\n"
        f"_md5_={hashlib.md5(ebuild.encode()).hexdigest()}\n"
    )
    (repo / CATEGORY / PN / "Manifest").write_text(_manifest())
    (root / "var/lib/portage/world").write_text("")
    write_repo_categories(repo)

    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        PKGDIR=str(tmp_path / "pkgdir"),
        NOCOLOR="yes",
    )
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES", "DISTDIR"):
        env.pop(key, None)
    return root, env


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


def test_restrict_fetch_file_in_make_conf_distdir(emerge_binary, tmp_path):
    with _serve(GOOD) as (url, requests):
        root, env = _setup(tmp_path, url, restrict_fetch=True)
        (tmp_path / "dist" / DISTFILE).write_bytes(GOOD)
        rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 0, out
    assert requests == [], out
    installed = root / "usr/share/t1372" / DISTFILE
    assert installed.read_bytes() == GOOD, out


def test_fetched_file_is_reused_by_the_merge(emerge_binary, tmp_path):
    with _serve(GOOD) as (url, requests):
        root, env = _setup(tmp_path, url)
        rc, out = _emerge(emerge_binary, env, "-f", "--quiet-build=y", ATOM)
        assert rc == 0, out
        assert (tmp_path / "dist" / DISTFILE).read_bytes() == GOOD, out
        rc, out = _emerge(emerge_binary, env, "--quiet-build=y", ATOM)
    assert rc == 0, out
    assert len(requests) == 1, (requests, out)
    installed = root / "usr/share/t1372" / DISTFILE
    assert installed.read_bytes() == GOOD, out


def test_calling_env_distdir_wins_over_make_conf(emerge_binary, tmp_path):
    with _serve(GOOD) as (url, requests):
        root, env = _setup(tmp_path, url)
        env_dist = tmp_path / "env-dist"
        env_dist.mkdir()
        env["DISTDIR"] = str(env_dist)
        rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 0, out
    assert (env_dist / DISTFILE).read_bytes() == GOOD, out
    assert not (tmp_path / "dist" / DISTFILE).exists(), out
    assert len(requests) == 1, (requests, out)
    installed = root / "usr/share/t1372" / DISTFILE
    assert installed.read_bytes() == GOOD, out
