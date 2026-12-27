"""Backlog #1436: `portageq pquery` honours a USE dependency in the atom.

Portage 3.0.83 `bin/portageq` `pquery` evaluates an atom against the
candidate's resolved USE through `match_from_list(pkg)` (the package
object), so `dev-libs/a[foo]` matches only when `foo` is enabled.
"""

import hashlib
import os
import subprocess


def _make_tree(tmp_path):
    tree = tmp_path / "tree"
    repo = tree / "repo"
    for d in (
        tree / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        repo / "dev-libs/a",
        repo / "metadata/md5-cache/dev-libs",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1436\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    ebuild = (
        'EAPI=8\nDESCRIPTION="a"\nSLOT="0"\nKEYWORDS="amd64"\nIUSE="foo"\n'
    )
    (repo / "dev-libs/a/a-1.ebuild").write_text(ebuild)
    (repo / "metadata/md5-cache/dev-libs/a-1").write_text(
        "DEFINED_PHASES=-\nDESCRIPTION=a\nEAPI=8\nIUSE=foo\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(ebuild.encode()).hexdigest()}\n"
    )
    (tree / "etc/portage/make.conf").write_text('ACCEPT_KEYWORDS="amd64"\n')
    (tree / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1436\n\n[t1436]\nlocation = {repo}\n"
    )
    (tree / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "PORTAGE_CONFIGROOT": str(tree),
        "ROOT": str(tree),
        "PORTAGE_REPOSITORIES": (
            f"[DEFAULT]\nmain-repo = t1436\n\n[t1436]\nlocation = {repo}\n"
        ),
    }
    return tree, env


def _pquery(portuale_binary, env, *args):
    return subprocess.run(
        [str(portuale_binary), "portageq", "pquery", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_pquery_applies_the_use_dependency(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    r = _pquery(portuale_binary, env, "dev-libs/a[foo]")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    r = _pquery(portuale_binary, env, "dev-libs/a[-foo]")
    assert (r.returncode, r.stdout, r.stderr) == (0, "dev-libs/a-1\n", "")
    env_on = dict(env, USE="foo")
    r = _pquery(portuale_binary, env_on, "dev-libs/a[foo]")
    assert (r.returncode, r.stdout, r.stderr) == (0, "dev-libs/a-1\n", "")
    r = _pquery(portuale_binary, env_on, "dev-libs/a[-foo]")
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_pquery_without_use_dependency_is_unchanged(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    r = _pquery(portuale_binary, env, "dev-libs/a")
    assert (r.returncode, r.stdout, r.stderr) == (0, "dev-libs/a-1\n", "")
    r = _pquery(portuale_binary, env, "-n", "dev-libs/a")
    assert (r.returncode, r.stdout, r.stderr) == (0, "dev-libs/a\n", "")
    r = _pquery(portuale_binary, env, "dev-libs/a:0")
    assert (r.returncode, r.stdout, r.stderr) == (0, "dev-libs/a-1\n", "")
