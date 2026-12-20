"""Backlog #1070 bug A: two binaries with the same version and BUILD_ID, one
in the local PKGDIR and one on a binhost, are two instances. The one chosen is
the one whose dependencies are walked.

Shape from the `@world` update behind libfido2 and openssl 3 -> 4:

- `p1070alib` has `1` (SLOT 0/1) installed and `2` (SLOT 0/2) in the tree.
- `p1070aapp-1` needs `p1070alib:=` and is installed, built against `0/1`.
- The local PKGDIR has `p1070aapp-1` build 2, BUILD_TIME 1000, built against
  `p1070alib:0/1=`. The binhost has `p1070aapp-1` build 2 too, but newer
  (BUILD_TIME 2000) and built against `p1070alib:0/2=`.

`--getbinpkg` takes the newest build, the remote one. Its own dependencies
bind `p1070alib:0/2=`, so the plan is `p1070alib-2` plus the remote binary,
with no row for `p1070alib-1` and no slot conflict. Reading the local build's
dependencies instead pulled `p1070alib-1` back next to `p1070alib-2`.
Expected from Portage: the binary instance key is
`(cpv, build_id, file_size, build_time, mtime)` (`dbapi/virtual.py`,
`_instance_key_multi_instance`), the newest BUILD_TIME wins
(`dbapi/__init__.py`, `_cmp_cpv`), and the depgraph walks the chosen package
object's own metadata. Charter property 1: no slot holds two packages.
"""

import hashlib
import os
import subprocess

from conftest import write_repo_categories

CATEGORY = "dev-libs"
LIB = f"{CATEGORY}/p1070alib"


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
        "repository": "t1070a",
        "COUNTER": "1",
        "DESCRIPTION": pf,
    }
    for key, value in fields.items():
        (entry / key).write_text(value + "\n")


def _app_build(build_time, rdepend):
    """One `Packages` stanza of `p1070aapp-1` build 2."""
    return (
        f"BUILD_ID: 2\nBUILD_TIME: {build_time}\nCPV: {CATEGORY}/p1070aapp-1\n"
        f"DEFINED_PHASES: -\nDESCRIPTION: p1070aapp-1\nEAPI: 8\nIUSE:\n"
        f"KEYWORDS: amd64\nPATH: {CATEGORY}/p1070aapp/p1070aapp-1-2.gpkg.tar\n"
        f"RDEPEND: {rdepend}\nREPO: t1070a\nSIZE: 1\nSLOT: 0\nUSE:\n"
    )


def _packages(directory, stanza):
    directory.mkdir(parents=True)
    (directory / "Packages").write_text(
        "VERSION: 0\nTIMESTAMP: 0\nPACKAGES: 1\n\n" + stanza
    )


def _scenario(tmp_path):
    """Config root, target root, PKGDIR, binhost and the child environment."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    binhost = tmp_path / "binhost"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1070a\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1070a\n\n[t1070a]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/binrepos.conf").write_text(
        f"[t1070ahost]\nsync-uri = file://{binhost}\npriority = 1\n"
        f"location = {tmp_path / 'download'}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\nFEATURES="binpkg-multi-instance"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()

    _ebuild(repo, "p1070alib", "1", "0/1")
    _ebuild(repo, "p1070alib", "2", "0/2")
    _ebuild(repo, "p1070aapp", "1", "0", f"{LIB}:=")
    write_repo_categories(repo)

    _packages(pkgdir, _app_build(1000, f"{LIB}:0/1="))
    _packages(binhost, _app_build(2000, f"{LIB}:0/2="))

    _installed(root, "p1070alib", "1", "0/1")
    _installed(root, "p1070aapp", "1", "0", f"{LIB}:0/1=")
    world = root / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text(f"{CATEGORY}/p1070aapp\n{LIB}\n")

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


def test_the_newer_remote_build_is_walked_not_the_local_one(emerge_binary, tmp_path):
    """`p1070alib-2` is merged and `p1070aapp-1` comes from the binhost; the
    local build 2's `p1070alib:0/1=` never pulls `p1070alib-1` back."""
    env = _scenario(tmp_path)
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--getbinpkg=y", "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "slot conflict" not in out.lower(), out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    assert [r for r in rows if "p1070alib-2" in r], out
    assert not [r for r in rows if "p1070alib-1" in r], out
    app = [r for r in rows if "p1070aapp-1" in r]
    assert len(app) == 1 and app[0].startswith("[binary"), out
    # The `g` column: the binary comes from the binhost.
    assert "g" in app[0].split("]")[0], out
