"""Backlog #1069: a package that only a replaced package kept is unmerged by the
plan, not a reason to refuse it.

The shape comes from the `@world` update behind #1068 (`kde-plasma/plasma-meta`,
`kde-plasma/kwin-x11`, `dev-qt/qtsensors`):

- `p1069meta-1` (in world) needs `p1069old` and `p1069qt`; its replacement
  `p1069meta-2` needs only `p1069qt`.
- `p1069old-1` needs `p1069qt` and `p1069sens`. Nothing in the tree gives it a
  newer version.
- `p1069qt-2` blocks `p1069sens-1`, and the tree has no newer `p1069sens`.

Once `p1069meta-2` replaces `p1069meta-1`, nothing in the plan needs
`p1069old`, so a depclean of the end state removes it. The plan unmerges
`p1069old-1` and then `p1069sens-1` and merges `p1069qt-2` and `p1069meta-2`.
Charter property 1: the end state keeps every package's dependencies, and a
package nobody needs is not a reason to hold the update. Portage unmerges
`p1069sens` and leaves `p1069old` installed with its dependency missing; this
plan deliberately does not.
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
        "repository": "t1069",
        "COUNTER": "1",
        "DESCRIPTION": pf,
    }
    for key, value in fields.items():
        (entry / key).write_text(value + "\n")


def _scenario(tmp_path):
    """Config root, target root and the child environment."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1069\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1069\n\n[t1069]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()

    _ebuild(repo, "p1069qt", "1", "0")
    _ebuild(repo, "p1069qt", "2", "0", "!<dev-libs/p1069sens-2")
    _ebuild(repo, "p1069sens", "1", "0")
    _ebuild(repo, "p1069meta", "2", "0", f"{CATEGORY}/p1069qt")
    _ebuild(repo, "p1069old", "1", "0", f"{CATEGORY}/p1069qt {CATEGORY}/p1069sens")
    write_repo_categories(repo)

    _installed(root, "p1069qt", "1", "0")
    _installed(root, "p1069sens", "1", "0")
    _installed(root, "p1069old", "1", "0", f"{CATEGORY}/p1069qt {CATEGORY}/p1069sens")
    _installed(root, "p1069meta", "1", "0", f"{CATEGORY}/p1069old {CATEGORY}/p1069qt")
    world = root / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text(f"{CATEGORY}/p1069meta\n")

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



@pytest.mark.parametrize("target", ["@world", "dev-libs/p1069meta"])
def test_a_package_only_a_replaced_package_kept_is_unmerged_not_refused(
    emerge_binary, tmp_path, target
):
    """The plan merges `qt-2` and `meta-2` and unmerges `old-1` and `sens-1`, the
    consumer first. It is not refused with "Cannot install ... without leaving".

    Expected from charter property 1 (the end state is consistent) and the
    depclean of that end state, which lists both packages. Portage 3.0.84
    unmerges `sens` and keeps `old` installed with a missing dependency."""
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
    assert "Cannot install" not in out, out
    rows = _rows(run.stdout)
    text = "\n".join(rows)
    for wanted in ("p1069qt-2", "p1069meta-2"):
        assert wanted in text, out
    old = next((i for i, r in enumerate(rows) if "p1069old-1" in r), None)
    sens = next((i for i, r in enumerate(rows) if "p1069sens-1" in r), None)
    assert old is not None and sens is not None, out
    assert "uninstall" in rows[old] and "uninstall" in rows[sens], out
    assert old < sens, out
