"""Small random trees, and a check that a plan keeps every dependency.

`check(seed, ...)` builds one case, asks for a plan and applies it to a model of
the installed packages. It returns `None` when the plan is sound or refused, and
a text that says what the plan leaves unmet otherwise. To try more cases than
the suite does:

    python random_trees.py [--use] [--host] /path/to/emerge FIRST LAST [emerge options]

With `--use` the packages have a flag, and some dependencies ask for it. With
`--host` the plan is for a root that is not the running one: build dependencies
must be met in the running root, which has packages of its own.
"""

import random
import re
import sys
import tempfile
from pathlib import Path

from playground_support import Playground

NAMES = ["a", "b", "c", "d", "e"]
OPTIONS = ("-uD", "--with-bdeps=y")
ATOM = re.compile(r"(<|>=|=|)dev-libs/([a-e])(?:-(\d))?(?::0/(\d)=|:=)?(?:\[(-?)foo\])?")
ROW = re.compile(r"\[(\w+)[^\]]*\] dev-libs/([a-e])-(\d)(.*)")


def met(atom, installed):
    """Whether `installed` (name -> version, dependencies, flag) satisfies `atom`."""
    op, name, wanted, sub_slot, off = ATOM.fullmatch(atom).groups()
    if name not in installed:
        return False
    version = installed[name][0]
    if op == "<" and version >= int(wanted):
        return False
    if op == ">=" and version < int(wanted):
        return False
    if op == "=" and version != int(wanted):
        return False
    if off is not None and installed[name][2] == bool(off):
        return False
    return sub_slot is None or int(sub_slot) == version


def _bound(atom, installed):
    """`:=` as the installed-package database records it; None when not installed."""
    if ":=" not in atom:
        return atom
    name = ATOM.fullmatch(atom)[2]
    return atom.replace(":=", f":0/{installed[name][0]}=") if name in installed else None


def _random_atom(rng, name, key, use):
    atom = _random_version(rng, name, key)
    return atom + rng.choice(["", "", "[foo]", "[-foo]"]) if use else atom


def _random_version(rng, name, key):
    kind = rng.random()
    if kind < 0.5 and key != "BDEPEND":
        return f"dev-libs/{name}:="
    if kind < 0.7:
        return f"dev-libs/{name}"
    if kind < 0.85:
        return f"<dev-libs/{name}-2"
    return f">=dev-libs/{name}-{rng.choice([1, 2])}"


def random_tree(rng, use=False):
    """One or two versions of each name; a package needs only later names."""
    tree = {}
    for index, name in enumerate(NAMES):
        for version in range(1, rng.choice([2, 3, 3])):
            metadata = {"EAPI": "8", "SLOT": f"0/{version}"}
            if use:
                metadata["IUSE"] = rng.choice(["foo", "+foo"])
            for key in ("RDEPEND", "BDEPEND", "DEPEND"):
                atoms = [_random_atom(rng, n, key, use) for n in NAMES[index + 1:] if rng.random() < 0.3]
                if atoms:
                    metadata[key] = " ".join(atoms)
            tree[name, version] = metadata
    return tree


def random_root(rng, tree, use=False):
    """Installed packages whose runtime dependencies all hold."""
    installed = {}
    for name in reversed(NAMES):
        versions = [v for n, v in tree if n == name]
        if rng.random() < 0.3 or not versions:
            continue
        version = rng.choice(versions)
        atoms = [_bound(a, installed) for a in tree[name, version].get("RDEPEND", "").split()]
        if all(a and met(a, installed) for a in atoms):
            installed[name] = (version, atoms, use and rng.random() < 0.5)
    return installed


def _records(installed, tree):
    return {
        f"dev-libs/{name}-{version}": {
            **tree[name, version],
            "RDEPEND": " ".join(atoms),
            "USE": "foo" if flag else "",
        }
        for name, (version, atoms, flag) in installed.items()
    }


def _needed(roots, after, tree):
    """The packages `roots` lead to, build dependencies included."""
    todo, seen = list(roots), set()
    while todo:
        name = todo.pop()
        if name not in seen and name in after:
            seen.add(name)
            version, atoms, _ = after[name]
            build = [tree[name, version].get(key, "") for key in ("BDEPEND", "DEPEND")]
            todo += [ATOM.fullmatch(atom)[2] for atom in (*atoms, *" ".join(build).split())]
    return seen


def _unmet(plan, tree, installed, roots, host=None):
    """The first dependency the plan's rows leave unmet, build order included.
    `host`: what the running root has, when it is another one."""
    after = dict(installed)
    builders = after if host is None else dict(host)
    for line in plan.splitlines():
        if not (row := ROW.match(line)):
            continue
        name, version = row[2], int(row[3])
        for key in ("BDEPEND", "DEPEND"):
            for atom in tree[name, version].get(key, "").split():
                if not met(atom, builders):
                    return f"{name}-{version} is built without its {key} {atom}"
        flag = re.search(r'USE="[^"]*(?<!-)foo', row[4]) is not None
        place = builders if re.search(r" to \S+/host( |$)", row[4]) else after
        place[name] = (version, tree[name, version].get("RDEPEND", "").split(), flag)
    orphaned = _needed(roots, installed, tree) - _needed(roots, after, tree)
    for name, (version, atoms, _) in after.items():
        # A package that only replaced packages needed may break, if the plan says so.
        if name in orphaned and f"\n  dev-libs/{name}-{version}: its dependency" in plan:
            continue
        for atom in atoms:
            if not met(atom, after):
                return f"{name}-{version} ends without its RDEPEND {atom}"
    for name, (version, atoms, _) in ({} if host is None else builders).items():
        for atom in atoms:
            if not met(atom, builders):
                return f"{name}-{version} of the running root ends without its RDEPEND {atom}"
    return None


def check(seed, emerge, base, options=OPTIONS, use=False, two_roots=False):
    """What is wrong with the plan of case `seed`, or None."""
    rng = random.Random(seed)
    tree = random_tree(rng, use)
    installed = random_root(rng, tree, use)
    world = [f"dev-libs/{n}" for n in installed if rng.random() < 0.8]
    # Without a world nothing says what the user wants to keep.
    if not world:
        return None
    asked = [f"dev-libs/{n}" for n in NAMES if rng.random() < 0.15 and (n, 1) in tree]
    host = random_root(rng, tree, use) if two_roots else None
    playground = Playground(
        base,
        emerge,
        ebuilds={f"dev-libs/{n}-{v}": metadata for (n, v), metadata in tree.items()},
        installed=_records(installed, tree),
        world=world,
        host=_records(host, tree) if two_roots else None,
    )
    if two_roots:
        host_world = playground.host / "var/lib/portage/world"
        host_world.parent.mkdir(parents=True)
        # Never empty: without a world nobody is protected.
        host_world.write_text("".join(f"dev-libs/{n}\n" for n in host) or "dev-libs/a\n")
    run = playground.run("--pretend", *(["--verbose"] if use else []), *options, "@world", *asked)
    if run.returncode not in (0, 1) or "panicked" in run.out:
        return f"exit status {run.returncode}: {run.out}"
    wrong = None if run.returncode else _unmet(run.out, tree, installed, [a.split("/")[1] for a in world + asked], host)
    return wrong and f"{wrong}\nrequest: @world {asked}, world: {world}\ninstalled: {installed}, running root: {host}\n{tree}\n{run.out}"


def main(emerge, first, last, *options, **kind):
    failed = 0
    for seed in range(int(first), int(last)):
        with tempfile.TemporaryDirectory() as base:
            if wrong := check(seed, emerge, Path(base), options or OPTIONS, **kind):
                failed += 1
                print(f"== {seed}: {wrong}\n")
    print(f"{failed} unsound plans")
    return failed != 0


if __name__ == "__main__":
    arguments = sys.argv[1:]
    kinds = {"--use": "use", "--host": "two_roots"}
    chosen = {kinds[a]: True for a in arguments if a in kinds}
    sys.exit(main(*(a for a in arguments if a not in kinds), **chosen))
