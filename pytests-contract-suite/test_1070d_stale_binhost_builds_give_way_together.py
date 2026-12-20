"""Backlog #1070: every binhost build bound to the old sub-slot gives way in
one step, not one build per backtrack.

Shape from the `@world` update behind qtdeclarative 6.12.1 and qcoro, whose
binhost carries several builds of one version made against the same old
sub-slot:

- `p1070dlib` has `1` (SLOT 0/1) installed and `2` (SLOT 0/2) in the tree.
- `p1070dapp-1` needs `p1070dlib:=`. It is installed, built against
  `p1070dlib:0/1=`. The binhost has three builds of it (1, 2, 3), every one
  built against `p1070dlib:0/1=`. The local PKGDIR is empty.

When the newest build is masked because it binds the old sub-slot, the other
two would be chosen next and fail the same way, so they are masked with it.
With `--backtrack=2` (one restart for the replace set, one for the masks) the
plan still merges `p1070dlib-2` and builds `p1070dapp-1` from the ebuild;
masking one build per restart needs four. Charter: no slot holds two packages, packages
as new as possible. Portage 3.0.84 masks similar built packages together
(bug 960617).
"""

import os
import subprocess

from conftest import write_repo_categories
from test_1070a_same_build_id_reads_the_chosen_instance import _ebuild, _installed

CATEGORY = "dev-libs"
LIB = f"{CATEGORY}/p1070dlib"


def _app_build(build_id):
    """One `Packages` stanza of a `p1070dapp-1` build bound to `0/1`."""
    return (
        f"BUILD_ID: {build_id}\nBUILD_TIME: {1000 + build_id}\n"
        f"CPV: {CATEGORY}/p1070dapp-1\nDEFINED_PHASES: -\n"
        f"DESCRIPTION: p1070dapp-1\nEAPI: 8\nIUSE:\nKEYWORDS: amd64\n"
        f"PATH: {CATEGORY}/p1070dapp/p1070dapp-1-{build_id}.gpkg.tar\n"
        f"RDEPEND: {LIB}:0/1=\nREPO: t1070a\nSIZE: 1\nSLOT: 0\nUSE:\n"
    )


def _scenario(tmp_path):
    """Config root, target root, empty PKGDIR, binhost and the environment."""
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    binhost = tmp_path / "binhost"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    # The helpers write `repository`/`REPO` as `t1070a`.
    (repo / "profiles/repo_name").write_text("t1070a\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1070a\n\n[t1070a]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/binrepos.conf").write_text(
        f"[t1070dhost]\nsync-uri = file://{binhost}\npriority = 1\n"
        f"location = {tmp_path / 'download'}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\nFEATURES="binpkg-multi-instance"\n'
    )
    (tmp_path / "pt").mkdir()
    (tmp_path / "dist").mkdir()

    _ebuild(repo, "p1070dlib", "1", "0/1")
    _ebuild(repo, "p1070dlib", "2", "0/2")
    _ebuild(repo, "p1070dapp", "1", "0", f"{LIB}:=")
    write_repo_categories(repo)

    pkgdir.mkdir()
    binhost.mkdir()
    stanzas = [_app_build(n) for n in (1, 2, 3)]
    (binhost / "Packages").write_text(
        f"VERSION: 0\nTIMESTAMP: 0\nPACKAGES: {len(stanzas)}\n\n" + "\n".join(stanzas)
    )

    _installed(root, "p1070dlib", "1", "0/1")
    _installed(root, "p1070dapp", "1", "0", f"{LIB}:0/1=")
    world = root / "var/lib/portage/world"
    world.parent.mkdir(parents=True)
    world.write_text(f"{CATEGORY}/p1070dapp\n{LIB}\n")

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(pkgdir)
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    return env


def test_stale_binhost_builds_are_masked_in_one_step(emerge_binary, tmp_path):
    """`lib-2` is merged and `app-1` is built from the ebuild within one
    backtrack budget of two: the three stale builds go together."""
    env = _scenario(tmp_path)
    run = subprocess.run(
        [
            str(emerge_binary), "--pretend", "--verbose", "--update", "--deep",
            "--getbinpkg=y", "--backtrack=2", "@world",
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "slot conflict" not in out.lower(), out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    assert [r for r in rows if "p1070dlib-2" in r], out
    assert not [r for r in rows if "p1070dlib-1" in r], out
    app = [r for r in rows if "p1070dapp-1" in r]
    assert len(app) == 1 and app[0].startswith("[ebuild"), out
