"""Backlog #1081: an installed package whose only binding to a provider is a
build-time one is not rebuilt because the provider sits at another sub-slot.

Shape from the `@world` update on the portuale container (2026-12-20):
`dev-vcs/pkgcruft-git` build 3 is installed with `libgit2:0/2.0=` in `DEPEND`
only, `libgit2` is at 1.9 (`0/1.9`) and the binhost offers `libgit2` 2.0.0
with no ebuild, so the move cannot be merged.

- `p1081lib-1` (SLOT 0/1) is installed and is the only ebuild; the binhost
  has `p1081lib-2` (SLOT 0/2) without an ebuild.
- `p1081tool-1` is installed with `<p1081lib-2:0/1=` and holds the library at
  1, so the binary-only `p1081lib-2` cannot be merged.
- `p1081app-1` is installed (build 3) with `DEPEND=p1081lib:0/2=` and no
  runtime dependency on the library. The binhost has build 2 (bound to
  `0/1`) and build 3 (bound to `0/2`).

The installed app works without the library it was built against. Portage
3.0.84 treats the build-time dependencies of an installed package as
optional under `--with-bdeps=y` and drops one it cannot satisfy
(`depgraph.py:4286-4304`, `3410-3413`), so it lists nothing. The plan must
not reinstall the app from build 2. Charter: a plan does not rebuild what
needs no rebuild.
"""

import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import (
    CATEGORY,
    _ebuild,
    _installed,
    _scenario,
    _stanza,
)

LIB = f"{CATEGORY}/p1081lib"


@pytest.mark.parametrize("with_bdeps", ["y", "n"])
def test_installed_build_time_binding_does_not_reinstall(
    emerge_binary, tmp_path, with_bdeps
):
    """No row at all: not the older binary build, not the library."""
    import shutil

    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    _ebuild(repo, "p1081lib", "1", "0/1")
    _ebuild(repo, "p1081app", "1", "0")
    _ebuild(repo, "p1081tool", "1", "0", f"<{LIB}-2:=")
    write_repo_categories(repo)
    _installed(root, "p1081lib", "1", "0/1")
    _installed(root, "p1081app", "1", "0", "", 3)
    _installed(root, "p1081tool", "1", "0", f"<{LIB}-2:0/1=")
    (root / "var/db/pkg" / CATEGORY / "p1081app-1/DEPEND").write_text(f"{LIB}:0/2=\n")
    stanzas = [
        _stanza("p1081app", "1", 2, "0", "").replace(
            "RDEPEND: \n", f"DEPEND: {LIB}:0/1=\nRDEPEND: \n"
        ),
        _stanza("p1081app", "1", 3, "0", "").replace(
            "RDEPEND: \n", f"DEPEND: {LIB}:0/2=\nRDEPEND: \n"
        ),
        _stanza("p1081lib", "2", 1, "0/2", ""),
    ]
    (tmp_path / "binhost/Packages").write_text(
        f"VERSION: 0\nTIMESTAMP: 0\nPACKAGES: {len(stanzas)}\n\n" + "\n".join(stanzas)
    )
    (root / "var/lib/portage/world").write_text(f"{CATEGORY}/p1081app\n{CATEGORY}/p1081tool\n")
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--newuse", f"--with-bdeps={with_bdeps}", "--getbinpkg=y", "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    assert not rows, out
