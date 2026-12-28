"""Backlog #1171: remote removal completes the local removal's steps."""

import hashlib
import os
import shlex
import shutil
import subprocess
import time

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _installed, _scenario
from test_1167_remote_unmerge import _mrg, _own_file, _setup


def _info_ebuild(repo, name, label):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tcat > \"${T}/${PN}.info\" <<-EOF || die\n"
        "\t\tThis is ${PN}.info, an Info document.\n"
        "\n"
        "\t\tINFO-DIR-SECTION Test\n"
        "\t\tSTART-INFO-DIR-ENTRY\n"
        f"\t\t* {label}: ({label}). Fixture.\n"
        "\t\tEND-INFO-DIR-ENTRY\n"
        "\tEOF\n"
        "\tprintf '\\037\\nFile: ${PN}.info,  Node: Top,  Up: (dir)\\n\\nTop\\n' >> \"${T}/${PN}.info\" || die\n"
        "\tinsinto /usr/share/info\n"
        "\tdoins \"${T}/${PN}.info\"\n"
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def test_unmerge_backup_packages_the_client_package_before_removal(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    cfg = tmp_path / "cfg"
    make_conf = cfg / "etc/portage/make.conf"
    make_conf.write_text(
        make_conf.read_text().replace(
            'FEATURES="', 'FEATURES="unmerge-backup ', 1
        )
    )
    rc, _, out = _mrg(mrg_binary, env, tmp_path, client, "--unmerge",
                      f"{CATEGORY}/p1073qt")
    assert rc == 0, out
    backups = list((tmp_path / "pkgdir").rglob("p1073qt-1*"))
    assert backups, out
    assert not _installed(client, "p1073qt-1"), out


def test_info_directory_is_regenerated_after_remote_unmerge(
    emerge_binary, mrg_binary, tmp_path
):
    if not os.path.exists("/usr/bin/install-info"):
        pytest.skip("no /usr/bin/install-info on this host")
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _info_ebuild(repo, "p1171infoa", "p1171infoa")
    _info_ebuild(repo, "p1171infob", "p1171infob")
    (client / "etc/env.d").mkdir(parents=True, exist_ok=True)
    (client / "etc/env.d/50-info").write_text('INFOPATH="/usr/share/info"\n')
    rc, out = _emerge(
        emerge_binary, env, "--oneshot",
        f"={CATEGORY}/p1171infoa-1", f"={CATEGORY}/p1171infob-1",
    )
    assert rc == 0, out
    index = client / "usr/share/info/dir"
    assert "* p1171infoa:" in index.read_text()
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    time.sleep(1.1)
    rc, _, out = _mrg(
        mrg_binary, dict(env, ROOT=str(server)), tmp_path, client,
        "--unmerge", f"{CATEGORY}/p1171infoa",
    )
    assert rc == 0, out
    assert not _installed(client, "p1171infoa-1"), out
    text = index.read_text()
    assert "* p1171infoa:" not in text, out
    assert "* p1171infob:" in text, out


def test_preserved_library_notice_prints_after_remote_unmerge(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    _own_file(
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
    assert "existing preserved libs" in out, out
    assert "emerge @preserved-rebuild" in out, out


def test_prerm_elog_is_shown_after_remote_unmerge(
    emerge_binary, mrg_binary, tmp_path
):
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    pf = "p1171elog-1"
    text = (
        'EAPI=8\nDESCRIPTION="elog"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() { dodir /usr/share/p1171elog; insinto /lib/modules; "
        "echo x > p1171; doins p1171; }\n"
        'pkg_prerm() { ewarn "prerm elog line"; }\n'
    )
    pkg = repo / CATEGORY / "p1171elog"
    pkg.mkdir(parents=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=install prerm\nDESCRIPTION=elog\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1171elog-1")
    assert rc == 0, out
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    marker = tmp_path / "marker"
    with (tmp_path / "cfg/etc/portage/make.conf").open("a") as conf:
        conf.write(
            'PORTAGE_ELOG_SYSTEM="echo custom"\n'
            f'PORTAGE_ELOG_COMMAND="echo \\${{PACKAGE}} > {marker}"\n'
            'UNINSTALL_IGNORE=""\n'
        )
    rc, _, out = _mrg(
        mrg_binary, dict(env, ROOT=str(server)), tmp_path, client,
        "--unmerge", f"{CATEGORY}/p1171elog",
    )
    assert rc == 0, out
    assert marker.read_text() == f"{CATEGORY}/p1171elog-1\n", out
    # An empty UNINSTALL_IGNORE ignores nothing.
    assert not (client / "lib/modules/p1171").exists(), out
    assert f"Messages for package {CATEGORY}/p1171elog-1" in out, out
    assert "prerm elog line" in out, out


def test_ask_removes_when_answered_yes(emerge_binary, mrg_binary, tmp_path):
    client, _, env = _setup(emerge_binary, tmp_path)
    argv = shlex.join([
        str(mrg_binary),
        "--remote-hostname", "localtest",
        "--remote-transport", "local",
        "--remote-root", str(client),
        "--remote-workdir", str(tmp_path / "work"),
        "--remote-etc-portage", f"server:{tmp_path / 'cfg'}",
        "--unmerge", "--ask", f"{CATEGORY}/p1073qt",
    ])
    run = subprocess.run(
        [shutil.which("script") or "/usr/bin/script", "-qec", argv, "/dev/null"],
        capture_output=True, text=True, check=False, env=env, input="Yes\n",
        timeout=120,
    )
    out = (run.stdout + run.stderr).replace("\r", "")
    assert run.returncode == 0, out
    assert "Would you like to unmerge these packages?" in out, out
    assert not _installed(client, "p1073qt-1"), out
