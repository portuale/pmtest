"""Backlog #926 S4 (setting 2): operator-shell pins for the redb IPC pointer.

Owner decision 2026-12-02 (`LLM/02.926-redb-ipc-installed.opus.md`): an
operator shell outside `mrg` (no `PORTUALE_VDB_IPC`) finds the held redb
file's socket through the `<redb path>.ipc` pointer `mrg` publishes, and
every installed-DB command then answers over the same `IpcDb` the
setting-1 path uses. The S0 record (`LLM/evidence/02.926/before.txt`)
is that same shell getting the `Busy` exit 4 before the pointer
existed; `before-child.txt` is the setting-1 sibling (a child of `mrg`
refused by `open_for_query`), which has no pin here: the survey found
no program that calls these commands under `mrg`, so a setting-1 pmtest
pin would pin a fictional caller.

Shape: one scratch root whose redb copy of the fixture VDB is held by
a long-running `mrg` merge (a sleeper ebuild that sleeps through
`src_compile`); every query below runs as the operator would -- plain
`portageq` with the config root selecting `redb`, no `PORTUALE_VDB_*`
in the environment -- and must byte-equal the same query on the files
backend captured before the merge started (same database: the merge
only adds the sleeper package after the queries run). The `<redb>.ipc`
file is asserted present at query time: a direct open of the held file
fails `Busy` (exit 4), so rc 0 with the pointer present proves the
pointer path served the query.

No CASES row: the contract suite's CASES compare portuale against
Portage on the same tree, and Portage has no redb backend, so a
held-database query has no Portage counterpart to tabulate.
"""

import os
import shutil
import subprocess
import time
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import fixtures_copytree_ignore, repos_pin_text, seed_updates_record

FIXTURES_ROOT = str(Path(__file__).resolve().parents[1] / "fixtures")

_SLEEP_SECONDS = 120
_IPC_WAIT_SECONDS = 60

_SLEEPER_EBUILD = """\
EAPI=8
DESCRIPTION="scratch package (#926 S4): sleeps through src_compile so one merge holds the redb file open while operator-shell queries run"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_compile() {
	sleep @@SLEEP@@
}

src_install() {
	mkdir -p "${D}/usr/share/sleeper" || die
	echo "held open" > "${D}/usr/share/sleeper/marker.txt" || die
}
"""

_SLEEPER_CACHE_ENTRY = """\
DEFINED_PHASES=compile install
DESCRIPTION=scratch package (#926 S4): sleeps through src_compile so one merge holds the redb file open while operator-shell queries run
EAPI=8
KEYWORDS=amd64
SLOT=0
_md5_={md5}
"""


def _write_sleeper_repo(repo: Path) -> None:
    """A scratch overlay repo with one sleeping package and a real
    md5-cache entry (the entry carries the ebuild's actual MD5, the
    shape Part A used for its probe repo)."""
    (repo / "profiles").mkdir(parents=True)
    (repo / "profiles" / "repo_name").write_text("sleeprepo\n")
    (repo / "profiles" / "categories").write_text("app-misc\n")
    (repo / "metadata").mkdir(parents=True)
    (repo / "metadata" / "layout.conf").write_text("thin-manifests = true\n")
    pkg = repo / "app-misc" / "sleeper"
    pkg.mkdir(parents=True)
    ebuild = pkg / "sleeper-1.0.ebuild"
    ebuild.write_text(_SLEEPER_EBUILD.replace("@@SLEEP@@", str(_SLEEP_SECONDS)))
    digest = hashlib.md5(ebuild.read_bytes()).hexdigest()
    cache = repo / "metadata" / "md5-cache" / "app-misc"
    cache.mkdir(parents=True)
    (cache / "sleeper-1.0").write_text(
        _SLEEPER_CACHE_ENTRY.format(md5=digest)
    )


def _write_scratch_config(cfg: Path, sleeper_repo: Path, redb: Path) -> None:
    """A scratch config root: the fixture `etc/portage` with every
    relative repo location re-rooted at the fixtures tree, the sleeper
    repo appended, and `make.conf` selecting the redb backend -- so an
    operator-shell query needs no `PORTUALE_VDB_*` environment, exactly
    like a real installation configured for redb."""
    fixtures_etc = Path(FIXTURES_ROOT) / "etc" / "portage"
    shutil.copytree(fixtures_etc, cfg / "etc" / "portage", symlinks=True)
    profile_link = cfg / "etc" / "portage" / "make.profile"
    profile_link.unlink(missing_ok=True)
    profile_link.symlink_to(Path(FIXTURES_ROOT) / "repo/profiles/default")
    repos_dir = cfg / "etc" / "portage" / "repos.conf"
    for conf in sorted(repos_dir.iterdir()):
        if not conf.is_file():
            continue
        lines = []
        for line in conf.read_text().splitlines():
            stripped = line.strip()
            if stripped.startswith("location") and "=" in line:
                _, _, value = line.partition("=")
                value = value.strip()
                if value and not value.startswith("/"):
                    line = line.replace(
                        value, str(Path(FIXTURES_ROOT) / value)
                    )
            lines.append(line)
        conf.write_text("\n".join(lines) + "\n")
    with (repos_dir / "repos.conf").open("a") as fh:
        fh.write(f"\n[sleeprepo]\nlocation = {sleeper_repo}\npriority = 5\n")
    with (cfg / "etc" / "portage" / "make.conf").open("a") as fh:
        fh.write(
            "\n# #926 S4: this scratch root uses the redb backend, so the\n"
            "# operator-shell queries below follow make.conf (no env).\n"
            'PORTUALE_VDB_BACKEND="redb"\n'
            f'PORTUALE_VDB_PATH="{redb}"\n'
        )


def _base_env(cfg: Path, root: Path, work: Path) -> dict:
    """Calling environment for every child: hermetic repo set (the
    direct-dispatch bypass-plus-pin shape), scratch root and tempdir."""
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    env["PORTAGE_TMPDIR"] = str(work / "portage-tmpdir")
    env["PORTAGE_REPOSITORIES"] = repos_pin_text(str(cfg))
    for var in (
        "PORTUALE_VDB_BACKEND",
        "PORTUALE_VDB_PATH",
        "PORTUALE_VDB_IPC",
        "PORTUALE_VDB_ROOT",
    ):
        env.pop(var, None)
    return env


def _run_portageq(portuale_binary: Path, env: dict, *args: str):
    return subprocess.run(
        [str(portuale_binary), "portageq", *args],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )


@pytest.fixture(scope="module")
def held_operator_db(tmp_path_factory, portuale_binary, mrg_binary):
    """A scratch root whose redb copy of the fixture VDB is held by a
    running `mrg` merge, with the files-backend answers captured
    beforehand. Yields the root, the query env, the expected
    `(rc, stdout, stderr)` per query name, and the pointer path; the
    teardown waits out the merge and asserts it dropped the pointer."""
    work = tmp_path_factory.mktemp("926-operator-shell")
    root = work / "root"
    shutil.copytree(
        Path(FIXTURES_ROOT) / "var",
        root / "var",
        ignore=fixtures_copytree_ignore(),
    )
    seed_updates_record(root)
    redb = work / "vdb.redb"
    cfg = work / "cfg"
    sleeper_repo = work / "sleeper-repo"
    _write_sleeper_repo(sleeper_repo)
    _write_scratch_config(cfg, sleeper_repo, redb)

    # A real source merge first: the fixture VDB carries no CONTENTS,
    # so `contents`/`owners` would be trivially empty on both sides
    # without an installed package that owns files.
    pre_env = dict(os.environ)
    pre_env["PORTAGE_CONFIGROOT"] = FIXTURES_ROOT
    pre_env["ROOT"] = str(root)
    pre_env["PORTAGE_RUNNING_ROOT"] = FIXTURES_ROOT
    pre_env["DISTDIR"] = str(Path(FIXTURES_ROOT) / "distfiles")
    pre_env["PORTAGE_TMPDIR"] = str(work / "portage-tmpdir")
    pre = subprocess.run(
        [str(mrg_binary), "dev-libs/unsetcflagspkg"],
        capture_output=True,
        text=True,
        check=False,
        env=pre_env,
    )
    assert pre.returncode == 0, pre.stderr
    contents_file = (
        root
        / "var/db/pkg/dev-libs/unsetcflagspkg-1.0/CONTENTS"
    )
    assert contents_file.is_file(), "pre-merge left no CONTENTS to query"

    convert = subprocess.run(
        [str(portuale_binary), "vdb", "convert",
         "--from", f"files:{root}", "--to", f"redb:{redb}"],
        capture_output=True,
        text=True,
        check=False,
        env=_base_env(cfg, root, work),
    )
    assert convert.returncode == 0, convert.stderr
    assert redb.is_file()

    env = _base_env(cfg, root, work)
    files_env = dict(env)
    files_env["PORTUALE_VDB_BACKEND"] = "files"
    owned = f"{root}/usr/share/unsetcflagspkg/unset-observed.txt"
    queries = {
        "match": ["match", str(root), "*/*"],
        "mass_best_version": [
            "mass_best_version", str(root), "dev-libs/deepvdbusepkg",
        ],
        "contents": [
            "contents", str(root), "dev-libs/unsetcflagspkg-1.0",
        ],
        "owners_abs": ["owners", str(root), owned],
        "owners_base": ["owners", str(root), "unset-observed.txt"],
        "preserved": ["list_preserved_libs", str(root)],
        "metadata": [
            "metadata", str(root), "installed",
            "dev-libs/deepvdbusepkg-1.0", "SLOT",
        ],
        "best_visible": [
            "best_visible", str(root), "installed",
            "dev-libs/deepvdbusepkg",
        ],
        "mass_best_visible": [
            "mass_best_visible", str(root), "installed",
            "dev-libs/deepvdbusepkg",
        ],
        "expand_virtual": ["expand_virtual", str(root), "virtual/p572virt"],
    }
    expected = {}
    for name, argv in queries.items():
        result = _run_portageq(portuale_binary, files_env, *argv)
        expected[name] = (result.returncode, result.stdout, result.stderr)
    # Not vacuous: the pre-merge landed and the fixture rows answer.
    assert "dev-libs/unsetcflagspkg-1.0" in expected["match"][1]
    assert "virtual/p572virt-2.0" in expected["match"][1]
    assert "unset-observed.txt" in expected["contents"][1]
    assert "dev-libs/unsetcflagspkg-1.0" in expected["owners_abs"][1]
    assert "dev-libs/unsetcflagspkg-1.0" in expected["owners_base"][1]
    assert expected["metadata"][1] == "0\n"
    assert expected["best_visible"][1] == "dev-libs/deepvdbusepkg-1.0\n"
    assert "dev-libs/deepvdbusepkg-1.0" in expected["mass_best_visible"][1]
    assert expected["expand_virtual"][1].strip() != ""

    # Control against a vacuous pass: the held queries below run with
    # no `PORTUALE_VDB_*` in the environment, so they reach redb only
    # if the scratch `make.conf` selection resolves. With the files
    # VDB tucked away, the same no-env query can only answer from the
    # redb file (free right now, so a direct open serves it) -- proving
    # the selection, and therefore that the held queries must take the
    # `Busy` arm and its pointer (a direct open of the held file fails).
    hidden = root / "var" / "db" / "pkg"
    tucked = root / "var" / "db" / "pkg-assert-redb"
    hidden.rename(tucked)
    try:
        control = _run_portageq(
            portuale_binary, env,
            "mass_best_version", str(root), "dev-libs/deepvdbusepkg",
        )
        assert (control.returncode, control.stdout) == (
            expected["mass_best_version"][0],
            expected["mass_best_version"][1],
        ), "the scratch make.conf VDB selection did not reach the redb file"
    finally:
        tucked.rename(hidden)

    merge_log = open(work / "merge.log", "w")
    merge_env = _base_env(cfg, root, work)
    proc = subprocess.Popen(
        [str(mrg_binary), "--vdb-backend", "redb",
         "--vdb-path", str(redb), "app-misc/sleeper"],
        stdout=merge_log,
        stderr=subprocess.STDOUT,
        text=True,
        env=merge_env,
    )
    ipc = redb.with_suffix(".redb.ipc")
    deadline = time.monotonic() + _IPC_WAIT_SECONDS
    while not ipc.exists() and time.monotonic() < deadline:
        if proc.poll() is not None:
            break
        time.sleep(0.5)
    if not ipc.exists():
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.terminate()
        merge_log.close()
        out = (work / "merge.log").read_text(errors="replace")
        raise AssertionError(
            f"held merge never published {ipc} (rc={proc.returncode}):\n{out[-4000:]}"
        )

    yield SimpleNamespace(
        root=root, env=env, expected=expected, ipc=ipc,
    )

    proc.wait(timeout=300)
    merge_log.close()
    out = (work / "merge.log").read_text(errors="replace")
    assert proc.returncode == 0, out[-4000:]
    assert not ipc.exists(), f"merge ended but {ipc} is still published"


def _check(held_operator_db, portuale_binary: Path, **queries: list) -> None:
    """Run the held queries with no `PORTUALE_VDB_IPC`, pinning rc,
    stdout and stderr against the files-backend answers. The pointer
    must be present: a direct open of the held file exits 4, so rc 0
    with the pointer present proves the query went over its socket."""
    assert held_operator_db.ipc.exists(), (
        "the held merge dropped its pointer before the queries ran"
    )
    assert "PORTUALE_VDB_IPC" not in held_operator_db.env
    for name, argv in queries.items():
        result = _run_portageq(
            portuale_binary, held_operator_db.env, *argv,
        )
        rc, stdout, stderr = held_operator_db.expected[name]
        assert (result.returncode, result.stdout, result.stderr) == (
            rc, stdout, stderr,
        ), f"{name}: held-redb answer differs from the files-backend answer"


def test_926_operator_shell_match_family(held_operator_db, portuale_binary):
    """Setting 2, match family: `match <root> */*` and
    `mass_best_version <root> <atom>` answer over the pointer's socket
    exactly as on the files backend (owner decision 2026-12-02; the
    S0 `before.txt` shell got the `Busy` exit 4 for these)."""
    root = str(held_operator_db.root)
    _check(
        held_operator_db, portuale_binary,
        match=["match", root, "*/*"],
        mass_best_version=["mass_best_version", root, "dev-libs/deepvdbusepkg"],
    )


def test_926_operator_shell_contents_owners(held_operator_db, portuale_binary):
    """Setting 2, contents/owners: `contents <root> <cpv>` and `owners`
    with an absolute path and a basename answer over the pointer's
    socket exactly as on the files backend (owner decision 2026-12-02;
    S0 `before.txt`). The basename shape exercises the server's
    whole-CONTENTS read."""
    root = str(held_operator_db.root)
    _check(
        held_operator_db, portuale_binary,
        contents=["contents", root, "dev-libs/unsetcflagspkg-1.0"],
        owners_abs=[
            "owners", root,
            f"{root}/usr/share/unsetcflagspkg/unset-observed.txt",
        ],
        owners_base=["owners", root, "unset-observed.txt"],
    )


def test_926_operator_shell_preserved_libs(held_operator_db, portuale_binary):
    """Setting 2, preserved libs: `list_preserved_libs <root>` answers
    over the pointer's socket exactly as on the files backend (owner
    decision 2026-12-02; S0 `before.txt`). Both sides report no
    preserved libraries here; the pin is the rc and the empty output
    arriving through the held database."""
    root = str(held_operator_db.root)
    _check(
        held_operator_db, portuale_binary,
        preserved=["list_preserved_libs", root],
    )


def test_926_operator_shell_metadata(held_operator_db, portuale_binary):
    """Setting 2, metadata: `metadata <root> installed <cpv> SLOT`
    answers over the pointer's socket exactly as on the files backend
    (owner decision 2026-12-02; S0 `before.txt`)."""
    root = str(held_operator_db.root)
    _check(
        held_operator_db, portuale_binary,
        metadata=[
            "metadata", root, "installed",
            "dev-libs/deepvdbusepkg-1.0", "SLOT",
        ],
    )


def test_926_operator_shell_best_visible(held_operator_db, portuale_binary):
    """Setting 2, best visible: `best_visible <root> installed <atom>`
    answers over the pointer's socket exactly as on the files backend
    (owner decision 2026-12-02; S0 `before.txt`)."""
    root = str(held_operator_db.root)
    _check(
        held_operator_db, portuale_binary,
        best_visible=[
            "best_visible", root, "installed", "dev-libs/deepvdbusepkg",
        ],
    )


def test_926_operator_shell_mass_best_visible(
    held_operator_db, portuale_binary
):
    """Setting 2, mass best visible: `mass_best_visible <root>
    installed <atom>` answers over the pointer's socket exactly as on
    the files backend (owner decision 2026-12-02; S0 `before.txt`)."""
    root = str(held_operator_db.root)
    _check(
        held_operator_db, portuale_binary,
        mass_best_visible=[
            "mass_best_visible", root, "installed", "dev-libs/deepvdbusepkg",
        ],
    )


def test_926_operator_shell_expand_virtual(held_operator_db, portuale_binary):
    """Setting 2, expand virtual: `expand_virtual <root> <atom>`
    answers over the pointer's socket exactly as on the files backend
    (owner decision 2026-12-02; S0 `before.txt`)."""
    root = str(held_operator_db.root)
    _check(
        held_operator_db, portuale_binary,
        expand_virtual=["expand_virtual", root, "virtual/p572virt"],
    )
