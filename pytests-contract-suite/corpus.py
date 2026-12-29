"""Review-flag corpus of `emerge` outputs harvested while the Python
reference (`python-harness/emerge_pretend_reference.py`) still existed.

`docs/second_python_copy_removal.md` §11: before the reference was
deleted (commit `2738e9c` holds the harvest tooling), every
contract-suite invocation and an expanded grid of fixture atoms x option
combinations was run through *both* implementations, and the outputs
they agreed on were stored here. The Python copy is gone; what remains
is its last known agreement with Rust.

A Rust output that no longer matches its stored entry is **flagged for
review, not auto-failed**: a `CorpusDrift` warning plus a line in the
session summary. Set `PORTUALE_CORPUS_STRICT=1` to turn drift into test
failures, or `PORTUALE_CORPUS_BLESS=1` to accept the current Rust output
as the new stored value (review the `git diff` of the corpus file).

Entries are normalised so they survive a different checkout path or
pytest base temp: the fixture root becomes `<FIXTURES>`, the pytest base
temp becomes `<TMP>`, the repo root becomes `<REPO>`.
"""

from __future__ import annotations

import contextlib
import contextvars
import fcntl
import hashlib
import json
import lzma
import os
import re
import threading
import warnings
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES_ROOT = REPO_ROOT / "fixtures"
CORPUS_DIR = Path(__file__).resolve().parent / "corpus"
CONTRACT_CORPUS = CORPUS_DIR / "contract.json.xz"
EXPANDED_CORPUS = CORPUS_DIR / "expanded.json.xz"

STRICT = os.environ.get("PORTUALE_CORPUS_STRICT") == "1"
BLESS = os.environ.get("PORTUALE_CORPUS_BLESS") == "1"
HARVEST = os.environ.get("PORTUALE_CORPUS_HARVEST") == "1"

current_nodeid: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "current_nodeid", default=None
)
_basetemp: list[str] = []
_lock = threading.Lock()


class CorpusDrift(UserWarning):
    """A Rust output differs from its harvested Rust==Python agreement."""


def set_basetemp(path: str) -> None:
    _basetemp[:] = [str(path)]


def denormalize(text: str) -> str:
    text = text.replace("<FIXTURES>", str(FIXTURES_ROOT)).replace("<REPO>", str(REPO_ROOT))
    return text.replace("<TMP>", _basetemp[0]) if _basetemp else text


_RESOLUTION_TIME = re.compile(r"(Dependency resolution took )\d+\.\d+ s")


def trim_padding(text: str) -> str:
    """Drop per-line trailing whitespace. Conflict-block caret markers pad
    to a width that encodes the checkout path length (`installed in
    '<root>'` lines), so an entry harvested at a different path length can
    never match byte-for-byte; trailing whitespace carries no semantics.

    The resolution time is zeroed too: it follows the machine's load, so a
    stored row would otherwise drift from one run to the next."""
    text = _RESOLUTION_TIME.sub(r"\g<1>0.00 s", text)
    return "\n".join(line.rstrip() for line in text.split("\n"))


def normalize(text: str) -> str:
    # Longest prefixes first: the fixtures root lives under the repo root.
    for base in _basetemp:
        text = text.replace(base, "<TMP>")
    text = text.replace(str(FIXTURES_ROOT), "<FIXTURES>")
    text = text.replace(str(REPO_ROOT), "<REPO>")
    return trim_padding(text)


# The host environment at import time; a case's identity is only what the
# test changed on top of it (fixture roots, overrides, CLEAN_DELAY, ...).
_HOST_ENV = dict(os.environ)
_IGNORED_ENV = {"PYTEST_CURRENT_TEST", "PORTUALE_CORPUS_STRICT",
                "PORTUALE_CORPUS_BLESS", "PORTUALE_CORPUS_HARVEST"}


def env_key(env: dict[str, str]) -> dict[str, str]:
    """The case-identifying part of an environment, normalised."""
    return {
        k: normalize(v)
        for k, v in sorted(env.items())
        if k not in _IGNORED_ENV and _HOST_ENV.get(k) != v
    }


def case_identity(args: list[str], env: dict[str, str]) -> dict:
    return {"args": [normalize(a) for a in args], "env": env_key(env)}


def result_record(rc: int, stdout: str, stderr: str) -> dict:
    return {"rc": rc, "stdout": normalize(stdout), "stderr": normalize(stderr)}


# --------------------------------------------------------------------------
# Storage: {"version": 1, "blobs": {sha: text}, "cases": {key: case}}
# A case is {"args", "env", "rc", "stdout": sha, "stderr": sha}.


def load(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    with lzma.open(path, "rt", encoding="utf-8") as fh:
        data = json.load(fh)
    blobs = data["blobs"]
    cases = {}
    for key, case in data["cases"].items():
        case = dict(case)
        case["stdout"] = blobs[case["stdout"]]
        case["stderr"] = blobs[case["stderr"]]
        cases[key] = case
    return cases


def save(path: Path, cases: dict[str, dict]) -> None:
    blobs: dict[str, str] = {}
    packed = {}
    for key in sorted(cases):
        case = dict(cases[key])
        for stream in ("stdout", "stderr"):
            text = case[stream]
            sha = hashlib.sha256(text.encode()).hexdigest()[:20]
            blobs[sha] = text
            case[stream] = sha
        packed[key] = case
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"version": 1, "blobs": dict(sorted(blobs.items())), "cases": packed},
        indent=0, sort_keys=True, ensure_ascii=False,
    )
    # Write beside the target and rename, so a reader never sees half a file.
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with lzma.open(tmp, "wt", encoding="utf-8", preset=9) as fh:
        fh.write(payload)
    os.replace(tmp, path)


@contextlib.contextmanager
def _corpus_dir_lock(path: Path):
    """Serialise read-modify-write of a corpus file across processes (the
    xdist workers all bless at the end of their own session). Locks the
    directory, so no lock file is left in the tree."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


# --------------------------------------------------------------------------
# Drift checking (after deletion).

_contract_cases: dict[str, dict] | None = None
drifted: list[str] = []
blessed: dict[str, dict] = {}
blessed_expanded: dict[str, dict] = {}
# HARVEST mode bookkeeping: stored keys some call matched, and the calls
# that matched nothing (nodeid, args, env, result record), in call order.
matched_keys: set[str] = set()
unmatched_calls: list[tuple[str, dict]] = []
# HARVEST mode: the test functions that made at least one call this session.
seen_bases: set[str] = set()


def _nodekey(nodeid: str) -> str:
    """Corpus keys embed the suite dir name (`tests/` at harvest time,
    `pytests-contract-suite/` now): the first path segment is checkout
    layout, not case identity, so it is ignored when matching. This keeps
    a harvested corpus valid across renames and re-syncs from portuale.

    Only a `/` before the `::` is a path separator: a parameter id may
    contain one too (`[... y/n ...]`), and pytest run from inside the
    suite dir has no directory prefix at all (#678)."""
    path, sep, rest = nodeid.partition("::")
    if "/" not in path:
        return nodeid
    return path.split("/", 1)[1] + sep + rest


def _contract() -> dict[str, dict]:
    global _contract_cases
    if _contract_cases is None:
        _contract_cases = load(CONTRACT_CORPUS)
    return _contract_cases


_nodeid_index: dict[str, list[tuple[str, dict]]] | None = None


def _by_nodeid() -> dict[str, list[tuple[str, dict]]]:
    """Every stored case for a nodeid, in harvest (ordinal) order.

    Sorted numerically by ordinal, not lexicographically by key text --
    `#10` must not sort before `#2`. Two calls in the same test that
    share args+env (a genuine but rare pattern -- see
    `check_contract_call`) rely on this order to tell their two stored
    entries apart."""
    global _nodeid_index
    if _nodeid_index is None:
        _nodeid_index = {}
        for k, c in sorted(
            _contract().items(),
            key=lambda kc: (_nodekey(kc[0].rsplit("#", 1)[0]), int(kc[0].rsplit("#", 1)[1])),
        ):
            _nodeid_index.setdefault(_nodekey(k.rsplit("#", 1)[0]), []).append((k, c))
    return _nodeid_index


def compare(key: str, stored: dict, args, env, result) -> str | None:
    """Return a drift description, or None when the output still matches.
    A case whose identity (args/env) changed is stale, not drifted."""
    ident = case_identity(list(args), env)
    if ident["args"] != stored["args"] or ident["env"] != stored["env"]:
        return None
    now = result_record(result.returncode, result.stdout, result.stderr)
    if now["rc"] != stored["rc"]:
        return f"{key}: rc changed"
    changed = [
        s for s in ("stdout", "stderr")
        if trim_padding(now[s]) != trim_padding(stored[s])
    ]
    if not changed:
        return None
    return f"{key}: {', '.join(changed)} changed"


def flag(key: str, message: str, stored: dict, args, env, result, sink: dict) -> None:
    with _lock:
        drifted.append(message)
        if BLESS:
            sink[key] = {**stored, **case_identity(list(args), env),
                         **result_record(result.returncode, result.stdout, result.stderr)}
    if STRICT and not BLESS:
        raise AssertionError(f"corpus drift (PORTUALE_CORPUS_STRICT=1): {message}")
    warnings.warn(message, CorpusDrift, stacklevel=3)


# (nodeid, ident-json) -> how many calls with that exact args+env this
# session has already resolved. Keyed on identity rather than absolute
# call position: most tests give every call distinct args/env (one
# candidate, occurrence 0 always picks it -- unchanged from before), so
# this only engages its disambiguation for the rare test that repeats
# the same args+env, and is immune to unrelated calls elsewhere in the
# test shifting a global ordinal out of alignment with the harvest.
_ident_occurrence: dict[tuple[str, str], int] = {}


def check_contract_call(args, env, result) -> tuple[str | None, str | None]:
    """Called for every Rust `_run` in the contract suite. Returns the
    corpus key (None when this call has no harvested entry, or its args or
    env changed since) and the drift message (None when it still matches).

    The original design keyed each call by its position among the whole
    test's calls (nodeid + a running ordinal) and stripped the nodeid's
    checkout-relative prefix to build that key -- but a stored key keeps
    the harvest-time `tests/` prefix verbatim, so the direct lookup could
    never hit, and every call fell through to an args+env-only fallback.
    That fallback returns the *first* stored entry whose args+env match:
    fine when a test's calls all have distinct args/env (the common
    case), wrong when two calls legitimately share them -- both then
    resolved to the same entry, so blessing one drift silently overwrote
    it with the *other* call's output instead of accepting a real change.
    Matching among only the candidates that share this exact args+env,
    keyed by how many of them this session has already claimed, gives
    same-args/env calls their own entry each while leaving every other
    test's resolution untouched.
    """
    nodeid = current_nodeid.get()
    if nodeid is None:
        return None, None
    ident = case_identity(list(args), env)
    ident_key = (nodeid, json.dumps(ident, sort_keys=True))
    with _lock:
        if HARVEST:
            seen_bases.add(_base_test(nodeid + "#0"))
        occurrence = _ident_occurrence.get(ident_key, 0)
        _ident_occurrence[ident_key] = occurrence + 1
    candidates = [
        (k, c) for k, c in _by_nodeid().get(_nodekey(nodeid), [])
        if c["args"] == ident["args"] and c["env"] == ident["env"]
    ]
    if not candidates:
        if HARVEST:
            with _lock:
                unmatched_calls.append((nodeid, {
                    **ident,
                    **result_record(result.returncode, result.stdout, result.stderr),
                }))
        return None, None
    # A call beyond how many times this exact args+env was harvested (a
    # test issuing more repeats today than it did at harvest time) keeps
    # resolving to the last candidate, matching the pre-fix behaviour of
    # always finding *some* entry rather than going unmatched.
    key, stored = candidates[min(occurrence, len(candidates) - 1)]
    if HARVEST:
        with _lock:
            matched_keys.add(key)
    message = compare(key, stored, args, env, result)
    if message:
        flag(key, message, stored, args, env, result, blessed)
    return key, message


def _base_test(key: str) -> str:
    """`dir/file.py::test[id]#n` -> `file.py::test` (parameter id, ordinal
    and suite dir dropped): the test function a stored entry belongs to."""
    return _nodekey(key.rsplit("#", 1)[0]).split("[", 1)[0]


def write_harvest() -> None:
    """`PORTUALE_CORPUS_HARVEST=1`, run over the *whole* suite: rebuild the
    entries that went stale. A stored key no call matched is an orphan
    (its parametrize id or args changed, so it silently checks nothing) and
    is dropped; the calls of the test functions that had orphans and found
    no entry are recorded afresh from the current Rust output. So is a call
    that follows a rename: its test has no stored entry at all and its
    args+env equal those of a dropped orphan whose test function no longer
    runs. Entries that were matched,
    and calls of every other test (including tests added after the
    harvest, which pin their output in the test body), are left as they
    are. The
    result is a snapshot of Rust, not an agreement with the Python
    reference."""
    if not HARVEST:
        return
    cases = dict(_contract())
    orphans = [k for k in cases if k not in matched_keys]
    stale_tests = {_base_test(k) for k in orphans}
    orphan_idents = {
        json.dumps({"args": cases[k]["args"], "env": cases[k]["env"]}, sort_keys=True)
        for k in orphans
        if _base_test(k) not in seen_bases
    }
    for k in orphans:
        del cases[k]
    stored_nodeids = {_nodekey(k.rsplit("#", 1)[0]) for k in cases}
    ordinals: dict[str, int] = {}
    added = 0
    for nodeid, record in unmatched_calls:
        renamed = (
            _nodekey(nodeid) not in stored_nodeids
            and json.dumps({"args": record["args"], "env": record["env"]}, sort_keys=True)
            in orphan_idents
        )
        if _base_test(nodeid + "#0") not in stale_tests and not renamed:
            continue
        n = ordinals.get(nodeid, 0)
        ordinals[nodeid] = n + 1
        cases[f"{nodeid}#{n}"] = record
        added += 1
    save(CONTRACT_CORPUS, cases)
    print(f"corpus harvest: dropped {len(orphans)} orphan(s), recorded {added} call(s)")


def write_blessed() -> None:
    if not BLESS:
        return
    # Start from the file as it is now, never from the copy loaded at the
    # session start: another xdist worker may have blessed rows since.
    if blessed:
        with _corpus_dir_lock(CONTRACT_CORPUS):
            cases = load(CONTRACT_CORPUS)
            cases.update(blessed)
            save(CONTRACT_CORPUS, cases)
    if blessed_expanded:
        with _corpus_dir_lock(EXPANDED_CORPUS):
            cases = load(EXPANDED_CORPUS)
            cases.update(blessed_expanded)
            save(EXPANDED_CORPUS, cases)
