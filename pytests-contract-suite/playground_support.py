"""Describe repositories, binaries and an installed system as dicts, then run
`emerge --pretend` on them.

    world = Playground(
        tmp_path, emerge_binary,
        ebuilds={"dev-libs/a-1": {"IUSE": "f"}, "dev-libs/a-1::overlay": {}},
        installed={"dev-libs/a-1": {}},
        world=["dev-libs/a"],
        profile={"package.use.mask": "dev-libs/a f"},
    )
    assert world.plan("--update", "@world") == ["[ebuild] dev-libs/a-1"]

A package's dict holds ebuild variables (`SLOT`, `RDEPEND`, `IUSE`, ...). The
main repository is `test`; `::name` puts an ebuild in an overlay.
"""

import hashlib
import os
import re
import subprocess

import pytest
from conftest import write_repo_categories

#: Runs a test once with each solver; the test passes `*solver` to emerge.
both_solvers = pytest.mark.parametrize(
    "solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"]
)

MAIN = "test"
_DEFAULTS = {"EAPI": "8", "SLOT": "0", "KEYWORDS": "amd64"}


def _split(cpv):
    """`cat/pkg-1::repo` as category, package, `pkg-1`, repository."""
    cpv, _, repo = cpv.partition("::")
    category, pf = cpv.split("/")
    package = re.fullmatch(r"(.+?)-\d[^-]*(-r\d+)?", pf).group(1)
    return category, package, pf, repo or MAIN


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


class Playground:
    def __init__(
        self,
        tmp_path,
        emerge,
        *,
        ebuilds,
        installed=None,
        binaries=None,
        world=(),
        profile=None,
        config=None,
        host=None,
    ):
        """`host`: what the running root has, when it is not the target root."""
        self.emerge = str(emerge)
        self.base = tmp_path
        self.root = tmp_path / "root"
        self.config_dir = tmp_path / "cfg/etc/portage"
        self.pkgdir = tmp_path / "pkgdir"
        self._write_repositories(ebuilds)
        self._write_config(profile or {}, config or {})
        _write(self.root / "var/lib/portage/world", "".join(f"{a}\n" for a in world))
        for number, (cpv, metadata) in enumerate((installed or {}).items(), 1):
            self._install(self.root, cpv, metadata, number)
        self.host = self.root if host is None else tmp_path / "host"
        for number, (cpv, metadata) in enumerate((host or {}).items(), 1):
            self._install(self.host, cpv, metadata, number)
        (self.host / "var/db/pkg").mkdir(parents=True, exist_ok=True)
        self._write_binaries(binaries or {})
        self.env = dict(
            os.environ,
            PORTAGE_CONFIGROOT=str(tmp_path / "cfg"),
            ROOT=str(self.root),
            PORTAGE_RUNNING_ROOT=str(self.host),
            NOCOLOR="yes",
        )
        for name in ("EMERGE_DEFAULT_OPTS", "PORTAGE_BINHOST", "FEATURES", "USE"):
            self.env.pop(name, None)

    def repo(self, name=MAIN):
        return self.base / "repos" / name

    def _write_repositories(self, ebuilds):
        names = dict.fromkeys([MAIN, *(_split(cpv)[3] for cpv in ebuilds)])
        for name in names:
            _write(self.repo(name) / "profiles/repo_name", f"{name}\n")
            masters = "" if name == MAIN else MAIN
            _write(
                self.repo(name) / "metadata/layout.conf",
                f"masters = {masters}\nthin-manifests = true\n",
            )
        for cpv, metadata in ebuilds.items():
            self._write_ebuild(cpv, _DEFAULTS | metadata)
        for name in names:
            write_repo_categories(self.repo(name))
        sections = "".join(f"[{n}]\nlocation = {self.repo(n)}\n" for n in names)
        _write(
            self.config_dir / "repos.conf", f"[DEFAULT]\nmain-repo = {MAIN}\n{sections}"
        )

    def _write_ebuild(self, cpv, metadata):
        """`functions` holds the phase functions, for a test that merges."""
        category, package, pf, repo = _split(cpv)
        functions = metadata.pop("functions", "")
        text = f'EAPI={metadata["EAPI"]}\nDESCRIPTION="{pf}"\n' + "".join(
            f'{key}="{value}"\n' for key, value in metadata.items() if key != "EAPI"
        )
        text += functions
        _write(self.repo(repo) / category / package / f"{pf}.ebuild", text)
        cache = {"DEFINED_PHASES": "-", "DESCRIPTION": pf, **metadata}
        cache["_md5_"] = hashlib.md5(text.encode()).hexdigest()
        _write(
            self.repo(repo) / "metadata/md5-cache" / category / pf,
            "".join(f"{key}={value}\n" for key, value in cache.items()),
        )

    def _write_config(self, profile, config):
        directory = self.repo() / "profiles/default"
        profile = {
            "eapi": "8",
            "make.defaults": 'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"',
        } | profile
        for name, text in profile.items():
            _write(directory / name, f"{text}\n")
        (self.config_dir / "make.profile").symlink_to(directory)
        config = dict(config)
        make_conf = (
            f'PKGDIR="{self.pkgdir}"\nDISTDIR="{self.base / "distfiles"}"\n'
            f'PORTAGE_TMPDIR="{self.base / "build"}"\n'
        )
        _write(self.config_dir / "make.conf", make_conf + config.pop("make.conf", ""))
        for name, text in config.items():
            _write(self.config_dir / name, f"{text}\n")

    def _install(self, root, cpv, metadata, counter):
        category, _, pf, repo = _split(cpv)
        values = {
            **_DEFAULTS,
            "CATEGORY": category,
            "PF": pf,
            "repository": repo,
            "COUNTER": counter,
            "BUILD_TIME": counter,
            "IUSE": "",
            "USE": "",
            **metadata,
        }
        for key, value in values.items():
            _write(root / "var/db/pkg" / category / pf / key, f"{value}\n")

    def _write_binaries(self, binaries):
        stanzas = [f"PACKAGES: {len(binaries)}\nTIMESTAMP: 1\nVERSION: 0\n"]
        for cpv, metadata in binaries.items():
            category, _, pf, repo = _split(cpv)
            values = {
                "CPV": f"{category}/{pf}",
                "REPO": repo,
                "BUILD_TIME": "1",
                "DEFINED_PHASES": "-",
                **_DEFAULTS,
                **metadata,
            }
            stanzas.append("".join(f"{k}: {v}\n" for k, v in values.items()))
        _write(self.pkgdir / "Packages", "\n".join(stanzas))

    def run(self, *args, pretend=True, timeout=120):
        """The finished `emerge`; `.out` is what it printed on both streams."""
        run = subprocess.run(
            [self.emerge, *(["--pretend"] if pretend else []), *args],
            capture_output=True,
            text=True,
            check=False,
            env=self.env,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
        )
        run.out = run.stdout + run.stderr
        return run

    @staticmethod
    def rows(run):
        """The plan as `[ebuild] cat/pkg-1`, `[binary] ...`, `[blocks] ...`."""
        found = re.findall(r"^\[(\w+)[^\]]*\] +([^\s:]+)", run.stdout, re.M)
        return [f"[{kind}] {cpv}" for kind, cpv in found]

    def plan(self, *args):
        """The rows of a run that must succeed."""
        run = self.run(*args)
        assert run.returncode == 0, run.out
        return self.rows(run)
