"""Backlog #1167: `mrg --remote-hostname <h> --unmerge` removes installed
packages from the client.

Every run uses the local transport with temporary roots: the client root holds
the packages, the server `ROOT` is a different temporary directory. The oracle
is the on-disk state of both.
"""

import hashlib
import subprocess

import pytest

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)


def _hooked_ebuild(tmp_path):
    """`p1167hooks-1`: a `/etc` file and both removal hooks."""
    repo = tmp_path / "repo"
    text = (
        'EAPI=8\nDESCRIPTION="hooks"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tinsinto /etc\n"
        '\techo shipped > "${T}"/p1167.conf || die\n'
        '\tdoins "${T}"/p1167.conf\n'
        "\tinsinto /usr/share/p1167hooks\n"
        '\tdoins "${T}"/p1167.conf\n'
        "}\n"
        'pkg_prerm() { echo prerm >> "${EROOT}/hooks.log"; }\n'
        'pkg_postrm() { echo postrm >> "${EROOT}/hooks.log"; }\n'
    )
    pkg_dir = repo / CATEGORY / "p1167hooks"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / "p1167hooks-1.ebuild").write_text(text)
    (repo / "metadata/md5-cache" / CATEGORY / "p1167hooks-1").write_text(
        "DEFINED_PHASES=install postrm prerm\nDESCRIPTION=hooks\nEAPI=8\n"
        "KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(emerge_binary, tmp_path):
    """A client root with three installed packages, and the environment of a
    server whose own `ROOT` is elsewhere and empty."""
    client, env = _scenario(tmp_path)
    _hooked_ebuild(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--oneshot",
        f"={CATEGORY}/p1073qt-1", f"={CATEGORY}/p1073sens-1",
        f"={CATEGORY}/p1167hooks-1",
    )
    assert rc == 0, out
    (client / "var/lib/portage/world").write_text(
        f"{CATEGORY}/p1073qt\n{CATEGORY}/p1167hooks\n"
    )
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    env = dict(env, ROOT=str(server))
    return client, server, env


def _mrg(mrg_binary, env, tmp_path, client, *args):
    run = subprocess.run(
        [
            str(mrg_binary),
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(client),
            "--remote-workdir", str(tmp_path / "work"),
            "--remote-etc-portage", f"server:{tmp_path / 'cfg'}",
            *args,
        ],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout, run.stdout + run.stderr


def _would(stdout):
    return [l for l in stdout.splitlines() if l.startswith("would unmerge ")]


def _snapshot(top):
    """Every path and file content under `top`, but for the server's binhost
    index cache."""
    return {
        str(p): p.read_bytes() if p.is_file() else None
        for p in top.rglob("*")
        if "var/cache" not in str(p)
    }


def test_the_preview_lists_the_packages_and_changes_nothing(
    emerge_binary, mrg_binary, tmp_path
):
    client, server, env = _setup(emerge_binary, tmp_path)
    before = _snapshot(client), _snapshot(server)
    rc, stdout, out = _mrg(
        mrg_binary, env, tmp_path, client, "--unmerge", "--pretend",
        f"{CATEGORY}/p1167hooks", f"={CATEGORY}/p1073sens-1",
    )
    assert rc == 0, out
    assert _would(stdout) == [
        f"would unmerge {CATEGORY}/p1073sens-1",
        f"would unmerge {CATEGORY}/p1167hooks-1",
        "would unmerge 2 package(s)",
    ], out
    assert (_snapshot(client), _snapshot(server)) == before, out


def test_the_packages_leave_the_client_like_a_local_unmerge(
    emerge_binary, mrg_binary, tmp_path
):
    client, server, env = _setup(emerge_binary, tmp_path)
    (client / "etc/p1167.conf").write_text("edited\n")
    before_server = _snapshot(server)
    rc, _, out = _mrg(
        mrg_binary, env, tmp_path, client, "--unmerge",
        f"{CATEGORY}/p1167hooks",
    )
    assert rc == 0, out
    assert f">>> Remote unmerged {CATEGORY}/p1167hooks-1" in out, out
    assert not _installed(client, "p1167hooks-1"), out
    assert _installed(client, "p1073qt-1") and _installed(client, "p1073sens-1"), out
    assert not (client / "usr/share/p1167hooks/p1167.conf").exists(), out
    assert (client / "etc/p1167.conf").read_text() == "edited\n", out
    assert (client / "hooks.log").read_text().split() == ["prerm", "postrm"], out
    world = (client / "var/lib/portage/world").read_text().split()
    assert world == [f"{CATEGORY}/p1073qt"], out
    assert _snapshot(server) == before_server, out


def test_an_atom_that_matches_nothing_removes_nothing(
    emerge_binary, mrg_binary, tmp_path
):
    """The second atom is installed on the server only: the client's database
    is the one that counts."""
    client, server, env = _setup(emerge_binary, tmp_path)
    ghost = server / "var/db/pkg" / CATEGORY / "p1167ghost-1"
    ghost.mkdir(parents=True)
    (ghost / "CONTENTS").write_text("")
    before = _snapshot(client)
    for pretend in ([], ["--pretend"]):
        rc, _, out = _mrg(
            mrg_binary, env, tmp_path, client, "--unmerge", *pretend,
            f"{CATEGORY}/p1167hooks", f"{CATEGORY}/p1167ghost",
        )
        assert rc == 1, out
        assert f"Couldn't find '{CATEGORY}/p1167ghost' to unmerge" in out, out
        assert _snapshot(client) == before, out


def test_a_system_package_is_warned_about_as_locally(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    (tmp_path / "repo/profiles/default/packages").write_text(
        f"*{CATEGORY}/p1073sens\n"
    )
    rc, _, out = _mrg(
        mrg_binary, env, tmp_path, client, "--unmerge", "--pretend",
        f"{CATEGORY}/p1073sens",
    )
    assert rc == 0, out
    assert f"'{CATEGORY}/p1073sens' is part of your system profile" in out, out


def test_the_refused_shapes_remove_nothing(emerge_binary, mrg_binary, tmp_path):
    client, server, env = _setup(emerge_binary, tmp_path)
    before = _snapshot(client)
    atom = f"{CATEGORY}/p1167hooks"
    for args, message in (
        (["--unmerge"], "needs package atoms"),
        (["--unmerge", "@world"], "takes package atoms only"),
        (["--unmerge", "p1167hooks"], "takes package atoms only"),
        (["--unmerge", "--depclean", atom], "cannot be combined"),
        (["--unmerge", "--deselect", atom], "--deselect"),
        (["--unmerge", "--remote-binpkg", "/x.gpkg.tar", atom], "--remote-binpkg"),
        (
            ["--unmerge", "--remote-vdb", f"server:{client}/var/db/pkg", atom],
            "--remote-vdb",
        ),
        (
            ["--unmerge", "--remote-vdb", f"client:{server}/var/db/pkg", atom],
            "--remote-vdb",
        ),
    ):
        rc, _, out = _mrg(mrg_binary, env, tmp_path, client, *args)
        assert rc == 2, (args, out)
        assert message in out, (args, out)
        assert _snapshot(client) == before, (args, out)


def _own_file(client, pf, path, needed):
    """Add `path` to the entry's CONTENTS and give it a `NEEDED.ELF.2` line."""
    file = client / path.lstrip("/")
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"elf\n")
    entry = client / "var/db/pkg" / CATEGORY / pf
    with (entry / "CONTENTS").open("a") as contents:
        contents.write(
            f"obj {path} {hashlib.md5(b'elf' + bytes([10])).hexdigest()} "
            f"{int(file.stat().st_mtime)}\n"
        )
    (entry / "NEEDED.ELF.2").write_text(needed)
    return file


def test_a_library_still_linked_is_preserved_on_the_client(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    library = _own_file(
        client, "p1073sens-1", "/usr/lib/libo.so.1",
        "X86_64;/usr/lib/libo.so.1;libo.so.1;;\n",
    )
    _own_file(
        client, "p1073qt-1", "/usr/bin/p1167user",
        "X86_64;/usr/bin/p1167user;;;libo.so.1\n",
    )
    rc, _, out = _mrg(
        mrg_binary, env, tmp_path, client, "--unmerge",
        f"{CATEGORY}/p1073sens",
    )
    assert rc == 0, out
    assert not _installed(client, "p1073sens-1"), out
    assert library.exists(), out


@pytest.mark.parametrize("backend", ["sqlite", "redb"])
def test_a_database_backend_on_the_server_does_not_change_the_client(
    emerge_binary, mrg_binary, tmp_path, backend
):
    client, _, env = _setup(emerge_binary, tmp_path)
    env = dict(env, PORTUALE_VDB_BACKEND=backend)
    atom = f"{CATEGORY}/p1167hooks"
    rc, _, out = _mrg(mrg_binary, env, tmp_path, client, "--unmerge", atom)
    assert rc == 0, out
    assert not _installed(client, "p1167hooks-1"), out
