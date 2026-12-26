"""Backlog #1361: with two binhosts carrying the same version and `BUILD_ID`,
the merge installs the build the plan showed, from the binhost that holds it.

Expected behaviour: the plan row names one build (`USE="foo -bar"`, `-1`
`BUILD_ID` suffix), and that exact build is what gets downloaded and merged.
Sources:
- Portage `dbapi._cmp_cpv` (`lib/portage/dbapi/__init__.py:58-66`) and
  `Package.__gt__` (`lib/_emerge/Package.py:914-922`): two builds of one
  version are ordered by `BUILD_TIME`, so the newer build (`USE="foo -bar"`)
  wins regardless of which binhost has the higher `priority`.
- Portage `BinpkgFetcher` (`lib/_emerge/BinpkgFetcher.py:30-32, 83-92`) and
  `bintree.getname` (`lib/portage/dbapi/bintree.py:2521-2547`): the fetcher
  looks up the record by the chosen package's instance key and fetches its
  `PATH` from that record's `BASE_URI`, into its `location`.
- `portage(5)` `binrepos.conf` `priority`: when the same instance exists in
  multiple binhosts, higher priority is preferred (`bintree.py:1399-1401`
  iterates binrepos highest-priority-first and `bintree.py:1852` skips a
  `cpv` already present).

Observed reference runs: portage-atlas `scenarios/cases/g21_tworepos.py`
with Portage 327efffc9 (`scenarios/run.py` row 156; log of 2026-12-26):
- `new-has-higher-priority` and `old-has-higher-priority` both printed
  `[binary  N g   ] dev-libs/a-1-1::test ... USE="foo -bar"` and fetched
  from `.../new/...` into `dl-n`, installing `USE` `foo` (and `/foo`).
  Portuale also printed `USE="foo -bar"` in both, but in
  `new-has-higher-priority` fetched `.../old/...` into `dl-o` and installed
  `bar`.
- `local-old-remote-new` (`-g -K`) fetched `.../binhost/...` into `dl-h`
  and installed `foo` in both managers (control).

Temporary roots, a generated repository with real md5-cache entries, and
`file://` binhosts. The oracle is the plan rows, the merge messages and exit
code, the installed files, the VDB `USE`/`BUILD_TIME`, and which binrepo
download directory received a package.
"""

import hashlib
import os
import shutil
import subprocess
import time

import pytest

from conftest import write_repo_categories

CATEGORY = "dev-libs"
PN = "p1361twobin"
PF = f"{PN}-1"
ATOM = f"{CATEGORY}/{PN}"


def _write_ebuild(repo):
    text = (
        f'EAPI=8\nDESCRIPTION="{PF}"\nSLOT="0"\nKEYWORDS="amd64"\nIUSE="foo bar"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/p1361\n"
        "\tif use foo; then\n"
        '\t\techo foo > "${ED}"/usr/share/p1361/value || die\n'
        "\telse\n"
        '\t\techo bar > "${ED}"/usr/share/p1361/value || die\n'
        "\tfi\n"
        "}\n"
    )
    pkg_dir = repo / CATEGORY / PN
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{PF}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / PF).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={PF}\nEAPI=8\nIUSE=foo bar\n"
        "KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    for d in (cfg / "etc/portage", repo / "profiles/default", repo / "metadata",
              pkgdir, root / "var/lib/portage", tmp_path / "pt", tmp_path / "dist"):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1361\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (repo / "profiles/categories").write_text(CATEGORY + "\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1361\n\n[t1361]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
        'FEATURES="-news -sandbox -usersandbox -userpriv -userfetch -usersync '
        '-pid-sandbox -network-sandbox -ipc-sandbox -mount-sandbox"\n'
        'PORTAGE_COMPRESS=""\n'
    )
    (root / "var/lib/portage/world").write_text("")
    _write_ebuild(repo)
    write_repo_categories(repo)

    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        DISTDIR=str(tmp_path / "dist"),
        PKGDIR=str(pkgdir),
        NOCOLOR="yes",
    )
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES"):
        env.pop(key, None)
    return cfg, root, pkgdir, env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def _stanza_for(pkg_dir):
    cpv = f"{CATEGORY}/{PF}"
    blocks = [b for b in (pkg_dir / "Packages").read_text().split("\n\n") if b.strip()]
    for block in blocks[1:]:
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if ": " in line
        )
        if fields.get("CPV") == cpv:
            return fields
    raise AssertionError(f"no Packages stanza for {cpv} in {pkg_dir}")


def _only_gpkg(pkg_dir):
    files = [p for p in pkg_dir.rglob("*.gpkg.tar") if p.is_file()]
    assert len(files) == 1, files
    return files[0]


def _gpkgs_in(download_dir):
    if not download_dir.exists():
        return []
    return [p for p in download_dir.rglob("*.gpkg.tar") if p.is_file()]


def _build_bar_and_foo(emerge_binary, env, cfg, pkgdir, tmp_path):
    """Two `BUILD_ID` builds of one version: `bar` first, `foo` after 1.1 s.

    Each is published to its own directory and removed from `$PKGDIR`, like
    `g21_tworepos.py`'s `publish()`, so both get `BUILD_ID` 1 and their own
    `PATH` in their own `Packages`.
    """
    (cfg / "etc/portage/package.use").write_text(f"{ATOM} bar -foo\n")
    rc, out = _emerge(emerge_binary, env, "-B", "--color=n", f"={PF}")
    assert rc == 0, out
    old = tmp_path / "old"
    shutil.copytree(pkgdir, old)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()

    time.sleep(1.1)
    (cfg / "etc/portage/package.use").write_text(f"{ATOM} foo -bar\n")
    rc, out = _emerge(emerge_binary, env, "-B", "--color=n", f"={PF}")
    assert rc == 0, out
    new = tmp_path / "new"
    shutil.copytree(pkgdir, new)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()

    old_st = _stanza_for(old)
    new_st = _stanza_for(new)
    assert old_st["BUILD_ID"] == new_st["BUILD_ID"], (old_st, new_st)
    assert int(old_st["BUILD_TIME"]) < int(new_st["BUILD_TIME"]), (old_st, new_st)
    assert "bar" in old_st["USE"].split() and "foo" not in old_st["USE"].split()
    assert "foo" in new_st["USE"].split() and "bar" not in new_st["USE"].split()
    return old, new, new_st


def _write_binrepos(cfg, tmp_path, sections):
    text = ""
    for name, path, priority in sections:
        text += (
            f"[{name}]\nsync-uri = file://{path}\nlocation = {tmp_path / f'dl-{name}'}\n"
            f"verify-signature = false\npriority = {priority}\n\n"
        )
    (cfg / "etc/portage/binrepos.conf").write_text(text)


def _assert_foo_installed_and_reported(root, new_stanza, out):
    for word in (">>> Emerging binary", ">>> Installing", ">>> Completed"):
        assert word in out, out
    assert (root / "usr/share/p1361/value").read_text().strip() == "foo", out
    vdb = root / "var/db/pkg" / CATEGORY / PF
    installed_use = (vdb / "USE").read_text().split()
    assert "foo" in installed_use and "bar" not in installed_use, installed_use
    assert (vdb / "BUILD_TIME").read_text().strip() == new_stanza["BUILD_TIME"], out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    "old_priority,new_priority",
    [(1, 10), (10, 1)],
    ids=["new-has-higher-priority", "old-has-higher-priority"],
)
def test_merge_installs_the_binhost_build_the_plan_showed(
    emerge_binary, tmp_path, old_priority, new_priority, solver
):
    cfg, root, pkgdir, env = _setup(tmp_path)
    old, new, new_st = _build_bar_and_foo(emerge_binary, env, cfg, pkgdir, tmp_path)
    _write_binrepos(cfg, tmp_path, [("o", old, old_priority), ("n", new, new_priority)])

    rc, out = _emerge(
        emerge_binary, env, "-G", "-p", "-v", "--color=n", "--binpkg-respect-use=n", *solver, ATOM
    )
    assert rc == 0, out
    plan_rows = [line for line in out.splitlines() if line.startswith("[binary")]
    assert len(plan_rows) == 1, out
    assert f"{PF}-1" in plan_rows[0] and 'USE="foo -bar"' in plan_rows[0], plan_rows

    rc, out = _emerge(
        emerge_binary, env, "-G", "-v", "--color=n", "--binpkg-respect-use=n", *solver, ATOM
    )
    assert rc == 0, out
    merge_plan = [line for line in out.splitlines() if line.startswith("[binary")]
    assert len(merge_plan) == 1 and 'USE="foo -bar"' in merge_plan[0], out
    _assert_foo_installed_and_reported(root, new_st, out)

    # Downloaded from `n` (the owner of the `foo` build), never from `o`.
    assert _gpkgs_in(tmp_path / "dl-n"), out
    assert _gpkgs_in(tmp_path / "dl-o") == [], out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_identical_instance_comes_from_higher_priority_binhost(
    emerge_binary, tmp_path, solver
):
    """Opposite case: the very same instance on two binhosts is taken from
    the higher-priority one (`portage(5)` `priority`), not fetched twice."""
    cfg, root, pkgdir, env = _setup(tmp_path)
    (cfg / "etc/portage/package.use").write_text(f"{ATOM} foo -bar\n")
    rc, out = _emerge(emerge_binary, env, "-B", "--color=n", f"={PF}")
    assert rc == 0, out
    h_lo, h_hi = tmp_path / "h_lo", tmp_path / "h_hi"
    shutil.copytree(pkgdir, h_lo)
    shutil.copytree(pkgdir, h_hi)
    st = _stanza_for(h_hi)
    shutil.rmtree(pkgdir)
    pkgdir.mkdir()
    _write_binrepos(cfg, tmp_path, [("lo", h_lo, 1), ("hi", h_hi, 10)])

    rc, out = _emerge(
        emerge_binary, env, "-G", "-v", "--color=n", "--binpkg-respect-use=n", *solver, ATOM
    )
    assert rc == 0, out
    _assert_foo_installed_and_reported(root, st, out)
    assert _gpkgs_in(tmp_path / "dl-hi")
    assert _gpkgs_in(tmp_path / "dl-lo") == []


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_local_old_remote_new_keeps_local_and_installs_remote(
    emerge_binary, tmp_path, solver
):
    """Control from `g21_tworepos.py`: an older local `$PKGDIR` build sharing
    `BUILD_ID` does not block the newer remote build (`-g -K`), and the local
    file is left alone."""
    cfg, root, pkgdir, env = _setup(tmp_path)
    old, new, new_st = _build_bar_and_foo(emerge_binary, env, cfg, pkgdir, tmp_path)
    shutil.copytree(old, pkgdir, dirs_exist_ok=True)
    local_file = _only_gpkg(pkgdir)
    local_bytes = local_file.read_bytes()
    _write_binrepos(cfg, tmp_path, [("h", new, 1)])

    rc, out = _emerge(
        emerge_binary, env, "-g", "-K", "-v", "--color=n", "--binpkg-respect-use=n", *solver, ATOM
    )
    assert rc == 0, out
    assert 'USE="foo -bar"' in out, out
    _assert_foo_installed_and_reported(root, new_st, out)
    assert local_file.read_bytes() == local_bytes
