"""Backlog #1433: the resume list keeps `--jobs`, `--keep-going`, `--buildpkg`.

Portage 327efffc9 `_emerge/Scheduler.py::_save_resume_list` stores the whole
`myopts` mapping in `mtimedb["resume"]["myopts"]` (atlas fixture
`g26_resume2`: `{'--jobs': 3, ...}`, `{'--buildpkg': True, ...}`); on
`--resume`, `_emerge/actions.py` seeds `myopts` from it and lets the current
command line override. `g26_resume3` resumes a saved `--jobs=3` list without
`-j` and the scheduler prints `>>> Jobs:` and runs the builds in parallel.
Portuale wrote only its small `ResumeOpts` subset and ran the resume serial.

Temporary roots and a generated repository. The oracle is the saved
`mtimedb`, the installed database, the binpkg directory and the output.
"""

import hashlib
import json

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _ebuild,
    _emerge,
    _installed,
    _scenario,
)

BAD = "p1433bad"
BAD2 = "p1433bad2"
GOOD = "p1433good"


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


def _fix_ebuild(repo, name):
    ebuild = repo / CATEGORY / name / f"{name}-1.ebuild"
    text = ebuild.read_text().replace('die "boom"', "true")
    ebuild.write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY / f"{name}-1"
    lines = [
        line for line in cache.read_text().splitlines()
        if not line.startswith("_md5_=")
    ]
    lines.append(f"_md5_={hashlib.md5(text.encode()).hexdigest()}")
    cache.write_text("\n".join(lines) + "\n")


def _saved_opts(root):
    data = json.loads((root / "var/cache/edb/mtimedb").read_text())
    return data["resume"]["myopts"]


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _failing_ebuild(repo, BAD)
    _failing_ebuild(repo, BAD2)
    _ebuild(repo, GOOD, "1")
    return root, env, repo


def test_saved_jobs_resumes_in_parallel(emerge_binary, tmp_path):
    root, env, repo = _setup(tmp_path)
    other = "p1433good2"
    _ebuild(repo, GOOD, "1", f"{CATEGORY}/{BAD}")
    _ebuild(repo, other, "1", f"{CATEGORY}/{BAD}")
    rc, out = _emerge(
        emerge_binary, env, "--color=n", "--jobs=3",
        f"{CATEGORY}/{GOOD}", f"{CATEGORY}/{other}",
    )
    assert rc == 1, out
    assert _saved_opts(root).get("--jobs") == 3, _saved_opts(root)
    assert not _installed(root, f"{GOOD}-1"), out
    assert not _installed(root, f"{other}-1"), out
    _fix_ebuild(repo, BAD)

    rc, out = _emerge(emerge_binary, env, "--resume", "--color=n")
    assert rc == 0, out
    assert ">>> Jobs:" in out, out
    assert _installed(root, f"{BAD}-1"), out
    assert _installed(root, f"{GOOD}-1"), out
    assert _installed(root, f"{other}-1"), out


def test_cli_jobs_one_overrides_the_saved_jobs(emerge_binary, tmp_path):
    """Portage `actions.py`: the current command line overrides the saved
    myopts, so an explicit `--jobs=1` resumes serial."""
    root, env, repo = _setup(tmp_path)
    other = "p1433good2"
    _ebuild(repo, GOOD, "1", f"{CATEGORY}/{BAD}")
    _ebuild(repo, other, "1", f"{CATEGORY}/{BAD}")
    rc, out = _emerge(
        emerge_binary, env, "--color=n", "--jobs=3",
        f"{CATEGORY}/{GOOD}", f"{CATEGORY}/{other}",
    )
    assert rc == 1, out
    assert _saved_opts(root).get("--jobs") == 3, _saved_opts(root)
    _fix_ebuild(repo, BAD)

    rc, out = _emerge(
        emerge_binary, env, "--resume", "--jobs=1", "--color=n"
    )
    assert rc == 0, out
    assert ">>> Jobs:" not in out, out
    assert _installed(root, f"{GOOD}-1"), out
    assert _installed(root, f"{other}-1"), out


def test_saved_keep_going_is_recorded_and_used(emerge_binary, tmp_path):
    root, env, _ = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n", "--keep-going", f"{CATEGORY}/{BAD}"
    )
    assert rc == 1, out
    assert _saved_opts(root).get("--keep-going") is True, _saved_opts(root)

    # A resume without the CLI flag still keeps going from the saved option.
    mtimedb = root / "var/cache/edb/mtimedb"
    data = json.loads(mtimedb.read_text())
    data["resume"]["mergelist"] = [
        ["ebuild", f"{root}/", f"{CATEGORY}/{BAD2}-1", "merge"],
        ["ebuild", f"{root}/", f"{CATEGORY}/{GOOD}-1", "merge"],
    ]
    data["resume"]["myopts"] = {"--keep-going": True}
    mtimedb.write_text(json.dumps(data))
    rc, out = _emerge(emerge_binary, env, "--resume", "--color=n")
    assert rc == 1, out
    assert _installed(root, f"{GOOD}-1"), out
    assert not _installed(root, f"{BAD2}-1"), out


def test_saved_buildpkg_builds_the_resumed_binpkg(emerge_binary, tmp_path):
    root, env, _ = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n", "--buildpkg",
        f"{CATEGORY}/{BAD}", f"{CATEGORY}/{GOOD}",
    )
    assert rc == 1, out
    assert _saved_opts(root).get("--buildpkg") is True, _saved_opts(root)

    rc, out = _emerge(emerge_binary, env, "--resume", "--skipfirst", "--color=n")
    assert rc == 0, out
    assert _installed(root, f"{GOOD}-1"), out
    assert list((tmp_path / "pkgdir").rglob(f"{GOOD}-1.*")), out


def test_plain_failure_saves_no_options_and_resumes_serial(
    emerge_binary, tmp_path
):
    """Opposite: a plain run saves an empty myopts and resumes serial."""
    root, env, _ = _setup(tmp_path)
    rc, out = _emerge(
        emerge_binary, env, "--color=n",
        f"{CATEGORY}/{BAD}", f"{CATEGORY}/{GOOD}",
    )
    assert rc == 1, out
    assert _saved_opts(root) == {}, _saved_opts(root)

    rc, out = _emerge(emerge_binary, env, "--resume", "--skipfirst", "--color=n")
    assert rc == 0, out
    assert ">>> Jobs:" not in out, out
    assert _installed(root, f"{GOOD}-1"), out
