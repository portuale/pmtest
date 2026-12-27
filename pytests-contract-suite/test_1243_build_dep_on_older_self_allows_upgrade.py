"""A build-time dependency on an older version of itself does not stop `-uD`.

`a-1` is installed and `a-2` has `DEPEND="<dev-libs/a-2"`. The build-time
dependency is met by `a-1` before `a-2` is built, so `-uD dev-libs/a` upgrades
to `a-2`. The `RDEPEND` and `PDEPEND` shapes are not defects: there the merged
package would need the replaced version after the merge, so holding `a-1` is
correct. Expected values from charter property 2 (build dependencies are
present before the package that needs them; runtime and post-merge
dependencies must hold after the plan) and Portage 3.0.84 (fixture
`g7_selfdep`, DEPEND run 3, 2026-12-24).
"""

import hashlib
import os
import re
import subprocess

import pytest

_ROW = re.compile(r"^\[(?:ebuild|binary)[^\]]*\]\s+(\S+)", re.M)


def _ebuild(repo, name, depend_key=None):
    package, version = name.rsplit("-", 1)
    lines = [
        "EAPI=8",
        f'DESCRIPTION="{package}"',
        'SLOT="0"',
        'KEYWORDS="amd64"',
    ]
    if depend_key:
        lines.append(f'{depend_key}="<dev-libs/a-2"')
    text = "\n".join(lines) + "\n"
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    fields = [
        "DEFINED_PHASES=-",
        f"DESCRIPTION={package}",
        "EAPI=8",
        "KEYWORDS=amd64",
        "SLOT=0",
    ]
    if depend_key:
        fields.append(f"{depend_key}=<dev-libs/a-2")
    fields.append("_md5_=" + hashlib.md5(text.encode()).hexdigest())
    (cache / name).write_text("\n".join(fields) + "\n")


def _installed(root, name):
    vdb = root / "var/db/pkg/dev-libs" / name
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", "dev-libs"),
        ("PF", name),
        ("SLOT", "0"),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("IUSE", ""),
        ("USE", ""),
        ("repository", "t1243"),
    ):
        (vdb / key).write_text(value + "\n")


def _env(tmp_path, depend_key):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1243\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1243\n\n[t1243]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    _ebuild(repo, "a-1")
    _ebuild(repo, "a-2", depend_key=depend_key)
    _installed(root, "a-1")
    world = root / "var/lib/portage"
    world.mkdir(parents=True)
    (world / "world").write_text("dev-libs/a\n")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    return env


def _rows(result):
    return [cpv.split("::")[0] for cpv in _ROW.findall(result.stdout)]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_a_build_dependency_on_older_self_upgrades(emerge_binary, tmp_path, solver):
    env = _env(tmp_path, "DEPEND")
    result = subprocess.run(
        [emerge_binary, "-p", "-uD", *solver, "dev-libs/a"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert _rows(result) == ["dev-libs/a-2"], out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize("key", ["RDEPEND", "PDEPEND"])
def test_a_runtime_or_post_dependency_on_older_self_holds(
    emerge_binary, tmp_path, key, solver
):
    env = _env(tmp_path, key)
    result = subprocess.run(
        [emerge_binary, "-p", "-uD", *solver, "dev-libs/a"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    assert _rows(result) == [], out
