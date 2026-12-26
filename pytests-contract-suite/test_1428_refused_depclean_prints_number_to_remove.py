"""Backlog #1428: a refused `--depclean --ask` prints `Number to remove`.

Portage 327efffc9 `_emerge/unmerge.py` (`unmerge`) switches the run to
pretend mode when the `--ask` prompt is answered no, so
`_emerge/actions.py` (`action_depclean`) prints `Number to remove:` rather
than `Number removed:`. Portuale printed `Number removed: 2` while removing
nothing, as the atlas scenario `g25_ask` showed. The oracle is the exit
status, the stats label and the surviving installed packages.

Temporary roots and a generated repository.
"""

import os
import pty
import subprocess

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario


def _run_ask(emerge_binary, args, answer, env):
    """Run `--ask` with a real pty on stdin and capture stdout/stderr."""
    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(
            [str(emerge_binary), *args],
            stdin=slave,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        os.close(slave)
        slave = -1
        os.write(master, answer.encode())
        out, err = proc.communicate(timeout=300)
        return proc.returncode, out + err
    finally:
        if slave != -1:
            os.close(slave)
        os.close(master)


def _prepare(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--oneshot",
        "--nodeps",
        f"={CATEGORY}/p1073sens-1",
        f"={CATEGORY}/p1073qt-1",
    )
    assert rc == 0, out
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1073sens\n")
    return root, env


def test_depclean_ask_answered_no_prints_number_to_remove(emerge_binary, tmp_path):
    root, env = _prepare(emerge_binary, tmp_path)

    rc, out = _run_ask(
        emerge_binary, ["--depclean", "--ask"], "n\n", env
    )
    assert rc == 130, out
    assert "Quitting." in out, out
    assert "Number to remove:     1" in out, out
    assert "Number removed:" not in out, out
    assert _installed(root, "p1073qt-1"), out
    assert _installed(root, "p1073sens-1"), out


def test_depclean_ask_answered_yes_prints_number_removed(emerge_binary, tmp_path):
    """Opposite: a confirmed depclean really removes and says so."""
    root, env = _prepare(emerge_binary, tmp_path)

    rc, out = _run_ask(
        emerge_binary, ["--depclean", "--ask"], "y\n", env
    )
    assert rc == 0, out
    assert "Number removed:       1" in out, out
    assert "Number to remove:" not in out, out
    assert not _installed(root, "p1073qt-1"), out
    assert _installed(root, "p1073sens-1"), out
