"""Backlog #1082: a stale slot-operator binding whose needed libraries are
all still provided does not make the run rebuild the consumer.

Shape from the `@world` update on the portuale container (2026-12-20):
`dev-db/postgresql:17` and `dev-lang/rust:1.98.1` record `openssl:0/3=`,
openssl is at `0/4`, and `openssl-compat` still provides `libssl.so.3`. Both
run as installed. Portage lists neither.

Here `p1078ssl-2` (SLOT 0/2) provides `libp1078.so.1`; `p1078db-17.1` (SLOT 17)
records `p1078ssl:0/1=` and needs `libp1082.so.1`, which is provided. The
charter (property 1) holds without a rebuild, and a source build is pure cost.
The twin case needs a library nobody provides: the stale binding is then a
real break and the rebuild stays.
"""

import subprocess

import pytest

from test_1078_stale_binding_rebuilds_only_its_slot import _shape


@pytest.mark.parametrize(
    ("needs", "rebuilt"),
    [("libp1078.so.1", False), ("libgone.so.9", True)],
    ids=["library-provided", "library-missing"],
)
def test_stale_binding_rebuild_needs_a_missing_library(
    emerge_binary, tmp_path, needs, rebuilt
):
    """Rebuild only when a library the consumer needs is no longer provided."""
    env = _shape(tmp_path, ["dev-libs/p1078db:18"])
    vdb = tmp_path / "root/var/db/pkg/dev-libs"
    (vdb / "p1078ssl-2/PROVIDES").write_text("x86_64: libp1078.so.1\n")
    (vdb / "p1078db-17.1/REQUIRES").write_text(f"x86_64: {needs}\n")
    run = subprocess.run(
        [str(emerge_binary), "--pretend", "--verbose", "--update", "--deep", "@world"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    rows = [line for line in run.stdout.splitlines() if line.startswith("[")]
    if rebuilt:
        assert len(rows) == 1 and "p1078db-17.1:17" in rows[0], out
    else:
        assert rows == [], out
