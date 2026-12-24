"""A cycle break does not order a build before a slot it needs.

`sd` has `DEPEND="c? ( crypt ) curl:1 curl:2"`, with cycles through `crypt`
and `curl:1`. The final build of `sd` was listed before `curl-2`, which it
needs to build. Portage 3.0.84 merges `curl-2` first (same packages in its
test harness, 2026-12-24).
"""

import hashlib
import shutil
import subprocess

from conftest import write_repo_categories
from test_1077_binary_only_provider_build import CATEGORY, _scenario


def _pkg(repo, name, version, slot="0", depend="", iuse=""):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="{slot}"\nKEYWORDS="amd64"\n'
        f'DEPEND="{depend}"\nIUSE="{iuse}"\n'
    )
    (repo / CATEGORY / name).mkdir(parents=True, exist_ok=True)
    (repo / CATEGORY / name / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DESCRIPTION={pf}\nEAPI=8\nIUSE={iuse}\nKEYWORDS=amd64\nDEPEND={depend}\n"
        f"SLOT={slot}\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def test_the_other_slot_comes_before_the_final_build(emerge_binary, tmp_path):
    env = _scenario(tmp_path, 1)
    repo = tmp_path / "repo"
    root = tmp_path / "root"
    shutil.rmtree(repo / CATEGORY)
    shutil.rmtree(repo / "metadata/md5-cache")
    shutil.rmtree(root / "var/db/pkg")
    p = f"{CATEGORY}/p1227"
    _pkg(repo, "p1227sd", "1", depend=f"c? ( {p}crypt ) {p}curl:1 {p}curl:2", iuse="+c")
    _pkg(repo, "p1227crypt", "1", depend=f"{p}sd")
    _pkg(repo, "p1227curl", "1", "1", f"h? ( {p}http )", "+h")
    _pkg(repo, "p1227curl", "2", "2")
    _pkg(repo, "p1227http", "1", depend=f"{p}sd")
    write_repo_categories(repo)
    (root / "var/db/pkg").mkdir(parents=True)
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--cycle-break=y", f"{p}sd"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    final = max(i for i, row in enumerate(rows) if "p1227sd-1" in row)
    other = next(i for i, row in enumerate(rows) if "p1227curl-2" in row)
    assert other < final, out
