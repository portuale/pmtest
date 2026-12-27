"""Backlog #1411: `portageq best_visible` and `match` accept bare names.

Portage 3.0.83 `bin/portageq` (`best_visible`, `match`) expands a name
without a category through `dep_expand` / `cpv_expand` against the
selected package database (installed categories, or the repository
categories for `ebuild`): `a` resolves to `dev-libs/a`.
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
        tree / "var/db/pkg/dev-libs/a-1",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1411\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    ebuild = (
        'EAPI=8\nDESCRIPTION="a"\nSLOT="0"\nKEYWORDS="amd64"\n'
    )
    (repo / "dev-libs/a/a-1.ebuild").write_text(ebuild)
    (repo / "metadata/md5-cache/dev-libs/a-1").write_text(
        "DEFINED_PHASES=-\nDESCRIPTION=a\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(ebuild.encode()).hexdigest()}\n"
    )
    (tree / "etc/portage/make.conf").write_text('ACCEPT_KEYWORDS="amd64"\n')
    (tree / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1411\n\n[t1411]\nlocation = {repo}\n"
    )
    (tree / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    vdb = tree / "var/db/pkg/dev-libs/a-1"
    for key, value in (
        ("CATEGORY", "dev-libs"),
        ("PF", "a-1"),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("repository", "t1411"),
    ):
        (vdb / key).write_text(value + "\n")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "PORTAGE_CONFIGROOT": str(tree),
        "ROOT": str(tree),
        "PORTAGE_REPOSITORIES": (
            f"[DEFAULT]\nmain-repo = t1411\n\n[t1411]\nlocation = {repo}\n"
        ),
    }
    return tree, env


def _q(portuale_binary, env, *args):
    return subprocess.run(
        [str(portuale_binary), "portageq", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_bare_name_is_expanded_for_installed_and_ebuild(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    root = str(tree)
    for args, want in (
        (("best_visible", root, "a"), "dev-libs/a-1\n"),
        (("best_visible", root, "ebuild", "a"), "dev-libs/a-1\n"),
        (("best_visible", root, "installed", "a"), "dev-libs/a-1\n"),
        (("match", root, "a"), "dev-libs/a-1\n"),
        (
            ("mass_best_visible", root, "a", "dev-libs/a"),
            "a:dev-libs/a-1\ndev-libs/a:dev-libs/a-1\n",
        ),
    ):
        r = _q(portuale_binary, env, *args)
        assert (r.returncode, r.stdout, r.stderr) == (0, want, ""), args
    r = _q(portuale_binary, env, "best_visible", root, "nosuch")
    assert (r.returncode, r.stdout) == (1, "\n")
    r = _q(portuale_binary, env, "match", root, "nosuch")
    assert (r.returncode, r.stdout) == (0, "")


def test_qualified_atoms_and_existing_queries_are_unchanged(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    root = str(tree)
    for args, want in (
        (("best_visible", root, "dev-libs/a"), (0, "dev-libs/a-1\n")),
        (("match", root, "dev-libs/a"), (0, "dev-libs/a-1\n")),
        (("match", root, "dev-libs/*"), (0, "dev-libs/a-1\n")),
        (("has_version", root, "a"), (0, "")),
        (("best_version", root, "a"), (0, "dev-libs/a-1\n")),
    ):
        r = _q(portuale_binary, env, *args)
        assert (r.returncode, r.stdout) == want, args
    r = _q(portuale_binary, env, "best_visible", root, "ebuild", "!!!")
    assert (r.returncode, r.stderr) == (2, "ERROR: Invalid atom: '!!!'\n")
