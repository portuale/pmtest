"""Backlog #1070 bug B: a stale binary gives way to its ebuild even when
the library's slot is already in conflict in the same pass.

Shape from the `@world` update behind libjxl 0.12 -> 0.13, where many
consumers have fresh binaries built against 0.13 and sdl2-image has only one
binary, built against 0.12:

- `p1070lib` has `1` (SLOT 0/1) installed and `2` (SLOT 0/2) in the tree.
- `p1070app-1` needs `p1070lib:=`. Installed, and as its only binary, it was
  built against `p1070lib:0/1=`.
- `p1070other-1` needs `p1070lib:=`. Installed against `0/1`; its binary in
  PKGDIR is a fresh build against `p1070lib:0/2=`.
- `p1070meta-1` (in world) needs `p1070app`, `p1070other` and `p1070lib`.

The fresh `p1070other` binary pulls `p1070lib-2` while the stale `p1070app`
binary pulls `p1070lib-1`: the slot is in conflict from the first pass. The
plan merges `p1070lib-2`, takes the `p1070other` binary and builds
`p1070app-1` from the ebuild. Charter: no slot holds two packages, packages
as new as possible. Portage 3.0.84 does the same.
"""

import os
import subprocess

import pytest
from conftest import write_repo_categories
from test_1070_stale_binary_binding_takes_the_ebuild import (
    CATEGORY,
    _ebuild,
    _installed,
    _packages_index,
)


def _scenario(tmp_path):
    """Config root, target root, PKGDIR and the child environment."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1070\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1070\n\n[t1070]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()

    lib = f"{CATEGORY}/p1070lib"
    meta_deps = f"{CATEGORY}/p1070app {CATEGORY}/p1070other {lib}"
    _ebuild(repo, "p1070lib", "1", "0/1")
    _ebuild(repo, "p1070lib", "2", "0/2")
    _ebuild(repo, "p1070app", "1", "0", f"{lib}:=")
    _ebuild(repo, "p1070other", "1", "0", f"{lib}:=")
    _ebuild(repo, "p1070meta", "1", "0", meta_deps)
    write_repo_categories(repo)

    _packages_index(
        pkgdir,
        [
            ("p1070lib", "1", "0/1", ""),
            ("p1070lib", "2", "0/2", ""),
            ("p1070app", "1", "0", f"{lib}:0/1="),
            ("p1070other", "1", "0", f"{lib}:0/2="),
        ],
    )

    _installed(root, "p1070lib", "1", "0/1")
    _installed(root, "p1070app", "1", "0", f"{lib}:0/1=")
    _installed(root, "p1070other", "1", "0", f"{lib}:0/1=")
    _installed(root, "p1070meta", "1", "0", meta_deps)
    world = root / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text(f"{CATEGORY}/p1070meta\n")

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(pkgdir)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _rows(out):
    return [line for line in out.splitlines() if line.startswith("[")]


@pytest.mark.parametrize("extra", [[], ["--getbinpkg=n"]])
def test_a_stale_binary_in_a_conflicted_slot_is_replaced_by_the_ebuild(
    emerge_binary, tmp_path, extra
):
    """`lib-2` is merged, `other-1` comes from its fresh binary and `app-1`
    is rebuilt from the ebuild. No `lib-1` row, no slot conflict."""
    env = _scenario(tmp_path)
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--newuse", "--usepkg", *extra, "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "slot conflict" not in out.lower(), out
    rows = _rows(run.stdout)
    assert [r for r in rows if "p1070lib-2" in r], out
    assert not [r for r in rows if "p1070lib-1" in r], out
    app = [r for r in rows if "p1070app-1" in r]
    other = [r for r in rows if "p1070other-1" in r]
    assert len(app) == 1 and app[0].startswith("[ebuild"), out
    assert len(other) == 1 and other[0].startswith("[binary"), out
