"""Backlog #1461: a hook in /etc/portage/bashrc runs for a phase the ebuild
does not define, whether the package is built or merged from its binary.
Oracle: portage(5), `bashrc`; the build from source."""

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario
from test_1167_remote_unmerge import _mrg
from test_1453_remote_client_hooks import MARK, _add_hooks, _hook_ebuild

ATOM = f"={CATEGORY}/p1453hook-1"


@pytest.fixture
def plain(tmp_path):
    """A repository whose only package defines no `pkg_*` phase."""
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _hook_ebuild(repo, "1", phases=())
    return client, env


def _marks(root):
    path = root / MARK
    return [line.split(":")[1] for line in path.read_text().splitlines()] if path.exists() else []


@pytest.mark.parametrize("binary", [False, True], ids=["source", "binary"])
def test_a_hook_runs_without_the_phase(tmp_path, emerge_binary, plain, binary):
    client, env = plain
    if binary:
        rc, out = _emerge(emerge_binary, env, "--buildpkgonly", "--oneshot", ATOM)
        assert rc == 0, out
    _add_hooks(tmp_path, "bashrc")
    options = ["--usepkgonly"] if binary else []
    rc, out = _emerge(emerge_binary, env, "--oneshot", *options, ATOM)
    assert rc == 0, out
    assert _marks(client) == ["preinst", "postinst"], out


def test_a_hook_runs_without_the_phase_on_a_client(tmp_path, emerge_binary, mrg_binary, plain):
    client, env = plain
    rc, out = _emerge(emerge_binary, env, "--buildpkgonly", "--oneshot", ATOM)
    assert rc == 0, out
    _add_hooks(tmp_path, "bashrc")
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    rc, _, out = _mrg(mrg_binary, dict(env, ROOT=str(server)), tmp_path, client,
                      "--getbinpkgonly", ATOM)
    assert rc == 0, out
    assert _marks(client) == ["preinst", "postinst"], out
