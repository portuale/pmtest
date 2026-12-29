"""Backlog #1465: a client is changed only from a directory that no other
user of that client controls.

`--remote-workdir` defaults to `/var/tmp/portage-remote`, a name anybody on the
client can create first. The phases and the merge scripts run from there, so
its owner could replace them while root runs them. Expected values: the
charter puts security before convenience; the text is portuale's own.
"""

import subprocess

import pytest


def _run(mrg_binary, fixture_env, tmp_path, work, *args):
    root = tmp_path / "client"
    (root / "var/db/pkg").mkdir(parents=True)
    run = subprocess.run(
        [
            str(mrg_binary), *args,
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(root),
            "--remote-workdir", str(work),
        ],
        capture_output=True, text=True, check=False, env=dict(fixture_env),
        stdin=subprocess.DEVNULL, timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def test_a_missing_work_directory_is_made_and_kept(mrg_binary, fixture_env, tmp_path):
    """It stays: a directory removed again could be made by somebody else."""
    work = tmp_path / "work"
    rc, out = _run(mrg_binary, fixture_env, tmp_path, work)
    assert rc == 0, out
    assert "workdir-usable: ok" in out, out
    # Packages are unpacked here, so other users may not look inside (#1481).
    assert work.stat().st_mode & 0o7777 == 0o700


@pytest.mark.parametrize("how", ["writable", "sticky", "link"])
def test_a_work_directory_open_to_others_is_refused(
    mrg_binary, fixture_env, tmp_path, how
):
    work = tmp_path / "work"
    work.mkdir()
    if how == "link":
        link = tmp_path / "link"
        link.symlink_to(work)
        work.chmod(0o777)
        work = link
    else:
        work.chmod(0o777 if how == "writable" else 0o1777)
    rc, out = _run(mrg_binary, fixture_env, tmp_path, work)
    assert rc != 0, out
    assert "client workdir is open to other users" in out, out


def test_the_users_own_work_directory_is_used(mrg_binary, fixture_env, tmp_path):
    work = tmp_path / "work"
    work.mkdir(mode=0o700)
    rc, out = _run(mrg_binary, fixture_env, tmp_path, work)
    assert rc == 0, out
    assert "workdir-usable: ok" in out, out


def test_a_directory_of_another_user_is_refused(mrg_binary, fixture_env, tmp_path):
    """The case of the attack: somebody else made the directory first."""
    sudo = ["sudo", "-n"]
    if subprocess.run([*sudo, "true"], capture_output=True, check=False).returncode:
        pytest.skip("passwordless sudo unavailable")
    work = tmp_path / "work"
    work.mkdir(mode=0o755)
    link = tmp_path / "link"
    link.symlink_to("/usr")
    for path in (work, link):
        subprocess.run([*sudo, "chown", "-h", "nobody", str(path)], check=True)
    try:
        for i, path in enumerate((work, link)):
            base = tmp_path / str(i)
            base.mkdir()
            root = base / "client"
            (root / "var/db/pkg").mkdir(parents=True)
            run = subprocess.run(
                [
                    *sudo, "env", f"TMPDIR={base}", "PMTEST_REPOS_FILTER=off",
                    str(mrg_binary),
                    "--remote-hostname", "localtest", "--remote-transport", "local",
                    "--remote-root", str(root), "--remote-workdir", str(path),
                ],
                capture_output=True, text=True, check=False,
                stdin=subprocess.DEVNULL, timeout=120,
            )
            out = run.stdout + run.stderr
            assert run.returncode != 0, out
            assert "client workdir is open to other users" in out, out
    finally:
        subprocess.run([*sudo, "rm", "-rf", str(work), str(link)], check=True)
        subprocess.run(
            [*sudo, "chown", "-R", f"{tmp_path.stat().st_uid}", str(tmp_path)],
            check=True,
        )
