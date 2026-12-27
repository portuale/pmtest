"""Backlog #1308: a lone `-token` in `ACCEPT_PROPERTIES`/`ACCEPT_RESTRICT`
removes only that token from Portage's `*` default.

`cnf/make.globals` (pinned Portage `327efffc9`, lines 26-27) sets
`ACCEPT_PROPERTIES="*"` and `ACCEPT_RESTRICT="*"`, and `config.regenerate()`
(`lib/portage/package/ebuild/config.py:2826-2846`) concatenates each db's raw
tokens before passing them to `_getMissingProperties`/`_getMissingRestrict`,
which interpret `*`, `-*`, `-token` and `token` in order. Therefore
make.conf `ACCEPT_RESTRICT="-bindist"` and `ACCEPT_PROPERTIES="-interactive"`
stack as `* -bindist` / `* -interactive`: a `RESTRICT="test"` or
`PROPERTIES="live"` token stays accepted while the named token is refused.

Atlas fixture `g16_restrict_stack` (`make.conf removes one token only`),
captured with pinned Portage `327efffc9` on 2026-12-24: Portage plans both
`dev-libs/a` (RESTRICT `test`) and `dev-libs/p` (PROPERTIES `live`); portuale
replaces the `*` default with the lone negative token and masks both.
"""

import hashlib
import os
import subprocess

import pytest


def _ebuild(repo, package, version, metadata):
    name = f"{package}-{version}"
    extra = "".join(f'{key}="{value}"\n' for key, value in metadata.items())
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\n'
        f'KEYWORDS="amd64"\n{extra}'
    )
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    cache_extra = "".join(f"{key}={value}\n" for key, value in metadata.items())
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n{cache_extra}"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1308\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1308\n\n[t1308]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES",
        "ACCEPT_PROPERTIES", "ACCEPT_RESTRICT", "USE", "CFLAGS", "FEATURES",
    ):
        env.pop(key, None)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
    )
    (tmp_path / "tmp").mkdir()
    return repo, cfg, root, env


def _emerge(emerge_binary, env, atoms=("dev-libs/a", "dev-libs/p"), solver=()):
    return subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, *atoms],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_lone_negative_token_removes_only_that_property_or_restrict(
    emerge_binary, tree, solver
):
    repo, cfg, _, env = tree
    _ebuild(repo, "a", "1", {"RESTRICT": "test"})
    _ebuild(repo, "p", "1", {"PROPERTIES": "live"})
    (cfg / "etc/portage/make.conf").write_text(
        'ACCEPT_RESTRICT="-bindist"\nACCEPT_PROPERTIES="-interactive"\n'
    )
    result = _emerge(emerge_binary, env, solver=solver)
    assert result.returncode == 0, result.stdout + result.stderr
    rows = [
        line for line in result.stdout.splitlines()
        if line.startswith("[ebuild")
        and (" dev-libs/a-1" in line or " dev-libs/p-1" in line)
    ]
    assert len(rows) == 2, result.stdout
    assert "masked by:" not in result.stdout + result.stderr


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_named_token_is_still_refused(emerge_binary, tree, solver):
    """Opposite: the same negative tokens still refuse the tokens they name."""
    repo, cfg, _, env = tree
    _ebuild(repo, "a", "1", {"RESTRICT": "bindist"})
    _ebuild(repo, "p", "1", {"PROPERTIES": "interactive"})
    (cfg / "etc/portage/make.conf").write_text(
        'ACCEPT_RESTRICT="-bindist"\nACCEPT_PROPERTIES="-interactive"\n'
    )
    for atom, kind in [("dev-libs/a", "RESTRICT"), ("dev-libs/p", "PROPERTIES")]:
        result = _emerge(emerge_binary, env, (atom,), solver)
        combined = result.stdout + result.stderr
        assert result.returncode != 0, combined
        assert "masked by:" in combined and kind.lower() in combined.lower(), combined
