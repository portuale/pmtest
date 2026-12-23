"""A remote `mrg` run resolves against the client's installed
packages, world file and preserved libraries, never the server's.

The other remote tests set the server `ROOT` to the client root, which hides
the difference. Here the two trees are separate; the oracle is the planned
row and the untouched server tree. Charter property 3.
"""

import shutil
import subprocess
from pathlib import Path

from test_portuale import FIXTURES_ROOT, _write_tmp_binhost, _write_tmp_clientetc

PKG = "dev-libs/binpkgrmpkg"


def _install(root, cpv="dev-libs/binpkgrmpkg-1.0", needed=None):
    category, pf = cpv.split("/")
    entry = root / "var/db/pkg" / category / pf
    entry.mkdir(parents=True)
    files = {
        "CATEGORY": category,
        "PF": pf,
        "SLOT": "0",
        "EAPI": "8",
        "KEYWORDS": "amd64",
        "repository": "testrepo",
        "USE": "",
        "IUSE": "",
        "CONTENTS": "",
    }
    if needed:
        files["NEEDED.ELF.2"] = needed
    for name, value in files.items():
        (entry / name).write_text(value + "\n" if value else "")


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _snapshot(top):
    """Every file under `top` bar the server's binhost caches: the index
    under `var/cache/edb` and the downloads under `EPREFIX`."""
    return {
        str(p.relative_to(top)): p.read_bytes()
        for p in top.rglob("*")
        if p.is_file() and "var/cache/edb/binhost" not in str(p)
        and "var/cache/binhost" not in str(p)
    }


def _trees(tmp_path):
    binhost = _write_tmp_binhost(tmp_path)
    cfg = _write_tmp_clientetc(tmp_path, binhost)
    server, client = tmp_path / "server", tmp_path / "client"
    for root in (server, client):
        (root / "var/db/pkg").mkdir(parents=True)
    return cfg, server, client


def _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client, *args):
    env = dict(fixture_env)
    env.update(
        ROOT=str(server),
        PORTAGE_RUNNING_ROOT=str(server),
        PORTAGE_OVERRIDE_EPREFIX=str(server),
        PORTAGE_CONFIGROOT=str(cfg),
    )
    run = subprocess.run(
        [
            str(mrg_binary), "--getbinpkgonly",
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(client),
            "--remote-workdir", str(tmp_path / "work"),
            "--remote-etc-portage", f"server:{cfg}",
            *args,
        ],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    return run.stdout


def _row(out):
    rows = [ln for ln in out.splitlines() if ln.startswith("[binary") and PKG in ln]
    assert len(rows) == 1, out
    return rows[0].split("]")[0].removeprefix("[binary").replace("g", "").strip()


def test_a_package_only_the_client_has_is_a_reinstall(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _trees(tmp_path)
    _install(client)
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--pretend", PKG)
    assert _row(out) == "R", out
    assert str(tmp_path / "server") not in out, out


def test_a_package_only_the_server_has_is_new(mrg_binary, fixture_env, tmp_path):
    cfg, server, client = _trees(tmp_path)
    _install(server)
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--pretend", PKG)
    assert _row(out) == "N", out


def test_the_world_file_is_the_clients(mrg_binary, fixture_env, tmp_path):
    cfg, server, client = _trees(tmp_path)
    _write(server / "var/lib/portage/world", "dev-libs/no-such-server-pkg\n")
    _write(client / "var/lib/portage/world", f"{PKG}\n")
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--pretend", "@selected")
    assert _row(out) == "N", out
    assert "no-such-server-pkg" not in out, out


def test_the_server_side_vdb_placement_is_read(mrg_binary, fixture_env, tmp_path):
    cfg, server, client = _trees(tmp_path)
    stored = tmp_path / "stored"
    _install(stored)
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--remote-vdb", f"server:{stored / 'var/db/pkg'}",
               "--pretend", PKG)
    assert _row(out) == "R", out


def test_preserved_rebuild_follows_the_clients_registry(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _trees(tmp_path)
    _install(client, needed="EM_X86_64;/usr/bin/user;;;libkept.so.1")
    _write(client / "usr/lib/libkept.so.1", "")
    _write(
        client / "var/lib/portage/preserved_libs_registry",
        '{"dev-libs/gone:0": ["dev-libs/gone-1", "1", ["/usr/lib/libkept.so.1"]]}',
    )
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--pretend", "@preserved-rebuild")
    assert _row(out) == "R", out


def test_a_real_remote_run_leaves_the_server_root_alone(
    mrg_binary, fixture_env, tmp_path
):
    cfg, server, client = _trees(tmp_path)
    _install(server)
    # No updates record is seeded, so the fixture `profiles/updates` are due.
    before = _snapshot(server)
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client, PKG)
    assert f">>> Remote merged {PKG}-1.0" in out, out
    assert (client / "var/db/pkg/dev-libs/binpkgrmpkg-1.0/CONTENTS").is_file()
    assert _snapshot(server) == before, out


def test_the_news_read_state_is_the_clients(mrg_binary, fixture_env, tmp_path):
    cfg, server, client = _trees(tmp_path)
    with (cfg / "etc/portage/make.conf").open("a") as conf:
        conf.write('FEATURES="${FEATURES} news"\n')
    before = _snapshot(server)
    first = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client, PKG)
    assert "news items need reading" in first, first
    # The client has seen every item: none is new and none is unread.
    seen = tmp_path / "seen"
    seen.mkdir()
    items = sorted(
        p.name
        for p in (Path(FIXTURES_ROOT) / "repo/metadata/news").iterdir()
        if p.is_dir()
    )
    _write(client / "var/lib/gentoo/news/news-testrepo.skip",
           "".join(f"{i}\n" for i in items))
    _write(client / "var/lib/gentoo/news/news-testrepo.unread", "")
    second = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client, PKG)
    assert "news items need reading" not in second, second
    assert _snapshot(server) == before


def test_rows_name_the_clients_root(mrg_binary, fixture_env, tmp_path):
    """A client root other than `/` is named on the merge row, never the
    server's temporary copy of it (charter property 3: the plan says where
    it installs)."""
    cfg, server, client = _trees(tmp_path)
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--pretend", PKG)
    rows = [ln for ln in out.splitlines() if ln.startswith("[binary") and PKG in ln]
    assert len(rows) == 1, out
    assert f" to {client}/" in rows[0], out
    assert "portuale-remote-root" not in out, out


def test_remote_binpkg_reads_the_clients_profile_env(
    mrg_binary, fixture_env, tmp_path
):
    """`--remote-binpkg` takes `INSTALL_MASK` from the client's
    `profile.env`, not the server's (charter property 3)."""
    cfg, server, client = _trees(tmp_path)
    binpkg = str(Path(FIXTURES_ROOT) / "pkgdir/dev-libs/binpkgrmpkg-1.0.tbz2")

    def payload(root):
        # The fixture's hooks log there.
        (root / "var/lib").mkdir(parents=True, exist_ok=True)
        shutil.rmtree(tmp_path / "work", ignore_errors=True)
        _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, root,
             "--remote-binpkg", binpkg)
        return sorted(p.name for p in (root / "usr").rglob("*") if p.is_file())

    _write(server / "etc/profile.env", "export INSTALL_MASK='/usr'\n")
    plain = tmp_path / "plain"
    (plain / "var/db/pkg").mkdir(parents=True)
    assert payload(plain), "the server's mask reached the client"
    _write(client / "etc/profile.env", "export INSTALL_MASK='/usr'\n")
    assert payload(client) == []


def test_a_preserved_library_gone_from_the_client_rebuilds_nothing(
    mrg_binary, fixture_env, tmp_path
):
    """A registry entry whose library the client no longer has is pruned
    before `@preserved-rebuild`, as on a local run."""
    cfg, server, client = _trees(tmp_path)
    _install(client, needed="EM_X86_64;/usr/bin/user;;;libkept.so.1")
    _write(
        client / "var/lib/portage/preserved_libs_registry",
        '{"dev-libs/gone:0": ["dev-libs/gone-1", "1", ["/usr/lib/libkept.so.1"]]}',
    )
    out = _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
               "--pretend", "@preserved-rebuild")
    assert not any(ln.startswith("[binary") for ln in out.splitlines()), out


def test_remote_edb_holds_the_binhost_index_cache(
    mrg_binary, fixture_env, tmp_path
):
    """`--remote-edb=server:<dir>` is where the server keeps the binhost
    indexes of this run, not its own `ROOT`."""
    cfg, server, client = _trees(tmp_path)
    edb = tmp_path / "edb"
    _mrg(mrg_binary, fixture_env, tmp_path, cfg, server, client,
         "--remote-edb", f"server:{edb}", "--pretend", PKG)
    assert list(edb.rglob("Packages")), sorted(tmp_path.rglob("Packages"))
    assert not list((server / "var").rglob("Packages"))
