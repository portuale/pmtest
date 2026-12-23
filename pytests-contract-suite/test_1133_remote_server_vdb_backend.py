"""`mrg --remote-vdb=server:` names a `files` tree. With a `redb` or `sqlite`
backend the run would read one database and write another, so it is refused
before anything runs. Charter property 3.
"""

import subprocess

import pytest


@pytest.mark.parametrize("backend", ["redb", "sqlite"])
@pytest.mark.parametrize("where", ["flag", "environment"])
@pytest.mark.parametrize("pretend", [["--pretend"], []])
def test_a_server_vdb_with_a_database_backend_is_refused(
    mrg_binary, fixture_env, tmp_path, backend, where, pretend
):
    env = dict(fixture_env, ROOT=str(tmp_path / "server"))
    words = [
        str(mrg_binary), "--getbinpkgonly",
        "--remote-hostname", "localtest",
        "--remote-transport", "local",
        "--remote-root", str(tmp_path / "client"),
        "--remote-workdir", str(tmp_path / "work"),
        "--remote-vdb", f"server:{tmp_path / 'stored'}",
        *pretend,
    ]
    if where == "flag":
        words += ["--vdb-backend", backend]
    else:
        env["PORTUALE_VDB_BACKEND"] = backend
    run = subprocess.run(
        [*words, "dev-libs/binpkgrmpkg"],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    assert run.returncode == 2, run.stdout + run.stderr
    assert "--remote-vdb=server:" in run.stderr, run.stderr
    assert backend in run.stderr, run.stderr
    assert not (tmp_path / "server").exists()
    assert not (tmp_path / "work").exists()
