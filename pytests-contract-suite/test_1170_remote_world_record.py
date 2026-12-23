"""Backlog #1170: a remote `mrg` install records the requested atoms and sets
in the client's world files, as a local `emerge` does, so a later remote
`--depclean` keeps what was asked for.

Local transport and temporary roots. The oracle is the client's `world` and
`world_sets` files and its installed database.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _scenario,
)
from test_1167_remote_unmerge import _mrg, _snapshot, _would


def _dying_ebuild(repo, name, phase):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        f"pkg_{phase}() {{ die refused; }}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    (repo / "metadata/md5-cache" / CATEGORY / pf).write_text(
        f"DEFINED_PHASES={phase}\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(emerge_binary, tmp_path):
    """A client with only the system package, and binary packages of an
    application with a runtime dependency, a lone tool and two packages that
    die on the way in."""
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1170app", "1", f"{CATEGORY}/p1170lib")
    for name in ("p1170lib", "p1170tool", "p1170sys"):
        _ebuild(repo, name, "1")
    _dying_ebuild(repo, "p1170pre", "preinst")
    _dying_ebuild(repo, "p1170post", "postinst")
    write_repo_categories(repo)
    (repo / "profiles/default/packages").write_text(f"*{CATEGORY}/p1170sys\n")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1170sys-1")
    assert rc == 0, out
    for name in ("app", "lib", "tool", "pre", "post"):
        rc, out = _emerge(
            emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
            f"={CATEGORY}/p1170{name}-1",
        )
        assert rc == 0, out
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    return client, server, dict(env, ROOT=str(server))


def _install(mrg_binary, env, tmp_path, client, *args):
    rc, _, out = _mrg(
        mrg_binary, env, tmp_path, client, "--getbinpkgonly", *args
    )
    return rc, out


def _depclean(mrg_binary, env, tmp_path, client):
    rc, stdout, out = _mrg(
        mrg_binary, env, tmp_path, client, "--depclean", "--pretend"
    )
    assert rc == 0, out
    return _would(stdout)[:-1]


def _world(client, name="world"):
    path = client / "var/lib/portage" / name
    return path.read_text().split() if path.exists() else []


def test_an_installed_package_is_recorded_and_depclean_keeps_it(
    emerge_binary, mrg_binary, tmp_path
):
    client, server, env = _setup(emerge_binary, tmp_path)
    before_server = _snapshot(server)
    rc, out = _install(
        mrg_binary, env, tmp_path, client, f"{CATEGORY}/p1170app"
    )
    assert rc == 0, out
    assert _installed(client, "p1170app-1"), out
    assert _installed(client, "p1170lib-1"), out
    assert _world(client) == [f"{CATEGORY}/p1170app"], out
    assert f'>>> Recording {CATEGORY}/p1170app in "world"' in out, out
    assert _snapshot(server) == before_server, out
    assert _depclean(mrg_binary, env, tmp_path, client) == []


@pytest.mark.parametrize("flag", ["--oneshot", "-1"])
def test_a_oneshot_install_is_left_to_depclean(
    emerge_binary, mrg_binary, tmp_path, flag
):
    client, _, env = _setup(emerge_binary, tmp_path)
    rc, out = _install(
        mrg_binary, env, tmp_path, client, flag, f"{CATEGORY}/p1170app"
    )
    assert rc == 0, out
    assert _world(client) == [], out
    assert _depclean(mrg_binary, env, tmp_path, client) == [
        f"would unmerge {CATEGORY}/p1170app-1",
        f"would unmerge {CATEGORY}/p1170lib-1",
    ]


def test_onlydeps_and_pretend_record_nothing(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    for flag in ("--pretend", "--onlydeps"):
        rc, out = _install(
            mrg_binary, env, tmp_path, client, flag, f"{CATEGORY}/p1170app"
        )
        assert rc == 0, out
        assert _world(client) == [], out
    assert _installed(client, "p1170lib-1"), out


@pytest.mark.parametrize("shown", [[], ["--verbose"]])
def test_noreplace_records_a_package_that_is_already_installed(
    emerge_binary, mrg_binary, tmp_path, shown
):
    """With the list shown an empty plan takes its own path; both record."""
    client, _, env = _setup(emerge_binary, tmp_path)
    rc, out = _install(
        mrg_binary, env, tmp_path, client, "--oneshot", f"{CATEGORY}/p1170tool"
    )
    assert rc == 0, out
    rc, out = _install(
        mrg_binary, env, tmp_path, client, "--noreplace", *shown,
        f"{CATEGORY}/p1170tool",
    )
    assert rc == 0, out
    assert _world(client) == [f"{CATEGORY}/p1170tool"], out


def test_a_set_is_recorded_in_world_sets(emerge_binary, mrg_binary, tmp_path):
    client, _, env = _setup(emerge_binary, tmp_path)
    sets = tmp_path / "cfg/etc/portage/sets"
    sets.mkdir()
    (sets / "p1170set").write_text(f"{CATEGORY}/p1170tool\n")
    rc, out = _install(mrg_binary, env, tmp_path, client, "@p1170set")
    assert rc == 0, out
    assert _installed(client, "p1170tool-1"), out
    assert _world(client, "world_sets") == ["@p1170set"], out
    assert _world(client) == [], out


@pytest.mark.parametrize("name", ["p1170pre", "p1170post"])
def test_keep_going_records_only_what_merged(
    emerge_binary, mrg_binary, tmp_path, name
):
    client, _, env = _setup(emerge_binary, tmp_path)
    rc, out = _install(
        mrg_binary, env, tmp_path, client, "--keep-going",
        f"{CATEGORY}/{name}", f"{CATEGORY}/p1170tool",
    )
    assert _installed(client, "p1170tool-1"), out
    assert _world(client) == [f"{CATEGORY}/p1170tool"], (rc, out)


def test_a_server_side_database_still_records_on_the_client(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    vdb = tmp_path / "clientvdb"
    vdb.mkdir()
    rc, out = _install(
        mrg_binary, env, tmp_path, client, "--remote-vdb", f"server:{vdb}",
        f"{CATEGORY}/p1170tool",
    )
    assert rc == 0, out
    assert _world(client) == [f"{CATEGORY}/p1170tool"], out
