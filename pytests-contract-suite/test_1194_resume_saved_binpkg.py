"""Backlog #1194: `emerge --resume` of a binary package installs the build the
failed run had chosen.

Expected behaviour. The run saves the identity of every chosen binary package
in `mtimedb["resume"]["binpkgs"]`, in Portage's shape
(`Scheduler._save_resume_list`): `CPV`, `BUILD_ID`, `BUILD_TIME`, `MTIME`,
`SIZE`, `EROOT`. `--resume` installs exactly that build, even when a newer
build of the same version is there by then. When the saved build is gone, or
its index record no longer matches, the row is reported and treated like a
masked one: it is dropped, the rest is merged, and no other build takes its
place. Resume data without `binpkgs` still resumes (newest build).

Each scenario merges `app-misc/foo`, which needs `app-misc/gate`. The first
run fails in `gate`'s `pkg_setup`, so both rows are saved.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "app-misc"
DROPPED = "masking or unsatisfied dependencies:"


def _ebuild(repo, name, rdepend="", phases="", defined="install"):
    """`<name>-1` installing a stamp that differs between two builds."""
    text = (
        f'EAPI=8\nDESCRIPTION="{name}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'RDEPEND="{rdepend}"\n'
        "S=${WORKDIR}\n"
        "src_install() {\n"
        "\tdodir /usr/share/${PN}\n"
        '\techo "${EPOCHREALTIME}" > "${ED}"/usr/share/${PN}/stamp || die\n'
        "}\n"
        f"{phases}"
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / f"{name}-1").write_text(
        f"DEFINED_PHASES={defined}\nDESCRIPTION={name}\nEAPI=8\nKEYWORDS=amd64\n"
        f"RDEPEND={rdepend}\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


class Scenario:
    def __init__(self, emerge_binary, tmp_path):
        self.emerge = emerge_binary
        self.tmp = tmp_path
        repo = tmp_path / "repo"
        cfg = tmp_path / "cfg"
        self.root = tmp_path / "root"
        self.pkgdir = tmp_path / "pkgdir"
        self.gate = tmp_path / "gate-open"
        (cfg / "etc/portage").mkdir(parents=True)
        (repo / "profiles/default").mkdir(parents=True)
        (repo / "metadata").mkdir()
        (repo / "profiles/repo_name").write_text("t1194\n")
        (repo / "profiles/default/make.defaults").write_text(
            'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
        )
        (repo / "profiles/default/eapi").write_text("8\n")
        (repo / "metadata/layout.conf").write_text(
            "masters =\nthin-manifests = true\n"
        )
        (cfg / "etc/portage/repos.conf").write_text(
            f"[DEFAULT]\nmain-repo = t1194\n\n[t1194]\nlocation = {repo}\n"
        )
        (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
        (cfg / "etc/portage/make.conf").write_text(
            f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
            'FEATURES="-news binpkg-multi-instance -network-sandbox -ipc-sandbox '
            '-pid-sandbox -usersandbox -userpriv -sandbox"\n'
            'PORTAGE_COMPRESS=""\n'
        )
        for name in ("pt", "dist", "pkgdir"):
            (tmp_path / name).mkdir()
        _ebuild(
            repo,
            "gate",
            phases=f'pkg_setup() {{ [[ -e "{self.gate}" ]] || die "gate"; }}\n',
            defined="install setup",
        )
        _ebuild(repo, "foo", f"{CATEGORY}/gate")
        write_repo_categories(repo)
        (self.root / "var/lib/portage").mkdir(parents=True)
        (self.root / "var/lib/portage/world").write_text("")
        env = dict(os.environ)
        env["PORTAGE_CONFIGROOT"] = str(cfg)
        env["ROOT"] = str(self.root)
        env["PORTAGE_RUNNING_ROOT"] = str(self.root)
        env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
        env["DISTDIR"] = str(tmp_path / "dist")
        env["PKGDIR"] = str(self.pkgdir)
        env["NOCOLOR"] = "yes"
        env.pop("EMERGE_DEFAULT_OPTS", None)
        env.pop("PORTAGE_BINHOST", None)
        self.env = env

    def run(self, *args):
        run = subprocess.run(
            [str(self.emerge), *args],
            capture_output=True,
            text=True,
            check=False,
            env=self.env,
            stdin=subprocess.DEVNULL,
        )
        return run.returncode, run.stdout + run.stderr

    def build(self, name):
        rc, out = self.run("--nodeps", "--buildpkgonly", f"={CATEGORY}/{name}-1")
        assert rc == 0, out

    def binpkg(self, build_id):
        return self.pkgdir / CATEGORY / "foo" / f"foo-1-{build_id}.gpkg.tar"

    def mtimedb(self):
        return self.root / "var/cache/edb/mtimedb"

    def resume_data(self):
        return json.loads(self.mtimedb().read_text())["resume"]

    def failed_run(self, *extra):
        """Merge the binaries; `gate` fails, so both rows are saved."""
        rc, out = self.run("--usepkgonly", "--oneshot", *extra, f"{CATEGORY}/foo")
        assert rc != 0, out
        self.gate.write_text("")

    def installed(self, name):
        return (self.root / "var/db/pkg" / CATEGORY / f"{name}-1").is_dir()

    def installed_build_id(self):
        return (self.root / f"var/db/pkg/{CATEGORY}/foo-1/BUILD_ID").read_text().strip()

    def stamp(self):
        return (self.root / "usr/share/foo/stamp").read_text()


@pytest.fixture
def scenario(emerge_binary, tmp_path):
    s = Scenario(emerge_binary, tmp_path)
    s.gate.write_text("")
    s.build("gate")
    s.build("foo")
    s.gate.unlink()
    return s


def _build_second(s):
    # A build of its own saves a resume list; put the failed run's back.
    saved = s.mtimedb().read_bytes()
    s.build("foo")
    s.mtimedb().write_bytes(saved)
    assert s.binpkg(2).is_file()


def test_resume_data_names_the_chosen_build(scenario):
    s = scenario
    s.failed_run()
    record = [
        r for r in s.resume_data()["binpkgs"] if r["CPV"] == f"{CATEGORY}/foo-1"
    ]
    assert len(record) == 1, s.resume_data()
    (record,) = record
    assert set(record) == {"CPV", "BUILD_ID", "BUILD_TIME", "MTIME", "SIZE", "EROOT"}
    assert record["BUILD_ID"] == 1
    assert record["SIZE"] == s.binpkg(1).stat().st_size
    assert record["MTIME"] == int(s.binpkg(1).stat().st_mtime)
    assert record["EROOT"] == s.resume_data()["mergelist"][0][1]


def test_resume_installs_the_saved_build_not_the_newest(scenario):
    s = scenario
    s.failed_run()
    _build_second(s)

    rc, out = s.run("--resume")

    assert rc == 0, out
    assert s.installed("foo"), out
    assert s.installed_build_id() == "1", out


@pytest.mark.parametrize("change", ["gone", "changed"])
def test_resume_never_substitutes_another_build(scenario, change):
    s = scenario
    s.failed_run()
    _build_second(s)
    if change == "gone":
        s.binpkg(1).unlink()
    else:
        # The index now records something else under the saved build's number.
        index = s.pkgdir / "Packages"
        stanzas = index.read_text().split("\n\n")
        stanzas = [
            re.sub(r"(?m)^MTIME: .*$", "MTIME: 1", stanza)
            if "BUILD_ID: 1\n" in stanza and "foo-1" in stanza
            else stanza
            for stanza in stanzas
        ]
        index.write_text("\n\n".join(stanzas))

    rc, plan = s.run("--resume", "--pretend")
    assert rc == 0, plan
    rc, out = s.run("--resume")

    assert rc == 0, out
    for text in (plan, out):
        assert DROPPED in text, text
        assert f"{CATEGORY}/foo-1: the saved binary package (BUILD_ID 1)" in text, text
    assert s.installed("gate"), out
    assert not s.installed("foo"), out


def test_resume_data_without_binpkgs_takes_the_newest_build(scenario):
    s = scenario
    s.failed_run()
    _build_second(s)
    data = json.loads(s.mtimedb().read_text())
    del data["resume"]["binpkgs"]
    s.mtimedb().write_text(json.dumps(data, indent="\t", sort_keys=True))

    rc, out = s.run("--resume")

    assert rc == 0, out
    assert s.installed_build_id() == "2", out


def test_a_resume_that_fails_again_keeps_the_saved_build(scenario):
    s = scenario
    s.failed_run()
    _build_second(s)
    s.gate.unlink()
    rc, out = s.run("--resume")
    assert rc != 0, out
    s.gate.write_text("")

    rc, out = s.run("--resume")

    assert rc == 0, out
    assert s.installed_build_id() == "1", out


def test_resume_installs_the_saved_binhost_build(scenario):
    s = scenario
    binhost = s.tmp / "binhost"
    shutil.copytree(s.pkgdir, binhost)
    s.pkgdir = s.tmp / "client-pkgdir"
    s.pkgdir.mkdir()
    s.env["PKGDIR"] = str(s.pkgdir)
    (s.tmp / "cfg/etc/portage/binrepos.conf").write_text(
        f"[b]\nsync-uri = file://{binhost}\nlocation = {s.tmp / 'fetched'}\n"
        "verify-signature = false\n"
    )
    s.failed_run("--getbinpkg")
    assert s.resume_data()["binpkgs"], s.resume_data()

    # The binhost gains a newer build of the same version.
    client = s.env
    s.env = dict(client, PKGDIR=str(binhost))
    saved = s.mtimedb().read_bytes()
    s.build("foo")
    s.mtimedb().write_bytes(saved)
    s.env = client
    assert len(list((binhost / CATEGORY / "foo").iterdir())) == 2

    rc, out = s.run("--resume", "--getbinpkg")

    assert rc == 0, out
    assert s.installed_build_id() == "1", out
