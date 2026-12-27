"""Backlog #1220: a binary whose USE satisfies a `[foo]` dependency is used.

Expected behaviour, from Portage 3.0.84 `_wrapped_select_pkg_highest_available_imp`
(`lib/_emerge/depgraph.py`) and the atlas fixture `g1_ignored_binary`: `app`
depends on `dev-libs/b[foo]`; the ebuild of b has IUSE=foo, configured USE is
empty, and the binary of b was built with USE=foo. With `--usepkg` Portage
plans the binary b (whose baked USE satisfies the atom) and succeeds, without a
`package.use` change: the same-version ebuild's target USE carries the atom's
requirement before the binary's respect-use comparison.
An ebuild-only tree still asks for the `package.use` change (the control).
"""

import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"


def _ebuild(repo, name, version, keys):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{keys.get("SLOT", "0")}"\n'
        'KEYWORDS="amd64"\n'
        + "".join(
            f'{key}="{value}"\n'
            for key, value in keys.items()
            if key != "SLOT"
        )
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    cache_text = (
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT={keys.get('SLOT', '0')}\n"
        + "".join(
            f"{key}={value}\n" for key, value in keys.items() if key != "SLOT"
        )
        + f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    (cache / pf).write_text(cache_text)


def _packages_index(pkgdir, entries):
    pkgdir.mkdir(parents=True)
    blocks = ["VERSION: 0\nTIMESTAMP: 0\nPACKAGES: %d\n" % len(entries)]
    for entry in entries:
        cpv = entry["CPV"]
        name_version = cpv.split("/", 1)[1]
        name = name_version.rsplit("-", 1)[0]
        version = name_version.rsplit("-", 1)[1]
        fields = {
            "IUSE": entry.get("IUSE", ""),
            "KEYWORDS": entry.get("KEYWORDS", "amd64"),
            "USE": entry.get("USE", ""),
            "SLOT": entry.get("SLOT", "0"),
            "REPO": "t1220",
            "CHOST": entry.get("CHOST", ""),
            "DEPEND": "",
            "RDEPEND": "",
            "BDEPEND": "",
            "IDEPEND": "",
            "PDEPEND": "",
            "BUILD_ID": entry.get("BUILD_ID", ""),
            "BUILD_TIME": entry.get("BUILD_TIME", "0"),
            "LICENSE": "",
            "PROPERTIES": "",
            "RESTRICT": "",
            "repository": "t1220",
        }
        lines = [
            f"CPV: {cpv}",
            "DEFINED_PHASES: -",
            f"DESCRIPTION: {name}-{version}",
            "EAPI: 8",
        ] + [f"{key}: {value}" for key, value in fields.items()]
        blocks.append("\n".join(lines) + "\n")
    (pkgdir / "Packages").write_text("\n".join(blocks))


def _scenario(tmp_path, ebuild_only=False):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        root / "var/lib/portage",
        tmp_path / "pt",
        tmp_path / "dist",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1220\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1220\n\n[t1220]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
    )
    (root / "var/lib/portage/world").write_text("")
    _ebuild(repo, "a", "1", {"RDEPEND": "dev-libs/b[foo]"})
    _ebuild(repo, "b", "1", {"IUSE": "foo"})
    write_repo_categories(repo)
    if not ebuild_only:
        _packages_index(
            pkgdir,
            [{"CPV": "dev-libs/b-1", "IUSE": "foo", "USE": "foo"}],
        )
    env = dict(os.environ)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "pt"),
        DISTDIR=str(tmp_path / "dist"),
        PKGDIR=str(pkgdir),
        NOCOLOR="yes",
    )
    for key in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES", "GENTOO_MIRRORS"):
        env.pop(key, None)
    return env


def _run(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--color=n", *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout + run.stderr, [
        line for line in run.stdout.splitlines() if line.startswith("[")
    ]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    "extra", [[], ["--backtrack=0"]], ids=["default-backtrack", "no-backtrack"]
)
def test_binary_with_satisfying_use_is_planned(emerge_binary, tmp_path, solver, extra):
    env = _scenario(tmp_path)
    rc, out, rows = _run(emerge_binary, env, "--usepkg", *extra, *solver, "dev-libs/a")
    assert rc == 0, out
    assert any(r.startswith("[binary") and "dev-libs/b-1" in r for r in rows), out
    assert any(r.startswith("[ebuild") and "dev-libs/a-1" in r for r in rows), out
    assert "USE changes" not in out, out
    assert "package.use" not in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_ebuild_only_still_asks_for_the_use_change(emerge_binary, tmp_path, solver):
    """Opposite: without the binary, Portage proposes the package.use change."""
    env = _scenario(tmp_path, ebuild_only=True)
    rc, out, rows = _run(emerge_binary, env, "--usepkg", *solver, "dev-libs/a")
    assert rc == 1, out
    assert any(r.startswith("[ebuild") and "dev-libs/b-1" in r and 'USE="foo"' in r for r in rows), out
    assert "The following USE changes are necessary to proceed:" in out, out
    assert ">=dev-libs/b-1 foo" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_the_binary_is_not_used_when_nothing_asks_for_its_use(emerge_binary, tmp_path, solver):
    """Opposite: without a `[foo]` dependency the configured USE decides."""
    env = _scenario(tmp_path)
    rc, out, rows = _run(emerge_binary, env, "--usepkg", *solver, "dev-libs/b")
    assert rc == 0, out
    assert len(rows) == 1 and rows[0].startswith("[ebuild") and "dev-libs/b-1" in rows[0], out
