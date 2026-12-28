"""Backlog #1467: the `PATH` of a binhost's index cannot leave the package
directory.

The index comes from the network and is not signed; its `PATH` names the file
the download is written to, as root and before the package's signature is
checked. Expected values: security comes before convenience (charter), so such
an entry is ignored and the user is told.
"""

import pytest

from test_1382_failed_binhost_download_kept import ATOM, _emerge, _publish, _setup


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
@pytest.mark.parametrize("kind", ["climbing", "absolute"])
def test_an_index_path_outside_the_package_directory_is_ignored(
    emerge_binary, tmp_path, kind, solver
):
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    rel = _publish(cfg, pkgdir, binhost, env, emerge_binary, corrupt=False)
    victim = tmp_path / "victim.gpkg.tar"
    evil = "../victim.gpkg.tar" if kind == "climbing" else str(victim)
    # What the client asks for must exist, whatever the name.
    body = (binhost / rel).read_bytes()
    served = binhost / evil.lstrip("/")
    served.parent.mkdir(parents=True, exist_ok=True)
    if kind == "absolute":
        served.write_bytes(body)
    else:
        victim.write_bytes(body)
        victim.chmod(0o600)
    (binhost / "Packages.gz").unlink(missing_ok=True)
    index = binhost / "Packages"
    assert f"PATH: {rel}\n" in index.read_text()
    index.write_text(index.read_text().replace(f"PATH: {rel}", f"PATH: {evil}"))
    before = victim.stat() if victim.exists() else None

    rc, out = _emerge(emerge_binary, env, *solver, "-G", "-v", ATOM)
    assert rc == 1, out
    assert f'PATH "{evil}" leads outside the package directory' in out, out
    after = victim.stat() if victim.exists() else None
    assert (before and before.st_mtime_ns) == (after and after.st_mtime_ns), out
    assert not (root / "usr/share/t1382/value").exists(), out
