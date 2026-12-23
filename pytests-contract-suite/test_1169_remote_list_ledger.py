"""Backlog #1169: `mrg --remote-list-ledger` prints the client's ledger as one
JSON array, after a real remote install, and changes nothing.

Local transport and temporary roots. The oracle is the client's
`var/db/remote-repos` file.
"""

import json

from test_1167_remote_unmerge import _mrg, _snapshot
from test_1170_remote_world_record import CATEGORY, _install, _setup


def test_the_ledger_of_a_remote_install_is_printed(
    emerge_binary, mrg_binary, tmp_path
):
    client, _, env = _setup(emerge_binary, tmp_path)
    rc, out = _install(mrg_binary, env, tmp_path, client, f"{CATEGORY}/p1170tool")
    assert rc == 0, out
    lines = (client / "var/db/remote-repos").read_text().splitlines()
    assert len(lines) == 1
    before = _snapshot(client)

    rc, stdout, out = _mrg(
        mrg_binary, env, tmp_path, client, "--remote-list-ledger"
    )

    assert rc == 0, out
    ts, repo, commit, cpv = lines[0].split()
    assert json.loads(stdout) == [
        {"ts": int(ts), "repo": repo, "commit": commit, "cpv": cpv}
    ]
    assert cpv == f"{CATEGORY}/p1170tool-1"
    assert _snapshot(client) == before
