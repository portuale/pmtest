"""Backlog #1078: a stale slot-operator binding rebuilds the slot that
records it, never another installed slot of the same package.

Shape from the `@world` update on the portuale container (2026-12-20), where
`dev-db/postgresql:17` and `dev-lang/rust:1.98.1` record `openssl:0/3=` while
openssl is at `0/4`, and portuale reinstalled `postgresql:18`, `postgresql:19`
and `rust:1.100.0` instead:

- `p1078ssl-2` (SLOT 0/2) is installed and is the only version.
- `p1078db` is installed in two slots: `17.1` (SLOT 17) recorded against
  `p1078ssl:0/1=` (stale) and `18.1` (SLOT 18) recorded against
  `p1078ssl:0/2=` (current). Both ebuilds need `p1078ssl:=`.
- Slot 17 is reached either from the world file (`p1078db:17`) or through
  `p1078tool`, which needs `p1078db:17`.

The rebuild was keyed by `category/package` and seeded as the bare
`dev-libs/p1078db`, so the plan reinstalled slot 18 as well. Expected from
Portage 3.0.84 (`depgraph.py`, `_replace_installed_atom` returns the slot
atom; probe of 2026-12-20 on these files): one `[ebuild rR]
p1078db-17.1:17` row and nothing for slot 18. Charter: a plan does not
rebuild what needs no rebuild (property 3 is unaffected; the extra row is
pure cost).
"""

import subprocess

import pytest

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import _ebuild, _installed, _scenario

LIB = "dev-libs/p1078ssl"


def _shape(tmp_path, world):
    """The 1077 config, repo and root, refilled with the two-slot shape."""
    import shutil

    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / "dev-libs")
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    (tmp_path / "binhost/Packages").write_text(
        "VERSION: 0\nTIMESTAMP: 0\nPACKAGES: 0\n\n"
    )
    _ebuild(repo, "p1078ssl", "2", "0/2")
    _ebuild(repo, "p1078db", "17.1", "17", f"{LIB}:=")
    _ebuild(repo, "p1078db", "18.1", "18", f"{LIB}:=")
    _ebuild(repo, "p1078tool", "1", "0", "dev-libs/p1078db:17")
    write_repo_categories(repo)
    _installed(root, "p1078ssl", "2", "0/2")
    _installed(root, "p1078db", "17.1", "17", f"{LIB}:0/1=")
    _installed(root, "p1078db", "18.1", "18", f"{LIB}:0/2=")
    _installed(root, "p1078tool", "1", "0", "dev-libs/p1078db:17")
    (root / "var/lib/portage/world").write_text("\n".join(world) + "\n")
    return env


@pytest.mark.parametrize(
    "world",
    [
        ["dev-libs/p1078db:17", "dev-libs/p1078db:18"],
        ["dev-libs/p1078db", "dev-libs/p1078tool"],
    ],
    ids=["slot-atoms", "through-a-consumer"],
)
def test_stale_binding_rebuilds_only_its_own_slot(emerge_binary, tmp_path, world):
    """One `rR` row for slot 17, none for slot 18."""
    env = _shape(tmp_path, world)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--update", "--deep", "--newuse", "@world"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    assert [r for r in rows if "p1078db" in r] == [
        r for r in rows if "p1078db-17.1:17" in r
    ], out
    assert len(rows) == 1 and rows[0].startswith("[ebuild  rR"), out
