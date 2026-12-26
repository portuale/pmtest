"""Backlog #1392: an unknown `mirror://` name prints a warning.

Expected behaviour, from Portage 327efffc9
`lib/portage/package/ebuild/fetch.py` (`fetch`): an `SRC_URI` entry naming a
`mirror://<name>/<path>` whose `<name>` is in neither `custommirrors` nor
`thirdpartymirrors` prints `!!! No known mirror by the name: <name>` on
stderr while the candidate list is built. The atlas fixture `g22_fetch2`
`mirror_unknown` (Portage 327efffc9, 2026-12-25) prints that line for
`mirror://nope/x/a.bin`, while portuale skipped the entry silently.

Temporary roots and a generated repository with real md5-cache entries.
The oracle is the warning text, the exit status and the installed file.
"""

import hashlib
import os
import subprocess

import pytest

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1392mir"
PF = f"{PN}-1"
ATOM = f"={CATEGORY}/{PN}-1"
DISTFILE = "a.bin"
GOOD = b"G" * 5000


def _setup(tmp_path, src_uri, mirror_line=None, mirror_body=None):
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
    (repo / "profiles/repo_name").write_text("t1392\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    if mirror_line is not None:
        (repo / "profiles/thirdpartymirrors").write_text(mirror_line + "\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1392\n\n[t1392]\nlocation = {repo}\n"
        "verify-signature = false\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{tmp_path / "pkgdir"}"\n'
        'FEATURES="-news -sandbox -usersandbox -userpriv -userfetch -usersync '
        '-pid-sandbox -network-sandbox -ipc-sandbox -mount-sandbox"\n'
        'GENTOO_MIRRORS="http://127.0.0.1:1"\n'
        'PORTAGE_COMPRESS=""\n'
    )
    ebuild = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'SRC_URI="{src_uri}"\n'
        'S="${WORKDIR}"\n'
        "src_unpack() { :; }\n"
        "src_install() {\n"
        "\tinsinto /usr/share/t1392\n"
        f'\tdoins "${{DISTDIR}}/{DISTFILE}" || die\n'
        "}\n"
    )
    (repo / CATEGORY / PN / f"{PF}.ebuild").write_text(ebuild)
    (repo / "metadata/md5-cache" / CATEGORY / PF).write_text(
        f"DEFINED_PHASES=install unpack\nDESCRIPTION={PF}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\nSRC_URI={src_uri}\n"
        f"_md5_={hashlib.md5(ebuild.encode()).hexdigest()}\n"
    )
    body = GOOD if mirror_body is None else mirror_body
    (repo / CATEGORY / PN / "Manifest").write_text(
        f"DIST {DISTFILE} {len(body)} "
        f"BLAKE2B {hashlib.blake2b(body).hexdigest()} "
        f"SHA512 {hashlib.sha512(body).hexdigest()}\n"
    )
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
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES", "GENTOO_MIRRORS"):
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


@pytest.mark.parametrize(
    "solver_args", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"]
)
def test_unknown_mirror_name_is_warned(emerge_binary, tmp_path, solver_args):
    root, env = _setup(tmp_path, "mirror://nope/x/a.bin")
    rc, out = _emerge(emerge_binary, env, *solver_args, "--quiet-build=y", ATOM)
    assert rc == 1, out
    assert "!!! No known mirror by the name: nope" in out, out
    assert "a.bin" in out, out
    assert not (root / "usr/share/t1392" / DISTFILE).exists(), out


@pytest.mark.parametrize(
    "solver_args", [[], ["--solver=pubgrub"]], ids=["portage", "pubgrub"]
)
def test_known_mirror_name_is_silent_and_fetches(emerge_binary, tmp_path, solver_args):
    """Opposite: a listed mirror name prints no unknown-mirror warning and
    serves the distfile."""
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/x/a.bin":
                self.send_response(200)
                self.send_header("Content-Length", str(len(GOOD)))
                self.end_headers()
                self.wfile.write(GOOD)
            else:
                self.send_response(404)
                self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        root, env = _setup(
            tmp_path,
            "mirror://known/x/a.bin",
            mirror_line=f"known {base}",
        )
        rc, out = _emerge(emerge_binary, env, *solver_args, ATOM)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert rc == 0, out
    assert "No known mirror" not in out, out
    assert (root / "usr/share/t1392" / DISTFILE).read_bytes() == GOOD, out
