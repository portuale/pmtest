"""Backlog #1353: a corrupt preserved-libraries registry is reported.

Portage 327efffc9 (the atlas's pinned tree),
`lib/portage/util/_dyn_libs/PreservedLibsRegistry.py` `load()` reports a
non-empty registry file that fails to parse with
`!!! Error loading '<path>': <error>` and treats it as empty, so the run
continues with rc 0. The atlas scenario `g19_plib2 registry` (`corrupt`
step, 2026-12-24) recorded that message from Portage while portuale
ignored the corrupt file silently.

The opposite keeps a valid registry silent.

Temporary roots and a generated repository. The oracle is the exit
status, the error line and the installed database.
"""

from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)

PKG = f"{CATEGORY}/p1073qt"
REGISTRY = "var/lib/portage/preserved_libs_registry"


def test_corrupt_registry_is_reported_and_removal_finishes(tmp_path, emerge_binary):
    root, env = _scenario(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    registry = root / REGISTRY
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text("{garbage")

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert "!!! Error loading" in out, out
    assert str(registry) in out, out
    assert not _installed(root, "p1073qt-1"), out


def test_valid_registry_reports_no_load_error(tmp_path, emerge_binary):
    """Opposite: a valid registry is loaded silently."""
    root, env = _scenario(tmp_path)
    rc, out = _emerge(emerge_binary, env, "--oneshot", f"={PKG}-1")
    assert rc == 0, out
    registry = root / REGISTRY
    registry.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text("{}")

    rc, out = _emerge(emerge_binary, env, "--unmerge", PKG)
    assert rc == 0, out
    assert "Error loading" not in out, out
    assert not _installed(root, "p1073qt-1"), out
