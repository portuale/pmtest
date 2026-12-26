"""Backlog #1374: `PORTAGE_CHECKSUM_FILTER` filters distfile digests.

A Manifest whose BLAKE2B is wrong and whose SHA512 is right must merge when
`make.conf` sets `PORTAGE_CHECKSUM_FILTER="-* SHA512"`. Expected behaviour:
Portage 327efffc9 `lib/portage/checksum.py` (`_hash_filter`,
`_apply_hash_filter`) and `lib/portage/package/ebuild/fetch.py:1034-1036`,
`:361-393` (filter applied before `_check_digests`, printing the surviving
checksum names); the atlas fixture `g22_fetch` case `filter_blake` (row 169,
2026-12-25) shows Portage installing the file from the good SHA512 while
Portuale refuses the BLAKE2B mismatch.

Without a filter every Manifest hash is verified. The calling environment
outranks `make.conf` for `PORTAGE_CHECKSUM_FILTER`, like every Portage
setting (`config.py` env layer).

Temporary roots and a generated repository with real md5-cache entries. The
oracle is the exit status, the installed file and the printed digest names.
"""

import contextlib
import hashlib
import http.server
import os
import subprocess
import threading

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1374a"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"
DISTFILE = "a.bin"
GOOD = b"G" * 5000
BAD = b"B" * 5000


@contextlib.contextmanager
def _serve(body):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _manifest():
    return (
        f"DIST {DISTFILE} {len(GOOD)} "
        f"BLAKE2B {hashlib.blake2b(BAD).hexdigest()} "
        f"SHA512 {hashlib.sha512(GOOD).hexdigest()}\n"
    )


def _setup(tmp_path, url, filter_line):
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
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1374\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1374\n\n[t1374]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{tmp_path / "pkgdir"}"\n'
        'FEATURES="-news -sandbox -usersandbox -userpriv -userfetch -usersync '
        '-pid-sandbox -network-sandbox -ipc-sandbox -mount-sandbox"\n'
        'GENTOO_MIRRORS=""\n'
        'PORTAGE_COMPRESS=""\n' + filter_line
    )
    ebuild = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'SRC_URI="{url}/{DISTFILE}"\n'
        'S="${WORKDIR}"\n'
        "src_unpack() { :; }\n"
        "src_install() {\n"
        "\tinsinto /usr/share/t1374\n"
        f'\tdoins "${{DISTDIR}}/{DISTFILE}" || die\n'
        "}\n"
    )
    (repo / CATEGORY / PN / f"{PF}.ebuild").write_text(ebuild)
    (repo / "metadata/md5-cache" / CATEGORY / PF).write_text(
        f"DEFINED_PHASES=install unpack\nDESCRIPTION={PF}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\nSRC_URI={url}/{DISTFILE}\n"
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
        DISTDIR=str(tmp_path / "dist"),
        PKGDIR=str(tmp_path / "pkgdir"),
        NOCOLOR="yes",
    )
    for key in (
        "EMERGE_DEFAULT_OPTS",
        "PORTAGE_BINHOST",
        "FEATURES",
        "PORTAGE_CHECKSUM_FILTER",
    ):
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


def test_make_conf_filter_skips_the_excluded_hash(emerge_binary, tmp_path):
    with _serve(GOOD) as url:
        root, env = _setup(
            tmp_path, url, 'PORTAGE_CHECKSUM_FILTER="-* SHA512"\n'
        )
        rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 0, out
    installed = root / "usr/share/t1374" / DISTFILE
    assert installed.read_bytes() == GOOD, out
    assert f"{DISTFILE} SHA512 size" in out, out
    assert f"{DISTFILE} BLAKE2B" not in out, out
    assert not list((tmp_path / "dist").glob("*_checksum_failure_*")), out


def test_default_filter_checks_every_hash(emerge_binary, tmp_path):
    """Opposite: no filter still refuses the wrong BLAKE2B."""
    with _serve(GOOD) as url:
        root, env = _setup(tmp_path, url, "")
        rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 1, out
    assert "BLAKE2B mismatch" in out, out
    assert not (root / "usr/share/t1374" / DISTFILE).exists(), out


def test_calling_env_filter_overrides_make_conf(emerge_binary, tmp_path):
    """The environment outranks make.conf: only the env-selected hash runs."""
    with _serve(GOOD) as url:
        root, env = _setup(
            tmp_path, url, 'PORTAGE_CHECKSUM_FILTER="-* SHA512"\n'
        )
        env["PORTAGE_CHECKSUM_FILTER"] = "BLAKE2B"
        rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 1, out
    assert "BLAKE2B mismatch" in out, out
    assert "SHA512 mismatch" not in out, out
    assert not (root / "usr/share/t1374" / DISTFILE).exists(), out
