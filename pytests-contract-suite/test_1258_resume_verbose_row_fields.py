"""Backlog #1258: `--resume --pretend --verbose` shows repo, USE and size.

Portage 3.0.84 `ResolvePlayground` and `emerge --resume --pretend --verbose`
(atlas fixture `g8_resume_repo`, run 0) renders the verbose row
`dev-libs/a-1::test_repo USE="-fromtestrepo" 0 KiB`: the repository suffix,
the USE display and the fetch-size suffix. Portuale's `resume_pretend` called
`print_entry_line` with `verbose: false` and left the entry's USE display
empty, so the row had none of the three.

Temporary roots and a generated repository. The oracle is the `--pretend`
plan text.
"""

import hashlib
import json

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _scenario,
)

NAME = "p1258a"
REPO = "t1073"


def _ebuild(repo, name, **keys):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        + "".join(f'{k}="{v}"\n' for k, v in keys.items())
        + "S=${WORKDIR}\n"
        "src_install() {\n\tdodir /usr/share/${PN}\n"
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n}\n'
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        "DEFINED_PHASES=install\n"
        f"DESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        + "".join(f"{k}={v}\n" for k, v in keys.items())
        + f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    _ebuild(tmp_path / "repo", NAME, IUSE="foo")
    mtimedb = root / "var/cache/edb/mtimedb"
    mtimedb.parent.mkdir(parents=True, exist_ok=True)
    mtimedb.write_text(
        json.dumps(
            {
                "resume": {
                    "favorites": [],
                    "mergelist": [
                        ["ebuild", f"{root}/", f"{CATEGORY}/{NAME}-1", "merge"]
                    ],
                    "myopts": {},
                }
            }
        )
    )
    return env


def test_resume_pretend_verbose_shows_repo_use_and_size(emerge_binary, tmp_path):
    env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--resume", "--pretend", "--verbose", "--color=n"
    )
    assert rc == 0, out
    row = next(line for line in out.splitlines() if f"{NAME}-1" in line)
    assert f"{CATEGORY}/{NAME}-1::{REPO}" in row, out
    assert 'USE="' in row and "-foo" in row, out
    assert "0 KiB" in row, out


def test_resume_pretend_without_verbose_has_no_repo_or_size(
    emerge_binary, tmp_path
):
    """Opposite: plain `--resume --pretend` omits the verbose-only fields."""
    env = _setup(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--resume", "--pretend", "--color=n")
    assert rc == 0, out
    row = next(line for line in out.splitlines() if f"{NAME}-1" in line)
    assert "::" not in row, out
    assert "KiB" not in row, out
