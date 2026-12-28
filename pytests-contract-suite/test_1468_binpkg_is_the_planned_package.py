"""Backlog #1468: a binary package is installed only as the package the plan
chose.

The binhost's index is not signed. An index that names another package's file,
even a correctly signed one, made emerge install that other package while it
reported the planned one. Expected values: the installed database and the plan
must agree (charter, property 1), so the file is refused.
"""

import pytest

from test_1382_failed_binhost_download_kept import (
    ATOM, CATEGORY, PF, PN, _emerge, _publish, _setup,
)


@pytest.mark.parametrize("fetched_before", [False, True], ids=["remote", "local"])
def test_a_file_of_another_package_is_refused(emerge_binary, tmp_path, fetched_before):
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    _publish(cfg, pkgdir, binhost, env, emerge_binary, corrupt=False)
    (binhost / "Packages.gz").unlink(missing_ok=True)
    index = binhost / "Packages"
    index.write_text(index.read_text().replace(f"CPV: {CATEGORY}/{PF}", "CPV: app-misc/other-3"))
    option = "-G"
    if fetched_before:
        binhost.rename(tmp_path / "gone")
        pkgdir.rmdir()
        (tmp_path / "gone").rename(pkgdir)
        (cfg / "etc/portage/binrepos.conf").unlink()
        option = "-K"
    rc, out = _emerge(emerge_binary, env, option, "=app-misc/other-3")
    assert rc == 1, out
    # A local directory is read from its files, so the plan has no such package.
    why = (
        "there are no binary packages to satisfy"
        if fetched_before
        else f"holds {CATEGORY}/{PF}, not app-misc/other-3"
    )
    assert why in out, out
    assert not (root / "usr/share/t1382/value").exists(), out
    assert not (root / "var/db/pkg" / CATEGORY / PF).exists(), out
    assert not (root / "var/db/pkg/app-misc").exists(), out
    assert PN not in (root / "var/lib/portage/world").read_text(), out


def test_the_planned_package_is_installed(emerge_binary, tmp_path):
    cfg, root, pkgdir, binhost, env = _setup(tmp_path)
    _publish(cfg, pkgdir, binhost, env, emerge_binary, corrupt=False)
    rc, out = _emerge(emerge_binary, env, "-G", ATOM)
    assert rc == 0, out
    assert (root / "var/db/pkg" / CATEGORY / PF).is_dir(), out
