"""Backlog #1164: package moves reach server-vdb and --remote-binpkg runs."""

import shutil
import subprocess
from pathlib import Path

from test_1129_remote_resolve_uses_client_state import _snapshot
from test_1131_remote_applies_package_moves import (
    NEW_ENTRY,
    OLD_ENTRY,
    PKG,
    _moved_client,
    _mrg,
)
from test_portuale import FIXTURES_ROOT


def _run_bundle(mrg_binary, fixture_env, tmp_path, cfg, server, client, binpkg):
    env = dict(fixture_env)
    env.update(
        ROOT=str(server),
        PORTAGE_RUNNING_ROOT=str(server),
        PORTAGE_OVERRIDE_EPREFIX=str(server),
        PORTAGE_CONFIGROOT=str(cfg),
    )
    return subprocess.run(
        [
            str(mrg_binary), "--getbinpkgonly",
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(client),
            "--remote-workdir", str(tmp_path / "work"),
            "--remote-etc-portage", f"server:{cfg}",
            "--remote-binpkg", str(binpkg),
        ],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )


def test_a_server_side_vdb_gets_the_package_moves(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    stored = tmp_path / "stored"
    (stored / "var/db").mkdir(parents=True)
    (client / "var/db/pkg").rename(stored / "var/db/pkg")
    profile = client / "etc/portage/make.profile"
    profile.parent.mkdir(parents=True, exist_ok=True)
    if not profile.is_symlink():
        profile.symlink_to(cfg / "etc/portage")
    out = _mrg(
        mrg_binary, fixture_env, tmp_path, cfg, server, client,
        "--remote-vdb", f"server:{stored / 'var/db/pkg'}",
        "--update", "@selected",
    )
    assert (stored / NEW_ENTRY / "CONTENTS").is_file(), out
    assert not (stored / OLD_ENTRY).exists(), out
    assert (client / "var/lib/portage/world").read_text() == f"{PKG}\n", out
    # What the moves do not concern stays as it was, links included.
    assert (client / "etc/portage/make.profile").is_symlink(), out
    again = _mrg(
        mrg_binary, fixture_env, tmp_path, cfg, server, client,
        "--remote-vdb", f"server:{stored / 'var/db/pkg'}",
        "--update", "@selected",
    )
    assert "package moves applied" not in again, again


def test_remote_binpkg_applies_the_package_moves_first(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    before_server = _snapshot(server)
    binpkg = Path(FIXTURES_ROOT) / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2"
    run = _run_bundle(mrg_binary, fixture_env, tmp_path, cfg, server, client, binpkg)
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert (client / NEW_ENTRY / "CONTENTS").is_file(), out
    assert not (client / OLD_ENTRY).exists(), out
    assert (client / "var/lib/portage/world").read_text() == f"{PKG}\n", out
    assert _snapshot(server) == before_server, out
