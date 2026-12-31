"""A metadata run leaves no build directory behind.

An ebuild without an md5-cache entry has its `depend` phase run just to be
read. portuale made the package's build directory for that and never removed
it, so `emerge -p` alone filled `PORTAGE_TMPDIR`. Portage's `doebuild` returns
for `depend` before `prepare_build_dirs`.

Temporary roots and a generated repository.
"""

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import _emerge, _scenario
from test_1380_depend_failure_is_reported import _write


def test_pretend_leaves_no_build_directory(emerge_binary, tmp_path):
    _, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write(repo, "nocache", "1", cache=False)
    write_repo_categories(repo)
    tmpdir = tmp_path / "portage-tmpdir"
    tmpdir.mkdir()
    # The depcache too: a warm one answers without any phase run.
    env = {
        **env,
        "PORTAGE_TMPDIR": str(tmpdir),
        "PORTAGE_DEPCACHEDIR": str(tmp_path / "depcache"),
    }

    rc, out = _emerge(emerge_binary, env, "-p", "dev-libs/nocache", "--color=n")

    assert rc == 0, out
    assert "dev-libs/nocache-1" in out, out
    assert not list(tmpdir.glob("portage/*/*")), list(tmpdir.rglob("*"))
