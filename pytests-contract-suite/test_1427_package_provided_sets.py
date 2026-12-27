"""Backlog #1427: package-provided set files under usr/share/portage/config/sets.

Expected from Portage 3.0.84 / atlas fixture `g25_pretendact` with Portage
327efffc9 (2026-12-25): `--list-sets` includes sets installed there such as
`nginx-modules-rebuild` and `ocaml-rebuild`, and those names expand as
arguments. The multiset section `usersets` is not itself a set name, and an
undefined name is still an error.

Temporary roots, a generated repository and a temporary EPREFIX holding the
package-provided set files.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, cp, bdepend=""):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{package}-{version}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\nBDEPEND="{bdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{package}-{version}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{package}-{version}").write_text(
        f"BDEPEND={bdepend}\nDEFINED_PHASES=-\n"
        f"DESCRIPTION={package}-{version}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, cp, bdepend=""):
    category, package_version = cp.split("/")
    package, version = package_version.rsplit("-", 1)
    vdb = root / "var/db/pkg" / category / f"{package}-{version}"
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", category),
        ("PF", f"{package}-{version}"),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("BDEPEND", bdepend),
        ("repository", "t1427"),
    ):
        (vdb / key).write_text(value + "\n")


@pytest.fixture
def env(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    prefix = tmp_path / "prefix"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1427\n")
    (repo / "profiles/categories").write_text("app-misc\nwww-servers\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1427\n\n[t1427]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "app-misc/a-1", bdepend="www-servers/nginx")
    _ebuild(repo, "www-servers/nginx-1")
    _installed(root, "app-misc/a-1", bdepend="www-servers/nginx")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    sets_dir = prefix / "usr/share/portage/config/sets"
    sets_dir.mkdir(parents=True)
    (sets_dir / "nginx-modules.conf").write_text(
        "[nginx-modules-rebuild]\n"
        "class = portage.sets.dbapi.VariableSet\n"
        "variable = BDEPEND\n"
        "includes = www-servers/nginx\n"
    )
    (sets_dir / "ocaml.conf").write_text(
        "[ocaml-rebuild]\n"
        "class = portage.sets.dbapi.OwnerSet\n"
        "files = /usr/lib64/ocaml\n"
        "exclude-files = /usr/bin/ocaml\n"
    )
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["EPREFIX"] = str(prefix)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _run(emerge_binary, env, args):
    return subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=120,
    )


def test_list_sets_includes_package_provided_sets(emerge_binary, env):
    run = _run(emerge_binary, env, ["--list-sets"])
    assert run.returncode == 0, run.stderr
    lines = run.stdout.splitlines()
    assert lines == sorted(lines)
    assert "nginx-modules-rebuild" in lines
    assert "ocaml-rebuild" in lines
    assert "world" in lines
    assert "usersets" not in lines


@pytest.mark.parametrize("set_name", ["@nginx-modules-rebuild", "@ocaml-rebuild"])
def test_package_provided_set_expands_as_an_argument(emerge_binary, env, set_name):
    run = _run(emerge_binary, env, ["--pretend", set_name])
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "not found" not in out, out


def test_undefined_set_name_stays_an_error(emerge_binary, env):
    run = _run(emerge_binary, env, ["--pretend", "@not-a-set"])
    assert run.returncode == 1
    assert run.stderr.strip() == "emerge: set 'not-a-set' not found"
