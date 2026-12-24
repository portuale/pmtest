"""Backlog #1200: a provider rebuilt at the same sub-slot does not rebuild a
package whose only stale slot-operator binding is a build-time one.

Shape from `emerge -puD --with-bdeps=y @world` on the portuale container
(2026-12-23): the installed `dev-vcs/pkgcruft-git` records
`DEPEND=dev-libs/libgit2:0/2.0=` while libgit2 1.9 (0/1.9) is installed, and
the walk reinstalls libgit2 on the way. Every library pkgcruft-git needs is
provided. Portage lists nothing for it; portuale listed it as `rR`.

PMS (slot operator dependencies): `:=` says the package breaks without the
recorded sub-slot "for runtime dependencies" only. A provider that comes back
with the sub-slot it already has changes nothing for the consumer.

The twin case moves the provider to a new sub-slot: the rebuild stays.
"""

import hashlib
import shutil
import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import _ebuild, _installed, _scenario

LIB = "dev-libs/p1200lib"


def _consumer_ebuild(repo):
    """The consumer: a build-time `:=` dependency and no runtime one."""
    pf = "p1200app-1"
    depend = f"{LIB}:="
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\n'
    )
    pkg_dir = repo / "dev-libs/p1200app"
    pkg_dir.mkdir(parents=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    (repo / "metadata/md5-cache/dev-libs").mkdir(parents=True, exist_ok=True)
    (repo / f"metadata/md5-cache/dev-libs/{pf}").write_text(
        f"DEPEND={depend}\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _shape(tmp_path, provider):
    """The provider version and sub-slot in the tree; installed is 1.9 (0/1.9)."""
    version, slot, iuse = provider
    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / "dev-libs")
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    (tmp_path / "binhost/Packages").write_text(
        "VERSION: 0\nTIMESTAMP: 0\nPACKAGES: 0\n\n"
    )
    _ebuild(repo, "p1200lib", version, slot, iuse=iuse)
    _consumer_ebuild(repo)
    write_repo_categories(repo)
    _installed(root, "p1200lib", "1.9", "0/1.9")
    _installed(root, "p1200app", "1", "0")
    vdb = root / "var/db/pkg/dev-libs"
    (vdb / "p1200lib-1.9/PROVIDES").write_text("x86_64: libp1200.so.1\n")
    (vdb / "p1200app-1/DEPEND").write_text(f"{LIB}:0/2.0=\n")
    (vdb / "p1200app-1/REQUIRES").write_text("x86_64: libp1200.so.1\n")
    (root / "var/lib/portage/world").write_text("dev-libs/p1200app\n")
    return env


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize(
    ("provider", "rows"),
    [
        # A changed IUSE makes `--newuse` reinstall the provider as it is.
        (("1.9", "0/1.9", "extra"), ["p1200lib-1.9"]),
        (("2.1", "0/2.1", ""), ["p1200lib-2.1", "p1200app-1"]),
    ],
    ids=["same-sub-slot", "new-sub-slot"],
)
def test_build_binding_rebuild_needs_a_moved_provider(
    emerge_binary, tmp_path, provider, rows, solver
):
    """The consumer is listed only when the provider's sub-slot changes."""
    env = _shape(tmp_path, provider)
    run = subprocess.run(
        [
            str(emerge_binary),
            "--pretend",
            "--update",
            "--deep",
            "--newuse",
            "--with-bdeps=y",
            *solver,
            "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    listed = [line for line in run.stdout.splitlines() if line.startswith("[")]
    assert len(listed) == len(rows), out
    for line, name in zip(listed, rows):
        assert name in line, out
