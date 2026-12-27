"""An upgrade that changes USE or a sub-slot does not break a world dependency.

With `--complete-graph-if-new-ver=n`, an installed `a` needs `<b-2`. Upgrading
`b` to `b-2` with a USE change or a sub-slot move still enters complete mode
through the USE-change and slot-change triggers, so the installed consumer
holds the upgrade back: Portage 3.0.84 keeps `b-1` and reports the skipped
update (fixture `g7_completeauto`, runs 1 and 3, 2026-12-24).
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, name, slot="0", rdepend="", iuse=""):
    package, version = name.rsplit("-", 1)
    lines = [
        "EAPI=8",
        f'DESCRIPTION="{package}"',
        f'SLOT="{slot}"',
        'KEYWORDS="amd64"',
    ]
    if iuse:
        lines.append(f'IUSE="{iuse}"')
    if rdepend:
        lines.append(f'RDEPEND="{rdepend}"')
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
        f"SLOT={slot}",
    ]
    if iuse:
        fields.append(f"IUSE={iuse}")
    if rdepend:
        fields.append(f"RDEPEND={rdepend}")
    fields.append("_md5_=" + hashlib.md5(text.encode()).hexdigest())
    (cache / name).write_text("\n".join(fields) + "\n")


def _installed(root, name, slot="0", rdepend="", iuse="", use=""):
    vdb = root / "var/db/pkg/dev-libs" / name
    vdb.mkdir(parents=True)
    for key, value in (
        ("CATEGORY", "dev-libs"),
        ("PF", name),
        ("SLOT", slot),
        ("EAPI", "8"),
        ("KEYWORDS", "amd64"),
        ("IUSE", iuse),
        ("USE", use),
        ("RDEPEND", rdepend),
        ("repository", "t1233"),
    ):
        (vdb / key).write_text(value + "\n")


@pytest.fixture
def make_env(tmp_path):
    def build(kind):
        repo = tmp_path / f"repo-{kind}"
        cfg = tmp_path / f"cfg-{kind}"
        root = tmp_path / f"root-{kind}"
        (cfg / "etc/portage").mkdir(parents=True)
        (repo / "profiles/default").mkdir(parents=True)
        (repo / "metadata").mkdir()
        (repo / "profiles/repo_name").write_text("t1233\n")
        (repo / "profiles/categories").write_text("dev-libs\n")
        (repo / "profiles/default/make.defaults").write_text(
            'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
        )
        (repo / "profiles/default/eapi").write_text("8\n")
        (repo / "metadata/layout.conf").write_text(
            "masters =\nthin-manifests = true\n"
        )
        (cfg / "etc/portage/repos.conf").write_text(
            f"[DEFAULT]\nmain-repo = t1233\n\n[t1233]\nlocation = {repo}\n"
        )
        (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
        dep = "<dev-libs/b-2"
        _ebuild(repo, "a-1", rdepend=dep)
        if kind == "use":
            _ebuild(repo, "b-1")
            _ebuild(repo, "b-2", iuse="x")
            _installed(root, "b-1")
        else:
            _ebuild(repo, "b-1", slot="0/1")
            _ebuild(repo, "b-2", slot="0/2")
            _installed(root, "b-1", slot="0/1")
        _installed(root, "a-1", rdepend=dep)
        world = root / "var/lib/portage"
        world.mkdir(parents=True)
        (world / "world").write_text("dev-libs/a\n")
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = str(cfg)
        env["ROOT"] = str(root)
        env["PORTAGE_RUNNING_ROOT"] = str(root)
        return env

    return build


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize("kind", ["use", "subslot"])
def test_the_new_version_is_held_back(emerge_binary, make_env, kind, solver):
    env = make_env(kind)
    result = subprocess.run(
        [
            emerge_binary,
            "-p",
            "--complete-graph-if-new-ver=n",
            *solver,
            "dev-libs/b",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    rows = [line for line in result.stdout.splitlines() if line.startswith("[")]
    assert not any("dev-libs/b-2" in line for line in rows), out
    assert "<dev-libs/b-2" in out, out
    assert "dev-libs/a-1" in out, out


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_all_three_switches_off_let_the_upgrade_through(emerge_binary, make_env, solver):
    env = make_env("use")
    result = subprocess.run(
        [
            emerge_binary,
            "-p",
            "--complete-graph-if-new-ver=n",
            "--complete-graph-if-new-use=n",
            "--rebuild-if-new-slot=n",
            *solver,
            "dev-libs/b",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    out = result.stdout + result.stderr
    assert result.returncode == 0, out
    rows = [line for line in result.stdout.splitlines() if line.startswith("[")]
    assert any("dev-libs/b-2" in line for line in rows), out
