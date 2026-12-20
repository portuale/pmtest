"""Backlog #1070: a binary built against the old sub-slot of a library is not
taken when the update moves the library; the ebuild is.

Shape from the `@world` update behind libjxl 0.12 -> 0.13 and sdl2-image:

- `p1070lib` has `1` (SLOT 0/1) installed and `2` (SLOT 0/2) in the tree.
- `p1070app-1` needs `p1070lib:=`. Installed, and as a binary in PKGDIR, it
  was built against `p1070lib:0/1=`. The tree ebuild binds nothing yet.
- `p1070meta-1` (in world) needs `p1070app` and `p1070lib`.

The binary `p1070app` still binds `p1070lib:0/1=`, so taking it would pull the
old library back next to `p1070lib-2`. The plan merges `p1070lib-2` and builds
`p1070app-1` from the ebuild. Charter: no slot holds two packages, packages as
new as possible. Portage 3.0.84 does the same.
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
        "repository": "t1070",
        "COUNTER": "1",
        "DESCRIPTION": pf,
    }
    for key, value in fields.items():
        (entry / key).write_text(value + "\n")


def _packages_index(pkgdir, binaries):
    """A PKGDIR `Packages` index listing `binaries`, each (name, version,
    slot, rdepend). Index-only entries are what the other pmtest fixtures use."""
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(binaries)]
    for name, version, slot, rdepend in binaries:
        blocks.append(
            f"CPV: {CATEGORY}/{name}-{version}\nDEFINED_PHASES: -\n"
            f"DESCRIPTION: {name}-{version}\nEAPI: 8\nIUSE:\nKEYWORDS: amd64\n"
            f"RDEPEND: {rdepend}\nREPO: t1070\nSLOT: {slot}\nUSE:\nBUILD_ID: 1\n"
        )
    (pkgdir / "Packages").write_text("\n".join(blocks))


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
    _ebuild(repo, "p1070lib", "1", "0/1")
    _ebuild(repo, "p1070lib", "2", "0/2")
    _ebuild(repo, "p1070app", "1", "0", f"{lib}:=")
    _ebuild(repo, "p1070meta", "1", "0", f"{CATEGORY}/p1070app {lib}")
    write_repo_categories(repo)

    _packages_index(
        pkgdir,
        [
            ("p1070lib", "1", "0/1", ""),
            ("p1070lib", "2", "0/2", ""),
            ("p1070app", "1", "0", f"{lib}:0/1="),
        ],
    )

    _installed(root, "p1070lib", "1", "0/1")
    _installed(root, "p1070app", "1", "0", f"{lib}:0/1=")
    _installed(root, "p1070meta", "1", "0", f"{CATEGORY}/p1070app {lib}")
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
def test_a_binary_bound_to_the_old_subslot_is_replaced_by_the_ebuild(
    emerge_binary, tmp_path, extra
):
    """`lib-2` is merged and `app-1` is rebuilt from the ebuild. The binary
    `app-1` binds `lib:0/1=`, so taking it needs `lib-1` next to `lib-2`."""
    env = _scenario(tmp_path)
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--usepkg", *extra, "@world",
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
    lib2 = [r for r in rows if "p1070lib-2" in r]
    app = [r for r in rows if "p1070app-1" in r]
    assert lib2, out
    assert not [r for r in rows if "p1070lib-1" in r], out
    assert len(app) == 1 and app[0].startswith("[ebuild"), out
