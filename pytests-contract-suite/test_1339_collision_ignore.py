"""Backlog #1339: `COLLISION_IGNORE` is ignored.

A shared `.pyc` or `/lib/modules` file makes the second package fail to
merge. Expected values come from Portage 327efffc9 (the atlas's pinned tree),
`lib/portage/dbapi/vartree.py` `dblink._collision_protect`
(`vartree.py:3985-3999` and `vartree.py:4139-4145`):

- the `COLLISION_IGNORE` value is `shlex.split()`, and each token that names
  an existing directory under the root gets `/*` appended after normalization;
- a colliding path matching any pattern with `fnmatch` is dropped from the
  collision list, *after* the own-package / protected checks, so neither
  `collision-protect` nor `protect-owned` sees it.

`cnf/make.globals:92` sets the default
`COLLISION_IGNORE="/lib/modules/* *.py[co] *\\$py.class"` (read as
`*$py.class`). The atlas scenario `g17_collide` (`default COLLISION_IGNORE,
two owners`, step 13) recorded Portage rc 0 for `=dev-libs/b-1` over
`a-1`'s `/usr/share/py/m.pyc` and `/lib/modules/6/modules.order`, while
portuale aborted with rc 1 and "NOT merged due to file collisions"; the
`COLLISION_IGNORE` case (step 0, `FEATURES=collision-protect`, pattern
`/usr/share/x/f`) recorded Portage rc 0 and portuale rc 1.

The opposite cases are an ordinary shared path outside `COLLISION_IGNORE`,
which still aborts under `collision-protect`, and a clean merge that stays
silent.

Temporary roots and a generated repository. The oracle is the exit status,
the message words, the live files and the installed database.
"""

import hashlib

import pytest

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)


def _write_ebuild(repo, name, version, body):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        f"src_install() {{\n{body}\n}}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        f"SLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _make_env(tmp_path, ebuilds, make_conf_extra=""):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    for name, version, body in ebuilds:
        _write_ebuild(repo, name, version, body)
    write_repo_categories(repo)
    if make_conf_extra:
        conf = tmp_path / "cfg/etc/portage/make.conf"
        conf.write_text(conf.read_text() + make_conf_extra)
    return root, env


def test_default_collision_ignore_allows_shared_pyc_and_modules_file(
    tmp_path, emerge_binary
):
    body = (
        'dodir /lib/modules/6 /usr/share/py\n'
        'echo "$PN" > "${ED}/lib/modules/6/modules.order"\n'
        'echo "$PN" > "${ED}/usr/share/py/m.pyc"'
    )
    root, env = _make_env(
        tmp_path,
        [("p1339a", "1", body), ("p1339b", "1", body)],
    )
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1339a-1")
    assert rc == 0, out
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1339b-1")
    assert rc == 0, out
    assert "NOT merged" not in out, out
    assert _installed(root, "p1339a-1"), out
    assert _installed(root, "p1339b-1"), out
    assert (root / "usr/share/py/m.pyc").read_text() == "p1339b\n", out
    assert (root / "lib/modules/6/modules.order").read_text() == "p1339b\n", out


def test_collision_ignore_pattern_excludes_a_collision_under_collision_protect(
    tmp_path, emerge_binary
):
    root, env = _make_env(
        tmp_path,
        [("p1339a", "1", 'dodir /usr/share/x\necho new > "${ED}/usr/share/x/f"')],
        make_conf_extra=(
            'FEATURES="${FEATURES} collision-protect"\n'
            'COLLISION_IGNORE="/usr/share/x/f"\n'
        ),
    )
    (root / "usr/share/x").mkdir(parents=True)
    (root / "usr/share/x/f").write_text("stray\n")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1339a-1")
    assert rc == 0, out
    assert "NOT merged" not in out, out
    assert "overwrite" not in out, out
    assert (root / "usr/share/x/f").read_text() == "new\n", out


def test_collision_ignore_directory_token_is_expanded_to_a_star_pattern(
    tmp_path, emerge_binary
):
    """A token naming an existing directory ignores the files below it."""
    root, env = _make_env(
        tmp_path,
        [("p1339a", "1", 'dodir /usr/share/x\necho new > "${ED}/usr/share/x/f"')],
        make_conf_extra=(
            'FEATURES="${FEATURES} collision-protect"\n'
            'COLLISION_IGNORE="/usr/share/x"\n'
        ),
    )
    (root / "usr/share/x").mkdir(parents=True)
    (root / "usr/share/x/f").write_text("stray\n")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1339a-1")
    assert rc == 0, out
    assert "NOT merged" not in out, out
    assert (root / "usr/share/x/f").read_text() == "new\n", out


@pytest.mark.parametrize("ignore", [None, "/usr/share/other/*"])
def test_a_non_ignored_collision_still_aborts_under_collision_protect(
    tmp_path, emerge_binary, ignore
):
    """Opposite: a pattern that does not match still refuses the merge."""
    extra = 'FEATURES="${FEATURES} collision-protect"\n'
    if ignore is not None:
        extra += f'COLLISION_IGNORE="{ignore}"\n'
    root, env = _make_env(
        tmp_path,
        [("p1339a", "1", 'dodir /usr/share/x\necho new > "${ED}/usr/share/x/f"')],
        make_conf_extra=extra,
    )
    (root / "usr/share/x").mkdir(parents=True)
    (root / "usr/share/x/f").write_text("stray\n")
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={CATEGORY}/p1339a-1")
    assert rc == 1, out
    assert "NOT merged due to file collisions" in out, out
    assert "/usr/share/x/f" in out, out
    assert (root / "usr/share/x/f").read_text() == "stray\n", out
    assert not _installed(root, "p1339a-1"), out
