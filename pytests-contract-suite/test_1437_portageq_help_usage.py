"""Backlog #1437: `portageq pquery --help` prints usage, and `--help` lists arguments.

Portage 3.0.83 `bin/portageq` `main` parses `-h`/`--help` before command
dispatch (including `pquery --help`) and `usage()` prints each command's
argument line. Portuale must do the same instead of treating `--help` as an
atom; the text itself is portuale's own.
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
    (repo / "profiles/repo_name").write_text("t1437\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    ebuild = 'EAPI=8\nDESCRIPTION="a"\nSLOT="0"\nKEYWORDS="amd64"\n'
    (repo / "dev-libs/a/a-1.ebuild").write_text(ebuild)
    (repo / "metadata/md5-cache/dev-libs/a-1").write_text(
        "DEFINED_PHASES=-\nDESCRIPTION=a\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(ebuild.encode()).hexdigest()}\n"
    )
    (tree / "etc/portage/make.conf").write_text('ACCEPT_KEYWORDS="amd64"\n')
    (tree / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1437\n\n[t1437]\nlocation = {repo}\n"
    )
    (tree / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "PORTAGE_CONFIGROOT": str(tree),
        "ROOT": str(tree),
        "PORTAGE_REPOSITORIES": (
            f"[DEFAULT]\nmain-repo = t1437\n\n[t1437]\nlocation = {repo}\n"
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


def test_pquery_help_is_usage_not_an_atom(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    r = _q(portuale_binary, env, "pquery", "--help")
    assert r.returncode == 0, r.stderr
    assert "Invalid atom" not in r.stdout + r.stderr
    assert "<eroot>" in r.stdout and "pquery" in r.stdout
    assert "--no-filters" in r.stdout
    r = _q(portuale_binary, env, "--help")
    assert r.returncode == 0, r.stderr
    assert "has_version <eroot> <atom>" in r.stdout, r.stdout
    assert "pquery" in r.stdout and "--maintainer-email" in r.stdout


def test_pquery_and_version_are_unchanged(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    r = _q(portuale_binary, env, "pquery", "--no-filters", "dev-libs/a")
    assert (r.returncode, r.stdout, r.stderr) == (0, "dev-libs/a-1\n", "")
    r = _q(portuale_binary, env, "pquery", "--help", "dev-libs/a")
    assert r.returncode == 0
    assert "dev-libs/a-1" not in r.stdout
    r = _q(portuale_binary, env, "--version")
    assert r.returncode == 0 and r.stdout.startswith("portuale "), r.stdout
