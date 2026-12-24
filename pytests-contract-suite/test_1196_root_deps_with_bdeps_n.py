"""Backlog #1196: `--root-deps` does not bring in a binary's build
dependencies when the build dependencies are off.

Expected behaviour. With `ROOT` the running root, a binary package's `DEPEND`
and `BDEPEND` stay out of the plan under `--with-bdeps=n`, and also when bdeps
is off because `--usepkg` or `--usepkgonly` is given. Its `IDEPEND` is still
taken. `--with-bdeps=y` brings the build dependencies in.
"""

import hashlib
import subprocess

import pytest
from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _ebuild, _scenario


@pytest.fixture
def scenario(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    repo = tmp_path / "repo"
    for name in ("p1196dtool", "p1196btool", "p1196itool"):
        _ebuild(repo, name, "1")
    _ebuild(repo, "p1196x", "1")
    deps = {
        "DEPEND": f"{CATEGORY}/p1196dtool",
        "BDEPEND": f"{CATEGORY}/p1196btool",
        "IDEPEND": f"{CATEGORY}/p1196itool",
    }
    ebuild = repo / CATEGORY / "p1196x/p1196x-1.ebuild"
    ebuild.write_text(
        ebuild.read_text() + "".join(f'{k}="{v}"\n' for k, v in deps.items())
    )
    cache = repo / "metadata/md5-cache" / CATEGORY / "p1196x-1"
    lines = [
        line for line in cache.read_text().splitlines()
        if not line.startswith("_md5_=")
    ]
    lines += [f"{k}={v}" for k, v in deps.items()]
    lines.append(f"_md5_={hashlib.md5(ebuild.read_bytes()).hexdigest()}")
    cache.write_text("\n".join(lines) + "\n")
    write_repo_categories(repo)

    def run(*args):
        result = subprocess.run(
            [str(emerge_binary), *args],
            capture_output=True,
            text=True,
            check=False,
            env=env,
            stdin=subprocess.DEVNULL,
        )
        return result.returncode, result.stdout + result.stderr

    # `-K` needs a binary of the `IDEPEND` too.
    for name in ("p1196itool", "p1196x"):
        rc, out = run("--nodeps", "--buildpkgonly", f"={CATEGORY}/{name}-1")
        assert rc == 0, out
    return run


def _planned(run, *args):
    rc, out = run("--pretend", *args, f"{CATEGORY}/p1196x")
    assert rc == 0, out
    return sorted(
        line.split("] ", 1)[1].split()[0].split("/")[1].split("-")[0]
        for line in out.splitlines()
        if line.startswith(("[ebuild", "[binary"))
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["walk", "pubgrub"])
@pytest.mark.parametrize(
    "options",
    [
        ["--usepkg", "--with-bdeps=n"],
        ["--usepkg"],
        ["--usepkgonly"],
        ["--usepkgonly", "--with-bdeps=n"],
    ],
    ids=" ".join,
)
def test_root_deps_leaves_a_binarys_build_deps_out(scenario, solver, options):
    expected = _planned(scenario, *solver, *options)
    assert "p1196dtool" not in expected and "p1196btool" not in expected, expected

    assert _planned(scenario, *solver, *options, "--root-deps") == expected


def test_root_deps_with_bdeps_y_keeps_them(scenario):
    planned = _planned(scenario, "--usepkg", "--with-bdeps=y", "--root-deps")
    assert planned == ["p1196btool", "p1196dtool", "p1196itool", "p1196x"]
