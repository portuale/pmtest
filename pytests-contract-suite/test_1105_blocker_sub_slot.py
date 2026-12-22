"""Backlog #1105: a blocker with a sub-slot matches only that sub-slot.

`p1105a` carries `!dev-libs/p1105b:0/0`. A `p1105b` whose `SLOT` is `0/1` is
outside the atom, so merging both files no blocker; one whose `SLOT` is `0/0`
is inside it.

Oracle: PMS, slot dependencies (`slot/subslot` in an atom must equal the
package's), and Portage 3.0.84, which plans `dev-ml/findlib` (`0/1`) beside
`dev-lang/ocaml-5.5.1` (`!dev-ml/findlib:0/0`) with no blocker row.
"""

import hashlib

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _scenario,
)


def _set_slot(repo, name, slot):
    ebuild = repo / CATEGORY / name / f"{name}-1.ebuild"
    ebuild.write_text(ebuild.read_text().replace('SLOT="0"', f'SLOT="{slot}"'))
    cache = repo / "metadata/md5-cache" / CATEGORY / f"{name}-1"
    text = cache.read_text().replace("SLOT=0\n", f"SLOT={slot}\n")
    lines = [line for line in text.splitlines() if not line.startswith("_md5_=")]
    lines.append(f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}")
    cache.write_text("\n".join(lines) + "\n")


@pytest.mark.parametrize(("slot", "blocked"), [("0/1", False), ("0/0", True)])
def test_a_sub_slot_blocker_matches_only_its_sub_slot(
    emerge_binary, tmp_path, slot, blocked
):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _ebuild(repo, "p1105a", "1", f"!{CATEGORY}/p1105b:0/0")
    _ebuild(repo, "p1105b", "1")
    _set_slot(repo, "p1105b", slot)
    write_repo_categories(repo)
    rc, out = _emerge(
        emerge_binary, env, "-p", f"{CATEGORY}/p1105a", f"{CATEGORY}/p1105b"
    )
    assert ("[blocks " in out) is blocked, out
