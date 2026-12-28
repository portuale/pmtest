"""A remote `mrg` client gets the repositories' `profiles/updates` moves: the
plan is made on the moved state, and the client's own binary applies them
before anything is merged. A preview, and a refused run, leave the client
alone. Charter property 3.
"""

import shutil
import subprocess

from test_1129_remote_resolve_uses_client_state import (
    PKG, _install, _mrg, _row, _trees, _write,
)

OLD = "dev-libs/binpkgrmold"
NEW_ENTRY = "var/db/pkg/dev-libs/binpkgrmpkg-1.0"
OLD_ENTRY = "var/db/pkg/dev-libs/binpkgrmold-1.0"


def _moved_client(tmp_path):
    """A client holding the package under its old name, and an overlay whose
    updates rename it."""
    cfg, server, client = _trees(tmp_path)
    moves = tmp_path / "movesrepo"
    _write(moves / "profiles/repo_name", "movesrepo\n")
    _write(moves / "profiles/updates/1Q-2026", f"move {OLD} {PKG}\n")
    _write(moves / "metadata/layout.conf", "masters = testrepo\n")
    _write(cfg / "etc/portage/repos.conf/movesrepo.conf",
           f"[movesrepo]\nlocation = {moves}\n")
    _install(client, f"{OLD}-1.0")
    (client / OLD_ENTRY / "repository").write_text("movesrepo\n")
    _write(client / "var/lib/portage/world", f"{OLD}\n")
    return cfg, server, client


def _snapshot(top):
    return {
        str(p.relative_to(top)): p.read_bytes()
        for p in top.rglob("*") if p.is_file()
    }


def test_the_preview_plans_the_moved_state_and_changes_nothing(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    before = _snapshot(client)
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--pretend", PKG)
    assert _row(out) == "R", out
    assert "Performing Global Updates" in out, out
    assert _snapshot(client) == before


def test_a_real_run_applies_the_moves_on_the_client_once(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    _write(client / "etc/portage/package.use/local", f"{OLD} foo\n")
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client, PKG)
    assert f">>> Remote merged {PKG}-1.0" in out, out
    assert (client / NEW_ENTRY / "CONTENTS").is_file(), out
    assert not (client / OLD_ENTRY).exists(), out
    assert (client / "var/lib/portage/world").read_text() == f"{PKG}\n"
    # `/etc` is protected: the rewrite waits beside the user's file.
    pending = list((client / "etc/portage/package.use").glob("._cfg*_local"))
    assert len(pending) == 1 and PKG in pending[0].read_text(), out
    assert "1Q-2026" in (client / "var/cache/edb/mtimedb").read_text()
    assert not (server / "var/lib/portage").exists()

    again = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
                 "--pretend", PKG)
    assert _row(again) == "R", again
    assert "Performing Global Updates" not in again, again


def test_a_run_with_nothing_to_merge_still_applies_them(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--update", "@selected")
    assert ">>> Remote merged" not in out, out
    assert (client / NEW_ENTRY).is_dir(), out
    assert not (client / OLD_ENTRY).exists(), out


def test_a_client_vdb_outside_the_root_is_refused_before_shipping(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    (client / "var/db/pkg").rename(elsewhere)
    before = _snapshot(client), _snapshot(elsewhere)
    env = dict(fixture_env, ROOT=str(server), PORTAGE_CONFIGROOT=str(cfg),
               PORTAGE_RUNNING_ROOT=str(server),
               PORTAGE_OVERRIDE_EPREFIX=str(server))
    run = subprocess.run(
        [str(mrg_binary), "--getbinpkgonly",
         "--remote-hostname", "localtest", "--remote-transport", "local",
         "--remote-root", str(client),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"server:{cfg}",
         "--remote-vdb", f"client:{elsewhere}", PKG],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    assert run.returncode == 1, run.stdout + run.stderr
    assert "package moves" in run.stderr, run.stderr
    assert (_snapshot(client), _snapshot(elsewhere)) == before


def test_a_server_side_vdb_previews_the_moved_state_and_changes_nothing(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    stored = tmp_path / "stored"
    (stored / "var/db").mkdir(parents=True)
    (client / "var/db/pkg").rename(stored / "var/db/pkg")
    before = _snapshot(stored)
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--remote-vdb", f"server:{stored / 'var/db/pkg'}",
               "--pretend", PKG)
    assert _row(out) == "R", out
    assert "Performing Global Updates" in out, out
    assert _snapshot(stored) == before


def test_an_unprotected_user_mask_moves_before_the_plan(
    mrg_binary, fixture_env, tmp_path
):
    """The client's own `package.mask` of the old name must hide the new one
    in the preview, as it will once the client has applied the move."""
    cfg, server, client = _moved_client(tmp_path)
    with (cfg / "etc/portage/make.conf").open("a") as conf:
        conf.write('CONFIG_PROTECT_MASK="/etc/portage"\n')
    shutil.copytree(cfg / "etc/portage", client / "etc/portage", symlinks=True)
    with (client / "etc/portage/package.mask").open("a") as mask:
        mask.write(f"{OLD}\n")
    before = _snapshot(client)
    env = dict(fixture_env, ROOT=str(server), PORTAGE_CONFIGROOT=str(cfg),
               PORTAGE_RUNNING_ROOT=str(server),
               PORTAGE_OVERRIDE_EPREFIX=str(server))
    run = subprocess.run(
        [str(mrg_binary), "--getbinpkgonly", "--pretend",
         "--remote-hostname", "localtest", "--remote-transport", "local",
         "--remote-root", str(client),
         "--remote-workdir", str(tmp_path / "work"),
         "--remote-etc-portage", f"client:{client / 'etc/portage'}", PKG],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    assert run.returncode != 0, run.stdout + run.stderr
    assert "masked" in run.stdout + run.stderr, run.stdout + run.stderr
    assert _snapshot(client) == before


def test_a_remote_run_never_moves_the_servers_own_state(
    mrg_binary, fixture_env, tmp_path
):
    """The server holds the old name too: a remote run, preview or real,
    resolves on copies of the client's state and leaves the server's alone."""
    cfg, server, client = _moved_client(tmp_path)
    _install(server, f"{OLD}-1.0")
    (server / OLD_ENTRY / "repository").write_text("movesrepo\n")
    _write(server / "var/lib/portage/world", f"{OLD}\n")
    def state():
        # Index and package caches are the server's to write.
        return {k: v for k, v in _snapshot(server).items()
                if not k.startswith("var/cache/")}

    before = state()
    for extra in (["--pretend"], []):
        _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
             *extra, PKG)
        assert state() == before, extra
