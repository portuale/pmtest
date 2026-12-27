"""Backlog #1409: `emerge --resume --keep-going` merges the rest after a failure.

Portage 327efffc9 `_emerge/Scheduler.py` reads `keep_going = "--keep-going" in
self.myopts` in `merge()` and, after a failed task, drops its dependents and
keeps merging the independent packages (atlas fixture `g26_resume2`, runs 4
and 6: `dev-libs/z-1` installs while `dev-libs/bad2-1` / `dev-libs/bad-2` fail,
exit 1). Portuale's resume path passed `keep_going: false` to both merge
loops, so it stopped at the first failure and printed
`emerge: failed packages already reported`.

Temporary roots and a generated repository. The oracle is the exit status,
the installed database and the output.
"""

import hashlib

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _scenario,
)

BAD = "p1409bad"
BAD2 = "p1409bad2"
GOOD = "p1409good"


def _failing_ebuild(repo, name):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        'src_compile() { die "boom"; }\n'
        "src_install() {\n\tdodir /usr/share/${PN}\n"
        '\techo ${PV} > "${ED}"/usr/share/${PN}/v || die\n}\n'
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=compile install\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _failing_ebuild(repo, BAD)
    _failing_ebuild(repo, BAD2)
    _ebuild(repo, GOOD, "1")
    return root, env


def test_resume_keep_going_merges_the_independent_package(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n",
        f"{CATEGORY}/{BAD}", f"{CATEGORY}/{BAD2}", f"{CATEGORY}/{GOOD}",
    )
    assert rc == 1, out
    assert not _installed(root, f"{BAD}-1"), out
    assert not _installed(root, f"{BAD2}-1"), out

    rc, out = _emerge(
        emerge_binary, env, "--resume", "--skipfirst", "--keep-going", "--color=n"
    )
    assert rc == 1, out
    assert _installed(root, f"{GOOD}-1"), out
    assert not _installed(root, f"{BAD2}-1"), out
    assert f"Failed to emerge {CATEGORY}/{BAD2}-1" in out, out
    assert "emerge: failed packages already reported" not in out, out


def test_resume_keep_going_retries_past_two_failures(emerge_binary, tmp_path):
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n",
        f"{CATEGORY}/{BAD}", f"{CATEGORY}/{BAD2}", f"{CATEGORY}/{GOOD}",
    )
    assert rc == 1, out

    rc, out = _emerge(emerge_binary, env, "--resume", "--keep-going", "--color=n")
    assert rc == 1, out
    assert _installed(root, f"{GOOD}-1"), out
    assert not _installed(root, f"{BAD}-1"), out
    assert not _installed(root, f"{BAD2}-1"), out
    assert f"Failed to emerge {CATEGORY}/{BAD}-1" in out, out
    assert f"Failed to emerge {CATEGORY}/{BAD2}-1" in out, out
    assert "emerge: failed packages already reported" not in out, out


def test_resume_without_keep_going_still_stops_at_the_first_failure(
    emerge_binary, tmp_path
):
    """Opposite: without --keep-going the resume stops at the failed row."""
    root, env = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n",
        f"{CATEGORY}/{BAD}", f"{CATEGORY}/{BAD2}", f"{CATEGORY}/{GOOD}",
    )
    assert rc == 1, out

    rc, out = _emerge(emerge_binary, env, "--resume", "--skipfirst", "--color=n")
    assert rc == 1, out
    assert not _installed(root, f"{GOOD}-1"), out
    assert f"Failed to emerge {CATEGORY}/{BAD2}-1" in out, out
