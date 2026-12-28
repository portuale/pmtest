"""Backlog #1453: client phases source the placed config hooks.

A hook in `/etc/portage/bashrc` and one in `profile.bashrc` leave a mark
for the preinst/postinst of a new merge and the prerm/postrm of the
replaced or removed old version. Without hook files nothing is marked.
"""

import hashlib
import subprocess

import pytest

from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario
from test_1167_remote_unmerge import _mrg

MARK = "var/lib/p1453-marks.log"
PHASES = ("preinst", "postinst", "prerm", "postrm")


def _hook_ebuild(repo, version):
    pf = f"p1453hook-{version}"
    phases = " ".join(("install", *PHASES))
    text = (
        'EAPI=8\nDESCRIPTION="p1453 hooks"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/p1453hook\n"
        "\techo ${PV} > \"${ED}/usr/share/p1453hook/v\" || die\n"
        "}\n"
        "pkg_preinst() { :; }\n"
        "pkg_postinst() { :; }\n"
        "pkg_prerm() { :; }\n"
        "pkg_postrm() { :; }\n"
    )
    pkg_dir = repo / CATEGORY / "p1453hook"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES={phases}\nDESCRIPTION=p1453 hooks\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _add_hooks(tmp_path, source):
    body = "\n".join(
        f"pre_pkg_{phase}() {{ echo '{source}:{phase}' >> \"${{EROOT}}/{MARK}\"; }}"
        for phase in PHASES
    )
    body += "\n"
    if source == "bashrc":
        (tmp_path / "cfg/etc/portage/bashrc").write_text(body)
    else:
        (tmp_path / "repo/profiles/default/profile.bashrc").write_text(body)


def _run_action(tmp_path, emerge_binary, mrg_binary, action, hook_source=None):
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _hook_ebuild(repo, "1")
    _hook_ebuild(repo, "2")
    if action in ("replacement", "removal"):
        rc, out = _emerge(
            emerge_binary, env, "--oneshot", f"={CATEGORY}/p1453hook-1"
        )
        assert rc == 0, out
    if action in ("merge", "replacement"):
        version = "1" if action == "merge" else "2"
        rc, out = _emerge(
            emerge_binary,
            env,
            "--buildpkgonly",
            "--oneshot",
            "--nodeps",
            f"={CATEGORY}/p1453hook-{version}",
        )
        assert rc == 0, out
    if hook_source is not None:
        _add_hooks(tmp_path, hook_source)
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    remote_env = dict(env, ROOT=str(server))
    if action in ("merge", "replacement"):
        version = "1" if action == "merge" else "2"
        args = ("--getbinpkgonly", f"={CATEGORY}/p1453hook-{version}")
    else:
        args = ("--unmerge", f"{CATEGORY}/p1453hook")
    rc, _, out = _mrg(mrg_binary, remote_env, tmp_path, client, *args)
    assert rc == 0, out
    mark_file = client / MARK
    if not mark_file.exists():
        return []
    return mark_file.read_text().splitlines()


@pytest.mark.parametrize("source", ["bashrc", "profile"])
@pytest.mark.parametrize(
    ("action", "expected"),
    [
        ("merge", {"preinst", "postinst"}),
        ("replacement", {"preinst", "postinst", "prerm", "postrm"}),
        ("removal", {"prerm", "postrm"}),
    ],
)
def test_hook_marks_the_client_phases(
    tmp_path, emerge_binary, mrg_binary, source, action, expected
):
    marks = _run_action(tmp_path, emerge_binary, mrg_binary, action, source)
    assert marks, f"{source}/{action}: no hook mark"
    seen = {line.split(":", 1)[1] for line in marks}
    assert seen == expected, marks
    assert all(line.startswith(f"{source}:") for line in marks), marks


@pytest.mark.parametrize("action", ["merge", "replacement", "removal"])
def test_without_hook_files_no_mark_is_written(
    tmp_path, emerge_binary, mrg_binary, action
):
    assert _run_action(tmp_path, emerge_binary, mrg_binary, action) == []


def _add_env_hook(tmp_path, version, label):
    path = tmp_path / "cfg/etc/portage/env/dev-libs" / f"p1453hook-{version}"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(
            f"pre_pkg_{phase}() {{ echo '{label}:{phase}' >> \"${{EROOT}}/{MARK}\"; }}"
            for phase in PHASES
        )
        + "\n"
    )


def test_replacement_uses_the_old_version_env_hook(
    tmp_path, emerge_binary, mrg_binary
):
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _hook_ebuild(repo, "1")
    _hook_ebuild(repo, "2")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1453hook-1")
    assert rc == 0, out
    rc, out = _emerge(
        emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
        f"={CATEGORY}/p1453hook-2",
    )
    assert rc == 0, out
    _add_env_hook(tmp_path, "1", "old")
    _add_env_hook(tmp_path, "2", "new")
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    rc, _, out = _mrg(
        mrg_binary, dict(env, ROOT=str(server)), tmp_path, client,
        "--getbinpkgonly", f"={CATEGORY}/p1453hook-2",
    )
    assert rc == 0, out
    marks = (client / MARK).read_text().splitlines()
    assert marks == [
        "new:preinst",
        "old:prerm",
        "old:postrm",
        "new:postinst",
    ], marks


@pytest.mark.parametrize("source", ["bashrc", "profile"])
def test_client_placed_config_provides_the_hooks(
    tmp_path, emerge_binary, mrg_binary, source
):
    client, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _hook_ebuild(repo, "1")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1453hook-1")
    assert rc == 0, out
    _add_hooks(tmp_path, source)
    server = tmp_path / "server"
    (server / "var/db/pkg").mkdir(parents=True)
    argument = f"client:{tmp_path / 'cfg'}/etc/portage"
    run = subprocess.run(
        [
            str(mrg_binary),
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(client),
            "--remote-workdir", str(tmp_path / "work"),
            "--remote-etc-portage", argument,
            "--unmerge", f"{CATEGORY}/p1453hook",
        ],
        capture_output=True, text=True, check=False, env=dict(env, ROOT=str(server)),
        stdin=subprocess.DEVNULL,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    marks = (client / MARK).read_text().splitlines() if (client / MARK).exists() else []
    assert {line.split(":", 1)[1] for line in marks} == {"prerm", "postrm"}, marks
    assert all(line.startswith(f"{source}:") for line in marks), marks
