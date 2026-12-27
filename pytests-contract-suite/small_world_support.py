"""A small generated repository, an empty root, and `emerge --pretend` on them."""

import hashlib
import os
import subprocess

from conftest import write_repo_categories


def write_ebuild(repo, cpv, slot="0", rdepend="", iuse=""):
    category, pf = cpv.split("/")
    package, _ = pf.rsplit("-", 1)
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'IUSE="{iuse}"\nRDEPEND="{rdepend}"\n'
    )
    pkg_dir = repo / category / package
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / category
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={pf}\nEAPI=8\nIUSE={iuse}\n"
        f"KEYWORDS=amd64\nRDEPEND={rdepend}\nSLOT={slot}\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


class SmallWorld:
    def __init__(self, tmp_path, emerge, ebuilds):
        self.emerge = str(emerge)
        repo, cfg, root = (tmp_path / name for name in ("repo", "cfg", "root"))
        self.cfg, self.root = cfg, root
        for path in (
            cfg / "etc/portage",
            repo / "profiles/default",
            repo / "metadata",
            root / "var/lib/portage",
        ):
            path.mkdir(parents=True)
        (repo / "profiles/repo_name").write_text("keep\n")
        (repo / "profiles/default/make.defaults").write_text(
            'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
        )
        (repo / "profiles/default/eapi").write_text("8\n")
        (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
        (cfg / "etc/portage/repos.conf").write_text(
            f"[DEFAULT]\nmain-repo = keep\n\n[keep]\nlocation = {repo}\n"
        )
        (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
        (root / "var/lib/portage/world").write_text("")
        for args in ebuilds:
            write_ebuild(repo, **args)
        write_repo_categories(repo)
        self.env = dict(
            os.environ,
            PORTAGE_CONFIGROOT=str(cfg),
            ROOT=str(root),
            PORTAGE_RUNNING_ROOT=str(root),
            NOCOLOR="yes",
        )
        self.env.pop("EMERGE_DEFAULT_OPTS", None)

    def run(self, *args, timeout=60):
        return subprocess.run(
            [self.emerge, "--pretend", *args],
            capture_output=True,
            text=True,
            check=False,
            env=self.env,
            timeout=timeout,
        )

    def plan(self, *args):
        run = self.run(*args)
        assert run.returncode == 0, run.stdout + run.stderr
        return [
            line.split("]", 1)[1].split()[0].split(":")[0]
            for line in run.stdout.splitlines()
            if line.startswith("[")
        ]

    def install(self, cpv, slot="0", rdepend=""):
        category, pf = cpv.split("/")
        entry = self.root / "var/db/pkg" / category / pf
        entry.mkdir(parents=True)
        values = {"CATEGORY": category, "PF": pf, "SLOT": slot, "EAPI": "8"}
        values |= {"repository": "keep", "RDEPEND": rdepend}
        for name, value in values.items():
            (entry / name).write_text(f"{value}\n")
