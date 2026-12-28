"""Backlog #1381: a dropped or partial download is kept and resumed.

Expected behaviour, from Portage 327efffc9 `lib/portage/package/ebuild/
fetch.py` (`_download_suffix`, `:63`, and the partial-retention/resume
paths at `:1408-1454`, `:1557-1562`, `:1847-1855`): a failed download
leaves its short temporary file (`<name>.__download__`) for the next
candidate or run, and the next run resumes it with `RESUMECOMMAND`
(`wget -c`, sending a `Range` header) instead of starting from zero. The
atlas fixture `g22_fetch2` (`resume_across_runs`; Portage 327efffc9,
2026-12-25) leaves `a.bin.__download__` of 400000 bytes and resumes with
`Range: bytes=400000-`, while portuale removed the partial and fetched
from zero.

Temporary roots and a generated repository with real md5-cache entries.
The oracle is the exit status, the installed file, the retained
`.__download__` partial and the HTTP request headers on the second run.
"""

import contextlib
import hashlib
import http.server
import os
import subprocess
import threading

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1381a"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"
DISTFILE = "a.bin"
BIG = bytes(range(256)) * 20  # 5120 bytes
CUT = 2000


@contextlib.contextmanager
def _serve(body):
    state = {"cut": True}
    requests = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            rng = self.headers.get("Range")
            requests.append((self.path, rng))
            if state["cut"]:
                if rng:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:CUT])
                self.close_connection = True
                return
            start = 0
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
                if start >= len(body):
                    self.send_error(416)
                    return
                self.send_response(206)
                self.send_header(
                    "Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}"
                )
            else:
                self.send_response(200)
            payload = body[start:]
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", state, requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _manifest():
    return (
        f"DIST {DISTFILE} {len(BIG)} "
        f"BLAKE2B {hashlib.blake2b(BIG).hexdigest()} "
        f"SHA512 {hashlib.sha512(BIG).hexdigest()}\n"
    )


def _setup(tmp_path, url):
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
    (repo / "profiles/repo_name").write_text("t1381\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1381\n\n[t1381]\nlocation = {repo}\n"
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
        f'SRC_URI="{url}/{DISTFILE}"\n'
        'S="${WORKDIR}"\n'
        "src_unpack() { :; }\n"
        "src_install() {\n"
        "\tinsinto /usr/share/t1381\n"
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
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES"):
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


def test_a_dropped_download_is_kept_and_resumed_on_the_next_run(
    emerge_binary, tmp_path
):
    with _serve(BIG) as (url, state, requests):
        root, env = _setup(tmp_path, url)
        rc1, out1 = _emerge(emerge_binary, env, ATOM)
        assert rc1 == 1, out1
        partial = tmp_path / "dist" / f"{DISTFILE}.__download__"
        assert partial.is_file(), sorted(p.name for p in (tmp_path / "dist").iterdir())
        assert partial.stat().st_size == CUT, partial.stat().st_size
        assert not (tmp_path / "dist" / DISTFILE).exists()
        assert not (root / "usr/share/t1381" / DISTFILE).exists(), out1

        state["cut"] = False
        requests.clear()
        rc2, out2 = _emerge(emerge_binary, env, ATOM)
        assert rc2 == 0, out2
        assert (root / "usr/share/t1381" / DISTFILE).read_bytes() == BIG, out2
        assert any(rng == f"bytes={CUT}-" for _, rng in requests), requests
        assert not partial.exists()


def test_a_complete_download_leaves_no_partial_and_is_reused(
    emerge_binary, tmp_path
):
    with _serve(BIG) as (url, state, requests):
        state["cut"] = False
        root, env = _setup(tmp_path, url)
        rc, out = _emerge(emerge_binary, env, ATOM)
        assert rc == 0, out
        assert (root / "usr/share/t1381" / DISTFILE).read_bytes() == BIG, out
        names = sorted(p.name for p in (tmp_path / "dist").iterdir())
        assert DISTFILE in names, names
        assert not any("__download__" in n or "_checksum_failure_" in n for n in names)
        requests.clear()
        rc2, out2 = _emerge(emerge_binary, env, ATOM)
        assert rc2 == 0, out2
        assert requests == [], requests


def test_a_complete_leftover_download_is_used_without_the_network(
    emerge_binary, tmp_path
):
    """A run stopped between the last byte and the rename leaves a complete
    `.__download__`: it verifies, so nothing is fetched again. One wrong byte
    and the whole file is fetched."""
    with _serve(BIG) as (url, state, requests):
        state["cut"] = False
        for case, leftover, fetches in (
            ("good", BIG, 0),
            ("bad", b"x" + BIG[1:], 1),
        ):
            base = tmp_path / case
            root, env = _setup(base, url)
            (base / "dist" / f"{DISTFILE}.__download__").write_bytes(leftover)
            requests.clear()
            rc, out = _emerge(emerge_binary, env, ATOM)
            assert rc == 0, out
            assert len(requests) == fetches, (case, requests, out)
            assert (root / "usr/share/t1381" / DISTFILE).read_bytes() == BIG
