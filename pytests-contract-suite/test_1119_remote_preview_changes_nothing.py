"""Backlog #1119: `mrg --pretend --remote-hostname` changes nothing.

The preview ran the server's global updates, wrote the news state and left a
copy of the client vdb under `$TMPDIR`. The oracle is the on-disk state: the
server ROOT, its config root, its `$TMPDIR` and the client ROOT are listed
before and after. The binhost index cache, the ssh control directory and the
client workdir probe may stay.
"""

import subprocess

from test_portuale import _write_tmp_binhost, _write_tmp_clientetc


def _snapshot(*tops):
    state = {}
    for top in tops:
        for path in top.rglob("*"):
            if "var/cache/edb/binhost" in str(path):
                continue
            state[str(path)] = path.read_bytes() if path.is_file() else None
    # Parents of the allowed binhost cache.
    for top in tops:
        for parent in ("var/cache/edb", "var/cache", "var"):
            state.pop(str(top / parent), None)
    return state


def test_a_remote_preview_changes_nothing_on_either_side(
    mrg_binary, fixture_env, tmp_path
):
    binhost = _write_tmp_binhost(tmp_path)
    cfg = _write_tmp_clientetc(tmp_path, binhost)
    with (cfg / "etc/portage/make.conf").open("a") as conf:
        conf.write('FEATURES="${FEATURES} news"\n')
    server, client, tmpdir = (tmp_path / n for n in ("server", "client", "tmp"))
    for root in (server, client):
        (root / "var/db/pkg/dev-libs/held-1").mkdir(parents=True)
        (root / "var/db/pkg/dev-libs/held-1/CONTENTS").write_text("")
    tmpdir.mkdir()
    env = dict(fixture_env)
    env.update(
        ROOT=str(server),
        PORTAGE_RUNNING_ROOT=str(server),
        PORTAGE_OVERRIDE_EPREFIX=str(server),
        PORTAGE_CONFIGROOT=str(cfg),
        TMPDIR=str(tmpdir),
    )
    # No updates record is seeded, so the fixture `profiles/updates` are due.
    tops = (server, client, cfg, tmpdir)
    before = _snapshot(*tops)
    run = subprocess.run(
        [
            str(mrg_binary), "--pretend", "--getbinpkgonly",
            "--remote-hostname", "localtest",
            "--remote-transport", "local",
            "--remote-root", str(client),
            "--remote-workdir", str(tmp_path / "work"),
            "--remote-etc-portage", f"server:{cfg}",
            "dev-libs/binpkgrmpkg",
        ],
        capture_output=True, text=True, check=False, env=env,
        stdin=subprocess.DEVNULL,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert "would ship 1 unit(s)" in run.stdout, out
    assert "news items" not in out, out
    after = _snapshot(*tops)
    changed = sorted(
        k for k in before.keys() | after.keys()
        if before.get(k, 0) != after.get(k, 0)
    )
    assert changed == [], out
