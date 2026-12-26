"""Backlog #1390: `Messages for package` is printed at the end of the run.

Portage 327efffc9 `_emerge/Scheduler.py` and `_emerge/post_emerge.py` keep
`mod_echo`'s messages in `_items` and dump them with `_flush_elog_mod_echo`
after all packages have merged, before the post-merge info-dir update; the
atlas scenario `g24_post` (run 0, 2026-12-26) pins both two-package blocks
after `>>> Completed (2 of 2)`. Portuale printed each package's block
inside its own merge, before the next package finished.

The opposite is disabling the echo module: a merge still prints no
`Messages for package` block.

Temporary roots and a generated repository. The oracle is the exit status
and where the summary blocks sit in the output.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario


def _write_ebuild(repo, name, version, warning):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        f'pkg_postinst() {{ ewarn "{warning}"; }}\n'
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo x > "${ED}/usr/share/${PN}/v" || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install postinst\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, "p1390a", "1", "warn for a")
    _write_ebuild(repo, "p1390b", "1", "warn for b")
    write_repo_categories(repo)
    return root, env


def test_messages_for_two_packages_print_after_both_merge(emerge_binary, tmp_path):
    _, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary,
        env,
        "--color=n",
        f"={CATEGORY}/p1390a-1",
        f"={CATEGORY}/p1390b-1",
    )
    assert rc == 0, out
    completed = out.index(">>> Completed (2 of 2)")
    first = out.index(f"Messages for package {CATEGORY}/p1390a-1")
    second = out.index(f"Messages for package {CATEGORY}/p1390b-1")
    assert completed < first < second, out
    assert "warn for a" in out[first:second], out
    assert "warn for b" in out[second:], out


def test_empty_elog_system_still_prints_no_summary(emerge_binary, tmp_path):
    """Opposite: with no echo module, a merge still prints no summary block."""
    _, env = _setup(tmp_path)
    env["PORTAGE_ELOG_SYSTEM"] = ""
    rc, out = _emerge(emerge_binary, env, "--color=n", f"={CATEGORY}/p1390a-1")
    assert rc == 0, out
    assert "Messages for package" not in out, out
