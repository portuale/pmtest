"""Backlog #1167: `mrg --remote-hostname <h> --depclean` removes from the
client what nothing there needs, computed from the client's installed state.

Local transport, temporary roots only: the server's `ROOT` is a separate
temporary directory whose installed packages and world differ from the
client's in both directions.
"""

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _scenario,
)
from test_1167_remote_unmerge import _mrg, _snapshot, _would


def _vdb_entry(root, pf, **files):
    entry = root / "var/db/pkg" / CATEGORY / pf
    entry.mkdir(parents=True)
    for name, text in {"SLOT": "0\n", "CONTENTS": "", **files}.items():
        (entry / name).write_text(text)


def _setup(emerge_binary, tmp_path, system=("p1167sys",)):
    """Client: a world package with a runtime dependency, an orphan and a
    system package. Server: none of them installed, but a world and packages
    of its own."""
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1167app", "1", f"{CATEGORY}/p1167lib")
    for name in ("p1167lib", "p1167orphan", "p1167sys"):
        _ebuild(repo, name, "1")
    (repo / "profiles/default/packages").write_text(
        "".join(f"*{CATEGORY}/{name}\n" for name in system)
    )
    rc, out = _emerge(
        emerge_binary, env, "--oneshot",
        *(f"={CATEGORY}/{n}-1" for n in
          ("p1167app", "p1167orphan", "p1167sys")),
    )
    assert rc == 0, out
    (client / "var/lib/portage/world").write_text(f"{CATEGORY}/p1167app\n")
    server = tmp_path / "server"
    # The server wants the client's orphan and keeps an orphan of its own.
    _vdb_entry(server, "p1167orphan-1")
    _vdb_entry(server, "p1167ghost-1")
    (server / "var/lib/portage").mkdir(parents=True)
    (server / "var/lib/portage/world").write_text(f"{CATEGORY}/p1167orphan\n")
    return client, server, dict(env, ROOT=str(server))


def test_the_preview_is_computed_from_the_client(
    emerge_binary, mrg_binary, tmp_path
):
    client, server, env = _setup(emerge_binary, tmp_path)
    before = _snapshot(client), _snapshot(server)
    rc, stdout, out = _mrg(
        mrg_binary, env, tmp_path, client, "--depclean", "--pretend"
    )
    assert rc == 0, out
    assert _would(stdout) == [
        f"would unmerge {CATEGORY}/p1167orphan-1",
        "would unmerge 1 package(s)",
    ], out
    assert (_snapshot(client), _snapshot(server)) == before, out


def test_the_orphan_leaves_and_the_dependency_stays(
    emerge_binary, mrg_binary, tmp_path
):
    client, server, env = _setup(emerge_binary, tmp_path)
    before_server = _snapshot(server)
    rc, _, out = _mrg(mrg_binary, env, tmp_path, client, "--depclean")
    assert rc == 0, out
    assert f">>> Remote unmerged {CATEGORY}/p1167orphan-1" in out, out
    assert not _installed(client, "p1167orphan-1"), out
    for pf in ("p1167app-1", "p1167lib-1", "p1167sys-1"):
        assert _installed(client, pf), out
    assert _snapshot(server) == before_server, out

    rc, stdout, out = _mrg(
        mrg_binary, env, tmp_path, client, "--depclean", "--pretend"
    )
    assert rc == 0, out
    assert _would(stdout) == ["would unmerge 0 package(s)"], out


def test_a_named_atom_that_is_still_needed_stays(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    before = _snapshot(client)
    rc, stdout, out = _mrg(
        mrg_binary, env, tmp_path, client, "--depclean", "--pretend",
        f"{CATEGORY}/p1167lib",
    )
    assert rc == 0, out
    assert _would(stdout) == ["would unmerge 0 package(s)"], out
    assert _snapshot(client) == before, out


def test_an_unsatisfied_dependency_on_the_client_refuses_the_run(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    _vdb_entry(
        client, "p1167broken-1", RDEPEND=f"{CATEGORY}/p1167missing\n",
        EAPI="8\n",
    )
    with (client / "var/lib/portage/world").open("a") as world:
        world.write(f"{CATEGORY}/p1167broken\n")
    before = _snapshot(client)
    rc, _, out = _mrg(mrg_binary, env, tmp_path, client, "--depclean")
    assert rc == 1, out
    assert "Dependencies could not be completely resolved" in out, out
    assert _snapshot(client) == before, out


def test_no_system_set_refuses_the_run(emerge_binary, mrg_binary, tmp_path):
    client, _, env = _setup(emerge_binary, tmp_path, system=())
    before = _snapshot(client)
    rc, _, out = _mrg(mrg_binary, env, tmp_path, client, "--depclean")
    assert rc == 1, out
    assert "gives no system packages" in out, out
    assert _snapshot(client) == before, out


def test_a_linked_library_that_would_not_be_preserved_refuses_the_run(
    emerge_binary, mrg_binary, tmp_path
):
    """The link-level check needs the client's files. The orphan restricts
    `preserve-libs` and a kept package needs its soname."""
    client, _, env = _setup(emerge_binary, tmp_path)
    orphan = client / "var/db/pkg" / CATEGORY / "p1167orphan-1"
    (orphan / "RESTRICT").write_text("preserve-libs\n")
    (orphan / "NEEDED.ELF.2").write_text(
        "X86_64;/usr/lib/libo.so.1;libo.so.1;;\n"
    )
    app = client / "var/db/pkg" / CATEGORY / "p1167app-1"
    (app / "NEEDED.ELF.2").write_text("X86_64;/usr/bin/app;;;libo.so.1\n")
    before = _snapshot(client)
    for pretend in ([], ["--pretend"]):
        rc, _, out = _mrg(
            mrg_binary, env, tmp_path, client, "--depclean", *pretend
        )
        assert rc == 1, out
        assert "p1167orphan-1 provides a library" in out, out
        assert _snapshot(client) == before, out


def test_the_refused_shapes_remove_nothing(emerge_binary, mrg_binary, tmp_path):
    client, _, env = _setup(emerge_binary, tmp_path)
    before = _snapshot(client)
    for args in (["@world"], ["--unmerge"], ["--deselect"],
                 ["--remote-vdb", f"server:{client}/var/db/pkg"]):
        rc, _, out = _mrg(
            mrg_binary, env, tmp_path, client, "--depclean", *args
        )
        assert rc == 2, (args, out)
        assert _snapshot(client) == before, (args, out)
