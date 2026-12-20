"""Backlog #1068: an installed package that only a replaced package needed is
not rebuilt, and does not drag the update into a slot conflict.

The shape comes from a real `@world` update (`kde-plasma/plasma-meta` and
`kde-plasma/kwin-x11`):

- `p1068meta-1` (in world) needs `p1068old`, `p1068qt` and `p1068lib`; its
  replacement `p1068meta-2` needs only `p1068qt` and `p1068lib`.
- `p1068old-1` recorded the slot-operator binding `p1068qt:0/1=`. The tree can
  only offer `p1068old-1` again, and that ebuild pins `=p1068lib-1*`.
- `p1068qt` moves from `0/1` to `0/2`, which makes the binding of `p1068old`
  stale, and `p1068lib` moves from 1 to 2.

Once `p1068meta-2` replaces `p1068meta-1`, nothing in the plan needs
`p1068old`. It is neither rebuilt nor upgraded: the plan is `p1068qt-2`,
`p1068lib-2` and `p1068meta-2`. Rebuilding `p1068old` would pull `p1068lib-1`
back in and give two instances of the `p1068lib` slot (charter: no slot holds
two packages). Portage's depgraph judges rebuilds on the graph it is building,
not on the installed tree it replaces, and so does this plan.
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name, version, slot, rdepend=""):
    """One tree ebuild with its md5-cache entry."""
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\nRDEPEND={rdepend}\n"
        f"SLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _installed(root, name, version, slot, rdepend=""):
    """One VDB entry, with the files Portage and portuale both read."""
    pf = f"{name}-{version}"
    entry = root / "var/db/pkg" / CATEGORY / pf
    entry.mkdir(parents=True)
    fields = {
        "CATEGORY": CATEGORY,
        "PF": pf,
        "SLOT": slot,
        "EAPI": "8",
        "KEYWORDS": "amd64",
        "RDEPEND": rdepend,
        "repository": "t1068",
        "COUNTER": "1",
        "DESCRIPTION": pf,
    }
    for key, value in fields.items():
        (entry / key).write_text(value + "\n")


def _scenario(tmp_path, newer_old=False):
    """Config root, target root and the child environment. With `newer_old`
    the tree offers `p1068old-2` (still pinning `lib` 1) and `meta-2` asks for
    the new `qt` and `lib` itself, so the first walk, without `--deep`, moves
    them."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1068\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1068\n\n[t1068]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()

    # The tree after the update: the new meta no longer needs `old`, and the
    # only `old` it can offer pins `lib` back to its first version.
    _ebuild(repo, "p1068qt", "1", "0/1")
    _ebuild(repo, "p1068qt", "2", "0/2")
    _ebuild(repo, "p1068lib", "1", "0")
    _ebuild(repo, "p1068lib", "2", "0")
    if newer_old:
        _ebuild(repo, "p1068meta", "2", "0", f">={CATEGORY}/p1068qt-2 >={CATEGORY}/p1068lib-2")
        _ebuild(repo, "p1068old", "2", "0", "dev-libs/p1068qt:= =dev-libs/p1068lib-1*")
    else:
        _ebuild(repo, "p1068meta", "2", "0", f"{CATEGORY}/p1068qt {CATEGORY}/p1068lib")
        _ebuild(repo, "p1068old", "1", "0", "dev-libs/p1068qt:= =dev-libs/p1068lib-1*")
    write_repo_categories(repo)

    # The installed system before it.
    _installed(root, "p1068qt", "1", "0/1")
    _installed(root, "p1068lib", "1", "0")
    _installed(
        root,
        "p1068meta",
        "1",
        "0",
        f"{CATEGORY}/p1068old {CATEGORY}/p1068qt {CATEGORY}/p1068lib",
    )
    _installed(root, "p1068old", "1", "0", f"{CATEGORY}/p1068qt:0/1= >=dev-libs/p1068lib-1")
    world = root / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text(f"{CATEGORY}/p1068meta\n")

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def _rows(out):
    return [line for line in out.splitlines() if line.startswith("[")]


@pytest.mark.parametrize("target", ["@world", "dev-libs/p1068meta"])
def test_a_holder_only_a_replaced_package_needed_is_left_alone(
    emerge_binary, tmp_path, target
):
    """The update is `qt-2`, `lib-2` and `meta-2`; `p1068old` gets no row and the
    run reports no slot conflict.

    Expected from the charter (no slot holds two packages; the end state keeps
    every package's dependencies satisfiable) and from Portage 3.0.84, whose
    ResolverPlayground returns exactly `[qt-2, lib-2, meta-2]` for this tree
    (its slot-operator rebuilds work on the graph it builds, not on the
    installed tree it replaces)."""
    env = _scenario(tmp_path)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--update", "--deep", target],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run.stdout))
    for wanted in ("p1068qt-2", "p1068lib-2", "p1068meta-2"):
        assert wanted in rows, out
    assert "p1068old" not in rows, out
    assert "slot conflict" not in out, out


@pytest.mark.parametrize("target", ["@world", "dev-libs/p1068meta"])
def test_the_first_walk_does_not_upgrade_a_holder_only_a_replaced_package_needed(
    emerge_binary, tmp_path, target
):
    """Without `--deep` the first walk's merges are the plan. That walk must
    not schedule `p1068old` either: its newer version pins `lib` 1, the search
    then masked `meta-2` and the plan came out empty (backlog #1071).

    Expected from the charter (property 3: `meta`, `qt` and `lib` end at their
    newest versions; property 1: no slot holds two packages)."""
    env = _scenario(tmp_path, newer_old=True)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--update", target],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = "\n".join(_rows(run.stdout))
    for wanted in ("p1068qt-2", "p1068lib-2", "p1068meta-2"):
        assert wanted in rows, out
    assert "p1068old" not in rows, out
    assert "masked or don't exist" not in out, out
