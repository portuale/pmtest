"""Backlog #1373: a wrong distfile in `DISTDIR` is moved aside, not resumed.

Expected behaviour, from Portage 327efffc9 `lib/portage/package/ebuild/
fetch.py` (`_check_distfile` and `_checksum_failure_temp_file`,
`:1336-1454`): a file at the distfile's name that does not match the
Manifest is renamed to `<name>._checksum_failure_.<rand>` (Portage
`_checksum_failure_temp_file`) and a fresh download follows, rather than
resuming the wrong bytes. The atlas fixture `g22_fetch`
(`distdir_corrupt_samesize`, `distdir_corrupt_short`,
`distdir_corrupt_long`; Portage 327efffc9, 2026-12-25) shows Portage
moving each wrong file aside and installing the good one.

Temporary roots and a generated repository with real md5-cache entries.
The oracle is the exit status, the installed file, the `DISTDIR` files and
the HTTP requests (no `Range` header on the fresh download).
"""

import contextlib
import hashlib
import http.server
import os
import subprocess
import threading

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1373a"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"
DISTFILE = "a.bin"
GOOD = b"G" * 5000
BAD = b"B" * 5000


@contextlib.contextmanager
def _serve(body):
    requests = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            rng = self.headers.get("Range")
            requests.append((self.path, rng))
            start = 0
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
                if start >= len(body):
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{len(body)}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self.send_response(206)
                self.send_header(
                    "Content-Range",
                    f"bytes {start}-{len(body) - 1}/{len(body)}",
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
    (repo / "profiles/repo_name").write_text("t1373\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1373\n\n[t1373]\nlocation = {repo}\n"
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
        "\tinsinto /usr/share/t1373\n"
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


def test_a_wrong_distfile_is_moved_aside_and_refetched(emerge_binary, tmp_path):
    wrong = tmp_path / "dist" / DISTFILE
    for label, bad in (
        ("same_size", BAD),
        ("short", BAD[:100]),
        ("long", BAD + BAD),
    ):
        case = tmp_path / label
        with _serve(GOOD) as (url, requests):
            root, env = _setup(case, url)
            wrong = case / "dist" / DISTFILE
            wrong.write_bytes(bad)
            requests.clear()
            rc, out = _emerge(emerge_binary, env, ATOM)
        assert rc == 0, f"{label}: {out}"
        installed = root / "usr/share/t1373" / DISTFILE
        assert installed.read_bytes() == GOOD, label
        assert requests, label
        assert all(rng is None for _, rng in requests), (
            label,
            "a wrong final distfile must not be resumed",
            requests,
        )
        failures = [
            p for p in (case / "dist").iterdir() if "._checksum_failure_" in p.name
        ]
        assert len(failures) == 1, (label, sorted(p.name for p in (case / "dist").iterdir()))
        assert failures[0].read_bytes() == bad, label
        assert wrong.read_bytes() == GOOD, label
        assert not list((case / "dist").glob("*__download__")), label


def test_a_verified_distfile_is_reused_without_downloading(emerge_binary, tmp_path):
    with _serve(GOOD) as (url, requests):
        root, env = _setup(tmp_path, url)
        (tmp_path / "dist" / DISTFILE).write_bytes(GOOD)
        requests.clear()
        rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 0, out
    assert (root / "usr/share/t1373" / DISTFILE).read_bytes() == GOOD, out
    assert requests == [], requests
