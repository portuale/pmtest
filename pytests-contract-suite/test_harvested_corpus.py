"""Replay the fixture-atom x option grid harvested before the Python
reference was removed (`docs/second_python_copy_removal.md` §11,
`pytests-contract-suite/corpus.py`). A changed Rust output is flagged for review
(`CorpusDrift` warning + session summary), not failed, unless
`PORTUALE_CORPUS_STRICT=1`.

The per-test contract corpus is checked inline by the contract suite's
own `_run`; this file covers the grid, which no test pins otherwise.
"""

from __future__ import annotations

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor

import corpus
import pytest
from conftest import _ENV_CONFIG_VARS


def test_expanded_corpus_replays(emerge_binary):
    cases = corpus.load(corpus.EXPANDED_CORPUS)
    assert cases, "pytests-contract-suite/corpus/expanded.json.xz is missing or empty"
    base_env = {k: v for k, v in os.environ.items() if k not in _ENV_CONFIG_VARS}

    def one(item):
        key, stored = item
        env = dict(base_env)
        env.update({k: corpus.denormalize(v) for k, v in stored["env"].items()})
        args = [corpus.denormalize(a) for a in stored["args"]]
        result = subprocess.run([str(emerge_binary), *args], capture_output=True,
                                text=True, env=env, check=False)
        return key, stored, args, env, result

    workers = max(2, min(16, os.cpu_count() or 2))
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(one, sorted(cases.items())))
    for key, stored, args, env, result in results:
        message = corpus.compare(f"expanded: {key}", stored, args, env, result)
        if message:
            corpus.flag(key, message, stored, args, env, result, corpus.blessed_expanded)


def test_harvest_records_a_renamed_test_and_drops_its_old_entries(tmp_path, monkeypatch):
    """`write_harvest` after renaming a test function: the old keys are
    orphans and are dropped; the renamed test's call (no stored entry, same
    args+env as the orphan) is recorded; a new test with different args and
    a matched entry stay as they are."""
    ident = {"args": ["--pretend", "a/b"], "env": {}}
    rec = {"rc": 0, "stdout": "out\n", "stderr": ""}
    other = {"args": ["--pretend", "c/d"], "env": {}, **rec}
    stored = {
        "tests/t.py::test_old#0": {**ident, **rec},
        "tests/t.py::test_kept#0": other,
    }
    path = tmp_path / "contract.json.xz"
    corpus.save(path, stored)
    monkeypatch.setattr(corpus, "CONTRACT_CORPUS", path)
    monkeypatch.setattr(corpus, "HARVEST", True)
    monkeypatch.setattr(corpus, "_contract_cases", corpus.load(path))
    # A second orphan whose test function still runs: a different test
    # that merely shares its argv must not be recorded because of it.
    still = {"args": ["--pretend", "e/f"], "env": {}, **rec}
    stored["tests/t.py::test_still_runs#0"] = still
    corpus.save(path, stored)
    monkeypatch.setattr(corpus, "_contract_cases", corpus.load(path))
    monkeypatch.setattr(corpus, "matched_keys", {"tests/t.py::test_kept#0"})
    monkeypatch.setattr(corpus, "seen_bases", {"t.py::test_kept", "t.py::test_still_runs"})
    monkeypatch.setattr(corpus, "unmatched_calls", [
        ("suite/t.py::test_renamed", {**ident, **rec}),
        ("suite/t.py::test_brand_new", {"args": ["--pretend", "x/y"], "env": {}, **rec}),
        ("suite/t.py::test_coincidence", {"args": ["--pretend", "e/f"], "env": {}, **rec}),
        ("suite/t.py::test_still_runs", {"args": ["--pretend", "g/h"], "env": {}, **rec}),
    ])
    corpus.write_harvest()
    keys = set(corpus.load(path))
    assert keys == {
        "tests/t.py::test_kept#0",
        "suite/t.py::test_renamed#0",
        "suite/t.py::test_still_runs#0",  # stale test: its orphan is re-recorded
    }


def test_blessing_from_several_xdist_workers_keeps_every_workers_rows(tmp_path, monkeypatch):
    """Backlog #612: under xdist each worker runs `write_blessed` at the end
    of its own session, starting from the corpus it loaded at its start. A
    worker that wrote from that stale copy dropped the rows an earlier
    worker had just blessed, so a parallel bless cleared only the last
    worker's drift. Each write must start from what is on disk."""
    rec = {"rc": 0, "stdout": "old\n", "stderr": ""}
    base = {f"t.py::test_{n}#0": {"args": [n], "env": {}, **rec} for n in "abc"}
    path = tmp_path / "contract.json.xz"
    corpus.save(path, base)
    monkeypatch.setattr(corpus, "CONTRACT_CORPUS", path)
    monkeypatch.setattr(corpus, "BLESS", True)
    for n in "ab":  # two workers, each blessing its own row from the same start
        monkeypatch.setattr(corpus, "_contract_cases", dict(base))
        monkeypatch.setattr(corpus, "blessed", {
            f"t.py::test_{n}#0": {"args": [n], "env": {}, "rc": 0, "stdout": "new\n", "stderr": ""},
        })
        corpus.write_blessed()
    got = corpus.load(path)
    assert got["t.py::test_a#0"]["stdout"] == "new\n"
    assert got["t.py::test_b#0"]["stdout"] == "new\n"
    assert got["t.py::test_c#0"]["stdout"] == "old\n"


def test_the_resolution_time_is_not_drift():
    """Only the measured time differs, so the row still matches."""
    class R:
        returncode, stderr = 0, ""
        stdout = "Dependency resolution took 0.02 s (backtrack: 0/20).\n"

    ident = corpus.case_identity(["--pretend", "a/b"], {})
    stored = {**ident, "rc": 0, "stderr": "",
              "stdout": "Dependency resolution took 0.01 s (backtrack: 0/20).\n"}
    assert corpus.compare("k", stored, ["--pretend", "a/b"], {}, R()) is None
    R.stdout = R.stdout.replace("0/20", "1/20")
    assert corpus.compare("k", stored, ["--pretend", "a/b"], {}, R())


def test_nodekey_ignores_the_suite_dir_whatever_the_cwd_and_param_slashes():
    """Backlog #678: pytest run from inside the suite dir yields ids with no
    directory prefix; a `/` in a parameter id (`y/n`) was then taken for the
    path separator and the corpus row never matched, so drift passed
    silently. Expected values are the keys pytest itself builds from the
    pmtest root (`pytests-contract-suite/...`) and from the suite dir."""
    for param in ("", "[plain]", "[rejects a non-y/n value]"):
        root = f"pytests-contract-suite/t.py::test_x{param}"
        inside = f"t.py::test_x{param}"
        harvested = f"tests/t.py::test_x{param}"
        assert corpus._nodekey(root) == corpus._nodekey(inside) == corpus._nodekey(harvested)
        assert corpus._nodekey(inside) == inside


def test_drift_is_detected_for_a_slash_param_id_from_the_suite_dir(monkeypatch):
    """Backlog #678, end to end: a drifted output for a test whose id has a
    `/` in its parameter is flagged when the node id has no dir prefix."""
    class R:
        returncode, stdout, stderr = 0, "changed\n", ""

    ident = {"args": ["--pretend", "a/b"], "env": {}}
    rec = {"rc": 0, "stdout": "old\n", "stderr": ""}
    stored = {"pytests-contract-suite/t.py::test_x[y/n]#0": {**ident, **rec}}
    monkeypatch.setattr(corpus, "_contract_cases", stored)
    monkeypatch.setattr(corpus, "_nodeid_index", None)
    monkeypatch.setattr(corpus, "drifted", [])  # keep the session report clean
    monkeypatch.setattr(corpus, "blessed", {})
    monkeypatch.setattr(corpus, "case_identity", lambda a, e: ident)
    token = corpus.current_nodeid.set("t.py::test_x[y/n]")
    try:
        with pytest.warns(corpus.CorpusDrift):
            key, message = corpus.check_contract_call(["--pretend", "a/b"], {}, R())
    finally:
        corpus.current_nodeid.reset(token)
        monkeypatch.setattr(corpus, "_nodeid_index", None)
    assert key is not None and message, "drift must be detected"
