"""Backlog #1173: remote install exit status, empty-plan moves and world."""

import shlex
import shutil
import subprocess

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY
from test_1131_remote_applies_package_moves import (
    NEW_ENTRY,
    OLD_ENTRY,
    _moved_client,
    _mrg as _moved_mrg,
)
from test_1170_remote_world_record import _install, _setup, _world


def test_a_failed_pkg_postinst_exits_one(emerge_binary, mrg_binary, tmp_path):
    """Local `emerge` exits 1 after a failed postinst; the remote run must too."""
    client, _, env = _setup(emerge_binary, tmp_path)
    rc, out = _install(mrg_binary, env, tmp_path, client, f"{CATEGORY}/p1170post")
    assert rc == 1, (rc, out)
    assert (client / "var/db/pkg" / CATEGORY / "p1170post-1" / "CONTENTS").is_file(), out
    assert _world(client) == [], out


def test_a_successful_install_exits_zero(emerge_binary, mrg_binary, tmp_path):
    client, _, env = _setup(emerge_binary, tmp_path)
    rc, out = _install(mrg_binary, env, tmp_path, client, f"{CATEGORY}/p1170tool")
    assert rc == 0, (rc, out)
    assert _installed(client, "p1170tool-1"), out


@pytest.mark.parametrize("flag", ["--verbose", "--tree"])
def test_an_empty_plan_with_a_list_flag_still_ships_moves(
    mrg_binary, fixture_env, tmp_path, flag
):
    cfg, server, client = _moved_client(tmp_path)
    out = _moved_mrg(
        mrg_binary, fixture_env, tmp_path, cfg, server, client,
        "--update", "@selected", flag,
    )
    assert ">>> Remote merged" not in out, out
    assert (client / NEW_ENTRY).is_dir(), out
    assert not (client / OLD_ENTRY).exists(), out


def test_an_empty_plan_with_ask_still_ships_moves(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _moved_client(tmp_path)
    env = dict(fixture_env)
    env.update(
        ROOT=str(server),
        PORTAGE_RUNNING_ROOT=str(server),
        PORTAGE_OVERRIDE_EPREFIX=str(server),
        PORTAGE_CONFIGROOT=str(cfg),
    )
    argv = shlex.join([
        str(mrg_binary), "--getbinpkgonly",
        "--remote-hostname", "localtest",
        "--remote-transport", "local",
        "--remote-root", str(client),
        "--remote-workdir", str(tmp_path / "work"),
        "--remote-etc-portage", f"server:{cfg}",
        "--update", "@selected", "--ask",
    ])
    run = subprocess.run(
        [shutil.which("script") or "/usr/bin/script", "-qec", argv, "/dev/null"],
        capture_output=True, text=True, check=False, env=env, input="Yes\n",
        timeout=120,
    )
    out = (run.stdout + run.stderr).replace("\r", "")
    assert run.returncode == 0, out
    assert ">>> Remote merged" not in out, out
    assert (client / NEW_ENTRY).is_dir(), out
    assert not (client / OLD_ENTRY).exists(), out


def test_noreplace_records_a_package_installed_before_world_recording(
    emerge_binary, mrg_binary, tmp_path
):
    """An install without a world entry (the old remote default) is recorded
    by a later `--noreplace` run."""
    client, _, env = _setup(emerge_binary, tmp_path)
    rc, out = _install(
        mrg_binary, env, tmp_path, client, "--oneshot", f"{CATEGORY}/p1170tool"
    )
    assert rc == 0, out
    assert _world(client) == [], out
    rc, out = _install(
        mrg_binary, env, tmp_path, client, "--noreplace", f"{CATEGORY}/p1170tool"
    )
    assert rc == 0, out
    assert _world(client) == [f"{CATEGORY}/p1170tool"], out


def _installed(client, pf):
    return (client / "var/db/pkg" / CATEGORY / pf).is_dir()
