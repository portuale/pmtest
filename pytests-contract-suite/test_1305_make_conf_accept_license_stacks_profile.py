"""Backlog #1305: make.conf `ACCEPT_LICENSE` stacks over the profile's value.

`make.conf(5)` gives `make.conf` the format of a shell config file and says
values replace earlier ones for ordinary variables; `ACCEPT_LICENSE` is not a
plain scalar in Portage. `config.regenerate()` (`lib/portage/package/ebuild/
config.py:2811-2821`, pinned Portage `327efffc9`) concatenates each config
db's raw tokens, applies `prune_incremental` (`_config/helper.py:51-68`) and
then hands the result to `LicenseManager`, which interprets the tokens in
order (`*`, `-*`, `-token`, `token`). So profile `* -@EULA` followed by
make.conf `MyEULA` keeps the profile wildcard and its EULA exclusion, and
still accepts `MyEULA`.

Atlas fixture `g16_lic_stack` (`make.conf adds one` over the profile default
`* -@EULA`) captured with pinned Portage `327efffc9` on 2026-12-24: Portage
plans both `dev-libs/a` (LICENSE `FREE`) and `dev-libs/e` (LICENSE `MyEULA`);
portuale masks `dev-libs/a` with `masked by: FREE license(s)` because it took
only make.conf's last-level value.
"""

import hashlib
import os
import re
import subprocess

import pytest


def _ebuild(repo, package, version, license_name):
    name = f"{package}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{package}"\nSLOT="0"\n'
        f'LICENSE="{license_name}"\nKEYWORDS="amd64"\n'
    )
    pkg = repo / "dev-libs" / package
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{name}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/dev-libs"
    cache.mkdir(parents=True, exist_ok=True)
    (cache / name).write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION={package}\nEAPI=8\n"
        f"KEYWORDS=amd64\nLICENSE={license_name}\nSLOT=0\n"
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
    (repo / "profiles/repo_name").write_text("t1305\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/license_groups").write_text("EULA MyEULA\nFREE FREE\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nACCEPT_LICENSE="* -@EULA"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1305\n\n[t1305]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)
    _ebuild(repo, "a", "1", "FREE")
    _ebuild(repo, "e", "1", "MyEULA")

    env = dict(os.environ)
    for key in (
        "ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES",
        "ACCEPT_LICENSE", "USE", "CFLAGS", "FEATURES",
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


def _emerge(emerge_binary, env, *atoms, solver=()):
    return subprocess.run(
        [emerge_binary, "-pv", "--color=n", *solver, *atoms],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def _rows(stdout):
    return [
        line for line in stdout.splitlines()
        if line.startswith("[ebuild") and (
            " dev-libs/a-1" in line or " dev-libs/e-1" in line
        )
    ]


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_make_conf_license_stacks_over_the_profile_wildcard(emerge_binary, tree, solver):
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="MyEULA"\n')
    result = _emerge(emerge_binary, env, "dev-libs/a", "dev-libs/e", solver=solver)
    assert result.returncode == 0, result.stdout + result.stderr
    rows = _rows(result.stdout)
    assert len(rows) == 2, result.stdout
    assert "masked by:" not in result.stdout + result.stderr


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_make_conf_minus_star_still_overrides_the_profile(emerge_binary, tree, solver):
    """Opposite: an explicit `-*` in make.conf clears the profile's `*`, so
    FREE is masked while MyEULA is accepted."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/make.conf").write_text('ACCEPT_LICENSE="-* MyEULA"\n')
    result = _emerge(emerge_binary, env, "dev-libs/a", "dev-libs/e", solver=solver)
    combined = result.stdout + result.stderr
    assert result.returncode != 0, combined
    assert re.search(r"a-1::.*masked by: .*FREE", combined), combined
    assert "[ebuild" not in result.stdout or "dev-libs/a-1" not in result.stdout, result.stdout
