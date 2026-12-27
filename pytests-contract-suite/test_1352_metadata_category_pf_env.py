"""Backlog #1352: `portageq metadata` returns CATEGORY, PF and env variables.

Portage reads a VDB metadata key that is not one of the 23 snapshot fields
from its own file (``CATEGORY``, ``PF``), whitespace-collapsed, and falls
back to a lookup in ``environment.bz2`` (``MYVAR``). Expected values are
the real merge's VDB contents from the atlas g20_auxget fixture, Portage
3.0.83 `lib/portage/dbapi/vartree.py` (`_aux_get`, `_aux_env_search`).
"""

import bz2
import os
import subprocess


def _make_tree(tmp_path):
    tree = tmp_path / "tree"
    repo = tree / "repo"
    for d in (
        tree / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        tree / "var/db/pkg/dev-libs/g20aux-1",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("test\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (tree / "etc/portage/make.conf").write_text('ACCEPT_KEYWORDS="amd64"\n')
    (tree / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = test\n\n[test]\nlocation = {repo}\n"
    )
    (tree / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    vdb = tree / "var/db/pkg/dev-libs/g20aux-1"
    for key, value in (
        ("SLOT", "2/3"),
        ("EAPI", "8"),
        ("HOMEPAGE", "http://a  http://b"),
        ("DESCRIPTION", "a b"),
        ("CATEGORY", "dev-libs"),
        ("PF", "g20aux-1"),
        ("repository", "test"),
        ("COUNTER", "0"),
    ):
        (vdb / key).write_text(value + "\n")
    (vdb / "environment.bz2").write_bytes(
        bz2.compress(b"declare -x MYVAR=$'line one\\nline two'\n")
    )
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "PORTAGE_CONFIGROOT": str(tree),
        "ROOT": str(tree),
        "PORTAGE_REPOSITORIES": (
            f"[DEFAULT]\nmain-repo = test\n\n[test]\nlocation = {repo}\n"
        ),
    }
    return tree, env


def _portageq(portuale_binary, env, *args):
    return subprocess.run(
        [str(portuale_binary), "portageq", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_metadata_reads_category_pf_and_environment(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    r = _portageq(
        portuale_binary,
        env,
        "metadata",
        str(tree),
        "installed",
        "dev-libs/g20aux-1",
        "SLOT",
        "EAPI",
        "HOMEPAGE",
        "DESCRIPTION",
        "MYVAR",
        "CATEGORY",
        "PF",
        "repository",
        "NOPE",
        "COUNTER",
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout == (
        "2/3\n8\nhttp://a http://b\na b\n$'line one\\nline two'\n"
        "dev-libs\ng20aux-1\ntest\n\n0\n"
    )


def test_metadata_unknown_key_and_missing_package(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    r = _portageq(
        portuale_binary,
        env,
        "metadata",
        str(tree),
        "installed",
        "dev-libs/g20aux-1",
        "EAPI",
        "SLOT",
        "NOPE",
    )
    assert (r.returncode, r.stdout, r.stderr) == (0, "8\n2/3\n\n", "")
    r = _portageq(
        portuale_binary,
        env,
        "metadata",
        str(tree),
        "installed",
        "dev-libs/nope-1.0",
        "SLOT",
    )
    assert r.returncode == 1
    assert r.stderr == "Package not found: 'dev-libs/nope-1.0'\n"
