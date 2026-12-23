"""Backlog #1168: a remote `@world` update with the short forms `-uDN`, as an
agent `mrg` job sends it. The preview changes nothing; the run updates the
client root."""

import subprocess

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)


def test_a_remote_world_update_previews_then_updates(
    emerge_binary, mrg_binary, tmp_path
):
    client, env = _scenario(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1073qt-1")
    assert rc == 0, out
    (client / "var/lib/portage/world").write_text(f"{CATEGORY}/p1073qt\n")
    rc, out = _emerge(
        emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
        f"={CATEGORY}/p1073qt-2",
    )
    assert rc == 0, out
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)

    def remote(*extra):
        run = subprocess.run(
            [
                str(mrg_binary), "--getbinpkgonly", "-uDN", *extra,
                "--remote-hostname", "localtest",
                "--remote-transport", "local",
                "--remote-root", str(client),
                "--remote-workdir", str(tmp_path / "work"),
                "--remote-etc-portage", f"server:{tmp_path / 'cfg'}",
                "@world",
            ],
            capture_output=True, text=True, check=False,
            env=dict(env, ROOT=str(server)), stdin=subprocess.DEVNULL,
        )
        return run.returncode, run.stdout + run.stderr

    rc, out = remote("--pretend")
    assert rc == 0, out
    assert "would ship 1 unit(s)" in out, out
    assert _installed(client, "p1073qt-1") and not _installed(client, "p1073qt-2"), out
    rc, out = remote()
    assert rc == 0, out
    assert _installed(client, "p1073qt-2") and not _installed(client, "p1073qt-1"), out
