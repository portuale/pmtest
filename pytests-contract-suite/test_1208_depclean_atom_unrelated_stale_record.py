"""Backlog #1208: `--depclean <atom>` is not stopped by an unmet dependency
that names another package.

Shape from `emerge -pc gnome-base/gnome-common` on the portuale container
(2026-12-24): packages a plain `--depclean` would remove record `openssl:0/3=`
while openssl is at `0/4`. With an argument they are all kept, their records
are checked and portuale removed nothing. Portage 3.0.84 does not stop when
arguments are given (`actions.py`, `allow_missing_deps = bool(args_set)`).

portuale still stops when the unmet atom names a package it is about to
remove: that package may be what the record means (charter property 1).
"""

import subprocess

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _ebuild, _installed, _scenario


def _root(tmp_path):
    """`p1208app` records `p1208lib:0/1=`; the installed library is at 0/2."""
    import shutil

    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    _ebuild(repo, "p1208lib", "2", "0/2")
    _ebuild(repo, "p1208leaf", "1", "0")
    write_repo_categories(repo)
    _installed(root, "p1208lib", "2", "0/2")
    _installed(root, "p1208leaf", "1", "0")
    # No ebuild: only the record speaks for the app.
    _installed(root, "p1208app", "1", "0", f"{CATEGORY}/p1208lib:0/1=")
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1208app\n")
    return env


def _depclean(emerge_binary, env, atom):
    return subprocess.run(
        [str(emerge_binary), "--pretend", "--depclean", atom],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


def test_an_unrelated_stale_record_does_not_stop_the_removal(emerge_binary, tmp_path):
    env = _root(tmp_path)
    run = _depclean(emerge_binary, env, f"{CATEGORY}/p1208leaf")
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert f"All selected packages: ={CATEGORY}/p1208leaf-1" in run.stdout, out


def test_a_stale_record_naming_the_removed_package_stops_it(emerge_binary, tmp_path):
    env = _root(tmp_path)
    run = _depclean(emerge_binary, env, f"{CATEGORY}/p1208lib")
    out = run.stdout + run.stderr
    assert run.returncode == 1, out
    assert f"{CATEGORY}/p1208lib:0/1= pulled in by:" in run.stderr, out
    assert "All selected packages" not in run.stdout, out
