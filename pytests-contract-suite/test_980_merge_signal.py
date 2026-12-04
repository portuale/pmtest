"""Backlog #980 S0: a `^C`/`SIGTERM` must never leave a package half on disk.

These tests install `dev-libs/p980sig-1` into a throwaway root, then start the
replacing merge to `dev-libs/p980sig-2` and land `SIGINT` inside a deterministic
window:

- the mid-merge test sends the signal as soon as the first `v2-*.txt` file
  reaches `$ROOT/usr/share/p980sig`, while version 2's 20,000-file image is
  being copied into the root by the merge thread (no phase is alive then);
- the binary variant builds version 2 with `--buildpkgonly` and merges it with
  `-K`; the extraction happens in-process too, so the same window applies;
- the preinst test blocks version 2 inside `pkg_preinst`, before the copy, with
  the `$EROOT/.p980preinst` marker sleep.

The two removal tests (`emerge -C` and `--depclean`) work the other way: they
install version 1, then land `SIGINT` in version 1's `pkg_postrm`, which runs
after its files are removed and before its VDB entry is retired, via the
`$EROOT/.p980postrm` marker sleep.

The oracle is the charter's health property and the on-disk state (the package,
its `CONTENTS` and the live files agree), not a Portage capture: Portage's own
signal path (`Scheduler.py:1432`, `sighandler`) exits immediately on the signal,
which is exactly the half-installed state these tests reject.
"""

import hashlib
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from conftest import fixtures_copytree_ignore

FIXTURES_ROOT = Path(__file__).resolve().parents[1] / "fixtures"


def _root(tmp_path, name):
    """A fresh root holding the fixture VDB."""
    root = tmp_path / name
    shutil.copytree(
        FIXTURES_ROOT / "var", root / "var", ignore=fixtures_copytree_ignore()
    )
    return root


def _env(root, portage_tmpdir, pkgdir=None):
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(FIXTURES_ROOT)
    env["ROOT"] = str(root)
    env["DISTDIR"] = str(FIXTURES_ROOT / "distfiles")
    env["PORTAGE_TMPDIR"] = str(portage_tmpdir)
    if pkgdir is not None:
        env["PKGDIR"] = str(pkgdir)
    return env


def _sleepers(portage_tmpdir, command):
    """Pids running exactly `command`, with a cwd under this run's `PORTAGE_TMPDIR`.

    The phase shell's cwd scopes the search to this test's merge, so a
    same-command sleep from another run can never unlock the wait.
    """
    found = []
    want = command.encode()
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            cwd = os.readlink(f"/proc/{d}/cwd")
            cmd = Path(f"/proc/{d}/cmdline").read_bytes().replace(b"\0", b" ")
        except OSError:
            continue
        if cmd.strip() == want and cwd.startswith(str(portage_tmpdir)):
            found.append(d)
    return found


def _contents_lines(vdb):
    """The `obj` lines of a VDB `CONTENTS`: `obj <path> <md5> <mtime>`."""
    lines = (vdb / "CONTENTS").read_text().splitlines()
    return [line.split() for line in lines if line.startswith("obj ")]


def _assert_contents_match_disk(root, vdb):
    obj = _contents_lines(vdb)
    assert obj, f"{vdb}/CONTENTS lists no files"
    for parts in obj:
        path, md5 = parts[1], parts[2]
        live = root / path.lstrip("/")
        assert live.is_file(), f"{path} is in CONTENTS but not on disk"
        assert hashlib.md5(live.read_bytes()).hexdigest() == md5, (
            f"{path} does not match the md5 in CONTENTS"
        )


def _start_merge(emerge_binary, root, portage_tmpdir, args, pkgdir=None):
    env = _env(root, portage_tmpdir, pkgdir)
    return subprocess.Popen(
        [str(emerge_binary), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )


def _install_v1(emerge_binary, root, portage_tmpdir):
    env = _env(root, portage_tmpdir)
    install = subprocess.run(
        [str(emerge_binary), "-1", "=dev-libs/p980sig-1"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert install.returncode == 0, (install.stdout, install.stderr)
    return root / "var/db/pkg/dev-libs/p980sig-1"


def _bare_root(tmp_path, name):
    """A root with nothing installed and an empty world file.

    A whole-root `--depclean` must not reach the fixtures' shared VDB (it
    holds hundreds of pretend fixtures), so the depclean test starts from an
    empty root; `emerge -1` keeps the installed package out of world.
    """
    root = tmp_path / name
    portage_dir = root / "var/lib/portage"
    portage_dir.mkdir(parents=True)
    (portage_dir / "world").write_text("")
    return root


def _initialise_removal_root(emerge_binary, root, portage_tmpdir):
    """Install version 1 and return `(vdb, paths)` for the removal check."""
    vdb = _install_v1(emerge_binary, root, portage_tmpdir)
    paths = [parts[1] for parts in _contents_lines(vdb)]
    assert paths, f"{vdb}/CONTENTS lists no files"
    return vdb, paths


def _run_removal_to_the_postrm_sleep(emerge_binary, root, portage_tmpdir, args):
    """Start a removal, wait for version 1's `pkg_postrm`, then send `SIGINT`."""
    proc = _start_merge(emerge_binary, root, portage_tmpdir, args)
    deadline = time.time() + 120
    while not _sleepers(portage_tmpdir, "sleep 9.6"):
        assert proc.poll() is None and time.time() < deadline, (
            "the removal never reached the postrm sleep"
        )
        time.sleep(0.2)
    proc.send_signal(signal.SIGINT)
    return (proc, *proc.communicate(timeout=60))


def _assert_whole_removal(root, vdb, paths):
    """The package left nothing behind: no VDB entry, no recorded file."""
    assert not vdb.exists(), "the signal left the package's VDB entry behind"
    for path in paths:
        assert not (root / path.lstrip("/")).exists(), (
            f"{path} is still on disk after the removal"
        )


def _assert_whole_package(root):
    """Version 2 is installed whole: its CONTENTS matches disk and is complete."""
    v2 = root / "var/db/pkg/dev-libs/p980sig-2"
    assert (v2 / "CONTENTS").is_file(), "the signal left version 2 without a VDB entry"
    assert not (root / "var/db/pkg/dev-libs/p980sig-1").exists(), (
        "the replaced version 1 entry is still installed"
    )
    _assert_contents_match_disk(root, v2)
    listed = {parts[1] for parts in _contents_lines(v2)}
    for path in (root / "usr/share/p980sig").iterdir():
        assert f"/usr/share/p980sig/{path.name}" in listed, (
            f"{path} is on disk but absent from version 2's CONTENTS"
        )
    assert "/usr/bin/p980sig" in listed


def test_980_signal_mid_merge_finishes_the_package(emerge_binary, tmp_path):
    """After the signal the replaced-to version is complete on disk.

    The signal lands while `dblink.treewalk` copies version 2's image into the
    root (`vartree.py:4282`), before version 2's VDB entry is published
    (`EbuildMerge.py:61`). The charter's health property requires the exit to
    wait for that package: `CONTENTS` exists, every recorded path matches its
    md5, the replaced entry is gone, and every installed file under
    `usr/share/p980sig` is recorded.
    """
    root = _root(tmp_path, "root")
    pt = tmp_path / "pt"
    _install_v1(emerge_binary, root, pt)
    share = root / "usr/share/p980sig"
    assert share.is_dir()

    proc = _start_merge(emerge_binary, root, pt, ["-1", "=dev-libs/p980sig-2"])
    deadline = time.time() + 180
    while not list(share.glob("v2-*.txt")):
        assert proc.poll() is None and time.time() < deadline, (
            "the merge never started copying version 2's image"
        )
        time.sleep(0.02)
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=60)

    assert proc.returncode == 130, (out, err)
    assert "\n\nExiting on signal 2\n" in err, err
    _assert_whole_package(root)


def test_980_signal_mid_binary_merge_finishes_the_package(emerge_binary, tmp_path):
    """After a signal during a binary merge the package is complete on disk.

    `-K` extracts the package image and `EbuildMerge`'s merge task copies it
    into the root in-process through `dblink.treewalk` (Portage
    `_emerge/Binpkg.py:631` `create_install_task`, `EbuildMerge.py:39`
    `_start`; the copy at `vartree.py:4282`) before the VDB entry is published
    (`EbuildMerge.py:61` `_merge_exit`). The charter's health property requires
    the exit to wait for that package, exactly as for a source merge.
    """
    root = _root(tmp_path, "root")
    _install_v1(emerge_binary, root, tmp_path / "pt-install")

    pkgdir = tmp_path / "pkgdir"
    build_env = _env(root, tmp_path / "pt-build", pkgdir)
    built = subprocess.run(
        [str(emerge_binary), "--buildpkgonly", "=dev-libs/p980sig-2"],
        capture_output=True,
        text=True,
        check=False,
        env=build_env,
    )
    assert built.returncode == 0, (built.stdout, built.stderr)
    assert list((pkgdir / "dev-libs").glob("p980sig-2.*")), (
        "the build wrote no binary package"
    )

    share = root / "usr/share/p980sig"
    assert share.is_dir()
    proc = _start_merge(
        emerge_binary,
        root,
        tmp_path / "pt-merge",
        ["-K", "-1", "=dev-libs/p980sig-2"],
        pkgdir=pkgdir,
    )
    deadline = time.time() + 180
    while not list(share.glob("v2-*.txt")):
        assert proc.poll() is None and time.time() < deadline, (
            "the binary merge never started copying version 2's image"
        )
        time.sleep(0.02)
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=60)

    assert proc.returncode == 130, (out, err)
    assert "\n\nExiting on signal 2\n" in err, err
    _assert_whole_package(root)


def test_980_signal_during_preinst_copies_nothing(emerge_binary, tmp_path):
    """A signal before the copy leaves version 1 exactly as it was.

    Version 2's `pkg_preinst` sleeps before `dblink.treewalk` copies the
    image (`vartree.py:4978`), so after `SIGINT` version 1's `CONTENTS` must
    still match disk, version 2 must have no VDB entry, and no file may
    appear that version 1 does not own.
    """
    root = _root(tmp_path, "root")
    pt = tmp_path / "pt"
    v1 = _install_v1(emerge_binary, root, pt)
    owned = {parts[1] for parts in _contents_lines(v1)}

    (root / ".p980preinst").write_text("")
    proc = _start_merge(emerge_binary, root, pt, ["-1", "=dev-libs/p980sig-2"])
    deadline = time.time() + 120
    while not _sleepers(pt, "sleep 9.7"):
        assert proc.poll() is None and time.time() < deadline, (
            "the merge never reached the preinst sleep"
        )
        time.sleep(0.2)
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=60)

    assert proc.returncode == 130, (out, err)
    assert "\n\nExiting on signal 2\n" in err, err

    assert not (root / "var/db/pkg/dev-libs/p980sig-2").exists()
    _assert_contents_match_disk(root, v1)
    for path in (root / "usr/share/p980sig").iterdir():
        assert f"/usr/share/p980sig/{path.name}" in owned, (
            f"{path} is not owned by version 1"
        )
    assert "/usr/bin/p980sig" in owned


def _world_text(root):
    """The raw world file text (comments included; the tests compare it whole)."""
    return (root / "var/lib/portage/world").read_text()


def test_980_signal_mid_merge_records_the_world_entry(emerge_binary, tmp_path):
    """After a signal mid-merge the requested package is in the world file.

    Portage records a merged package's world atom right after that
    package's merge (`EbuildMerge.py:61` `_merge_exit` calls
    `Scheduler.py:2770` `_world_atom`), so an interrupted run keeps in
    world the requested packages it already merged. The signal lands while
    version 2's image is being copied (the same window as
    `test_980_signal_mid_merge_finishes_the_package`); after rc 130 the
    world file must list `dev-libs/p980sig` and version 2 must be whole.
    """
    root = _root(tmp_path, "root")
    pt = tmp_path / "pt"
    _install_v1(emerge_binary, root, pt)
    share = root / "usr/share/p980sig"
    assert share.is_dir()

    proc = _start_merge(emerge_binary, root, pt, ["=dev-libs/p980sig-2"])
    deadline = time.time() + 180
    while not list(share.glob("v2-*.txt")):
        assert proc.poll() is None and time.time() < deadline, (
            "the merge never started copying version 2's image"
        )
        time.sleep(0.02)
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=60)

    assert proc.returncode == 130, (out, err)
    assert "\n\nExiting on signal 2\n" in err, err
    assert "dev-libs/p980sig" in _world_text(root).split(), _world_text(root)
    _assert_whole_package(root)


def test_980_oneshot_signal_writes_no_world_entry(emerge_binary, tmp_path):
    """With `--oneshot` the same signal writes no world entry.

    Portage's `Scheduler._world_atom` (`Scheduler.py:2776-2784`) returns
    early when `--oneshot` is set, so the interrupted merge installs
    version 2 whole but leaves the world file exactly as it was.
    """
    root = _root(tmp_path, "root")
    pt = tmp_path / "pt"
    _install_v1(emerge_binary, root, pt)
    before = _world_text(root)
    share = root / "usr/share/p980sig"
    assert share.is_dir()

    proc = _start_merge(emerge_binary, root, pt, ["-1", "=dev-libs/p980sig-2"])
    deadline = time.time() + 180
    while not list(share.glob("v2-*.txt")):
        assert proc.poll() is None and time.time() < deadline, (
            "the merge never started copying version 2's image"
        )
        time.sleep(0.02)
    proc.send_signal(signal.SIGINT)
    out, err = proc.communicate(timeout=60)

    assert proc.returncode == 130, (out, err)
    assert "\n\nExiting on signal 2\n" in err, err
    assert _world_text(root) == before
    _assert_whole_package(root)


def test_980_signal_mid_unmerge_removes_the_whole_package(emerge_binary, tmp_path):
    """`emerge -C` finishes the removal after a signal in `pkg_postrm`.

    `dblink.unmerge` runs `pkg_prerm`, removes the files and runs
    `pkg_postrm`; the caller then deletes the VDB entry (`vartree.py:2447`
    `dblink.unmerge`, `:2644` `_unmerge_pkgfiles`, `:2674` `postrm`;
    `:6470`/`:6474` in `unmerge()`). Version 1's `pkg_postrm` sleeps 9.6 s
    under `$EROOT/.p980postrm`, so the signal lands after the files are gone
    and before the entry is retired -- exactly the half-removed state the
    charter's health property rejects, and the point where Portage's own
    `Scheduler.py:1432` `sighandler` exits at once. The oracle is the
    on-disk state: rc 130, the message, no VDB entry, no recorded file.
    """
    root = _root(tmp_path, "root")
    pt = tmp_path / "pt"
    vdb, paths = _initialise_removal_root(emerge_binary, root, pt)

    (root / ".p980postrm").write_text("")
    proc, out, err = _run_removal_to_the_postrm_sleep(
        emerge_binary, root, pt, ["-C", "dev-libs/p980sig"]
    )

    assert proc.returncode == 130, (out, err)
    assert "\n\nExiting on signal 2\n" in err, err
    _assert_whole_removal(root, vdb, paths)


def test_980_signal_mid_depclean_removes_the_whole_package(emerge_binary, tmp_path):
    """A `--depclean` removal finishes the package after the same signal.

    `--depclean` hands its cleanlist to the same `unmerge()` and `dblink`
    removal as `emerge -C` (`actions.py`, `action_depclean`), so the postrm
    window and the required state are the same: version 1 is installed with
    `-1` (absent from world), a whole-root `--depclean` selects it, and after
    `SIGINT` in its postrm the VDB entry and every recorded file are gone.
    """
    root = _bare_root(tmp_path, "root")
    pt = tmp_path / "pt"
    vdb, paths = _initialise_removal_root(emerge_binary, root, pt)
    assert not (root / "var/lib/portage/world").read_text(), (
        "version 1 must not be in world for depclean to select it"
    )

    (root / ".p980postrm").write_text("")
    proc, out, err = _run_removal_to_the_postrm_sleep(
        emerge_binary, root, pt, ["--depclean"]
    )

    assert proc.returncode == 130, (out, err)
    assert "\n\nExiting on signal 2\n" in err, err
    _assert_whole_removal(root, vdb, paths)

