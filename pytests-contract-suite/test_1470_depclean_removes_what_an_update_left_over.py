"""Backlog #1470: a package that only a replaced package needed is named by the
update, and the next `--depclean` removes it.

The shape is the real `@world` update behind #1068: `kde-plasma/kwin-x11` was
needed only by the old `plasma-meta`, and its pinned library moved on. Such a
package does not hold the update (owner decision, 2026-12-28), so its broken
dependency must not hold the clean-up either. Expected values: charter
property 1, the system ends consistent.
"""

import shutil
import subprocess

import pytest

from test_1068_replaced_holder_not_rebuilt import CATEGORY, _installed, _scenario

LEFT_OVER = "p1068old-1"


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), *args], capture_output=True, text=True, check=False, env=env
    )
    return run.returncode, run.stdout + run.stderr


def _after_the_update(tmp_path, ebuild_left):
    """The system the update leaves: everything is new except `p1068old-1`,
    whose `=p1068lib-1*` nothing satisfies any more."""
    env = _scenario(tmp_path)
    vdb = tmp_path / "root/var/db/pkg" / CATEGORY
    shutil.rmtree(vdb)
    _installed(tmp_path / "root", "p1068qt", "2", "0/2")
    _installed(tmp_path / "root", "p1068lib", "2", "0")
    _installed(tmp_path / "root", "p1068meta", "2", "0", f"{CATEGORY}/p1068qt {CATEGORY}/p1068lib")
    _installed(
        tmp_path / "root", "p1068old", "1", "0", f"{CATEGORY}/p1068qt:0/1= ={CATEGORY}/p1068lib-1*"
    )
    if not ebuild_left:
        shutil.rmtree(tmp_path / "repo" / CATEGORY / "p1068old")
        (tmp_path / "repo/metadata/md5-cache" / CATEGORY / LEFT_OVER).unlink()
    return env, vdb


@pytest.mark.parametrize("ebuild_left", [True, False], ids=["in-tree", "gone-from-tree"])
def test_depclean_removes_the_left_over_package(emerge_binary, tmp_path, ebuild_left):
    env, vdb = _after_the_update(tmp_path, ebuild_left)
    rc, out = _emerge(emerge_binary, env, "--depclean")
    assert rc == 0, out
    assert sorted(p.name for p in vdb.iterdir()) == ["p1068lib-2", "p1068meta-2", "p1068qt-2"], out


def test_the_update_names_the_package_and_the_way_to_remove_it(emerge_binary, tmp_path):
    env = _scenario(tmp_path)
    old = tmp_path / "root/var/db/pkg" / CATEGORY / LEFT_OVER
    (old / "RDEPEND").write_text(f"{CATEGORY}/p1068qt:0/1= ={CATEGORY}/p1068lib-1*\n")
    rc, out = _emerge(emerge_binary, env, "-puD", "@world")
    assert rc == 0, out
    assert f"{CATEGORY}/{LEFT_OVER}: its dependency" in out, out
    assert "emerge --depclean" in out, out
