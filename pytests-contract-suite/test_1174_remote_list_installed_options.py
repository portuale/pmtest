"""Backlog #1174: `--remote-list-installed` refuses options it would ignore."""

import subprocess

import pytest

OPTIONS = [
    "--update",
    "--deep",
    "--newuse",
    "--oneshot",
    "--deselect",
    "--pretend",
]


@pytest.mark.parametrize("option", OPTIONS)
def test_the_listing_refuses_a_run_option_it_does_not_use(mrg_binary, tmp_path, option):
    root = tmp_path / "root"
    (root / "var/db/pkg").mkdir(parents=True)
    work = tmp_path / "work"
    work.mkdir()
    run = subprocess.run(
        [
            str(mrg_binary),
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(root),
            "--remote-workdir", str(work),
            "--remote-list-installed",
            option,
        ],
        capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
    )
    assert run.returncode == 2, (run.stdout, run.stderr)
    assert (
        f"--remote-list-installed cannot be combined with {option}"
        in run.stderr
    ), run.stderr


def test_the_plain_listing_still_prints_the_client_packages(mrg_binary, tmp_path):
    root = tmp_path / "root"
    entry = root / "var/db/pkg/dev-libs/p1174-1"
    entry.mkdir(parents=True)
    (entry / "SLOT").write_text("0\n")
    (entry / "repository").write_text("testrepo\n")
    (entry / "BUILD_TIME").write_text("1700000000\n")
    work = tmp_path / "work"
    work.mkdir()
    run = subprocess.run(
        [
            str(mrg_binary),
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(root),
            "--remote-workdir", str(work),
            "--remote-list-installed",
        ],
        capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL,
    )
    assert run.returncode == 0, (run.stdout, run.stderr)
    assert '"cpv":"dev-libs/p1174-1"' in run.stdout, run.stdout
