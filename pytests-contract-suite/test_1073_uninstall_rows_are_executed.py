"""Backlog #1073: the `[uninstall]` rows of a merge plan are executed.

A `@world` update printed three `[uninstall]` rows (two soft-blocked
packages and one removable orphan), merged everything else with rc 0 and
never unmerged the three. The blocked package stayed installed beside the
package that blocks it (charter property 1).

The scenarios run real merges into a temporary root:

- soft blocker: `p1073qt-2` blocks `<p1073sens-2`, and the tree has no newer
  `p1073sens`. The plan merges `p1073qt-2` and unmerges `p1073sens-1` after it.
- removable orphan (the #1069 shape): `p1073meta-2` drops `p1073old`, which
  alone needed `p1073sens`. The plan unmerges `p1073old-1` and `p1073sens-1`.

Each runs through the serial source loop, the `--jobs` scheduler and the
mixed binary+source loop (`--usepkg` with a binary package of `p1073qt-2`).
The oracle is the on-disk state: the blocked and orphaned packages' VDB
entries and files are gone, the blocker owner is installed.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name, version, rdepend=""):
    """One tree ebuild installing `/usr/share/<name>/v`, with its md5-cache entry."""
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path):
    """The tree, the config root, the target root and the child environment."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1073\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1073\n\n[t1073]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{tmp_path / "pkgdir"}"\n'
        'FEATURES="-news -binpkg-multi-instance -network-sandbox -ipc-sandbox '
        '-pid-sandbox -usersandbox -userpriv -sandbox"\n'
        'PORTAGE_COMPRESS=""\n'
    )
    for name in ("pt", "dist", "pkgdir"):
        (tmp_path / name).mkdir()

    _ebuild(repo, "p1073qt", "1")
    _ebuild(repo, "p1073qt", "2", f"!<{CATEGORY}/p1073sens-2")
    _ebuild(repo, "p1073sens", "1")
    _ebuild(repo, "p1073meta", "1", f"{CATEGORY}/p1073old {CATEGORY}/p1073qt")
    _ebuild(repo, "p1073meta", "2", f"{CATEGORY}/p1073qt")
    _ebuild(repo, "p1073old", "1", f"{CATEGORY}/p1073qt {CATEGORY}/p1073sens")
    write_repo_categories(repo)

    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    env.pop("PORTAGE_BINHOST", None)
    return root, env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout + run.stderr


def _installed(root, pf):
    return (root / "var/db/pkg" / CATEGORY / pf).is_dir()


def _rows(out):
    return [line for line in out.splitlines() if line.startswith("[")]


def _setup(emerge_binary, tmp_path, path, installed, world):
    """Install `installed` for real, write `world`, and for the mixed path
    build a binary package of `p1073qt-2` first."""
    root, env = _scenario(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--oneshot", *(f"={CATEGORY}/{pf}" for pf in installed)
    )
    assert rc == 0, out
    for pf in installed:
        assert _installed(root, pf), out
    (root / "var/lib/portage/world").write_text(
        "".join(f"{CATEGORY}/{name}\n" for name in world)
    )
    extra = []
    if path == "mixed":
        rc, out = _emerge(
            emerge_binary, env, "--buildpkgonly", "--oneshot", "--nodeps",
            f"={CATEGORY}/p1073qt-2",
        )
        assert rc == 0, out
        extra = ["--usepkg"]
    elif path == "jobs":
        extra = ["--jobs=2"]
    return root, env, extra


PATHS = ["serial", "jobs", "mixed"]


@pytest.mark.parametrize("path", PATHS)
def test_a_soft_blocked_package_is_unmerged_after_its_blocker_merges(
    emerge_binary, tmp_path, path
):
    """`p1073qt-2` blocks `<p1073sens-2`: the plan prints `[uninstall]` for
    `p1073sens-1`, and after the run it is gone while `p1073qt-2` is
    installed. Charter property 1: no installed package is blocked by
    another installed package."""
    root, env, extra = _setup(
        emerge_binary, tmp_path, path, ["p1073qt-1", "p1073sens-1"],
        ["p1073qt"],
    )
    rc, out = _emerge(
        emerge_binary, env, "--verbose", "--update", "--deep", *extra, "@world"
    )
    assert rc == 0, out
    rows = _rows(out)
    assert any("uninstall" in r and "p1073sens-1" in r for r in rows), out
    assert _installed(root, "p1073qt-2"), out
    assert not _installed(root, "p1073qt-1"), out
    assert not _installed(root, "p1073sens-1"), out
    assert not (root / "usr/share/p1073sens/v").exists(), out
    assert (root / "usr/share/p1073qt/v").read_text().strip() == "2", out
    assert ">>> Unmerging" in out and "p1073sens-1" in out, out


@pytest.mark.parametrize("path", PATHS)
def test_a_removable_orphan_and_what_it_held_are_unmerged(
    emerge_binary, tmp_path, path
):
    """The #1069 shape merged for real: `p1073meta-2` replaces `p1073meta-1`,
    so `p1073old-1` is an orphan, and `p1073qt-2` blocks `p1073sens-1`, which
    only `p1073old-1` needed. Both are unmerged, the consumer first."""
    root, env, extra = _setup(
        emerge_binary, tmp_path, path,
        ["p1073qt-1", "p1073sens-1", "p1073old-1", "p1073meta-1"],
        ["p1073meta"],
    )
    rc, out = _emerge(
        emerge_binary, env, "--verbose", "--update", "--deep", *extra, "@world"
    )
    assert rc == 0, out
    rows = _rows(out)
    assert any("uninstall" in r and "p1073old-1" in r for r in rows), out
    assert any("uninstall" in r and "p1073sens-1" in r for r in rows), out
    for pf in ("p1073qt-2", "p1073meta-2"):
        assert _installed(root, pf), out
    for pf in ("p1073old-1", "p1073sens-1", "p1073qt-1", "p1073meta-1"):
        assert not _installed(root, pf), out
    unmerging = [
        line for line in out.splitlines() if line.startswith(">>> Unmerging")
    ]
    old = next((i for i, l in enumerate(unmerging) if "p1073old-1" in l), None)
    sens = next((i for i, l in enumerate(unmerging) if "p1073sens-1" in l), None)
    assert old is not None and sens is not None and old < sens, out
