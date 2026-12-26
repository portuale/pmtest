"""Backlog #1338: an env.d `PATH` without `/usr/bin` breaks later builds.

After a package installed `/etc/env.d/50p` with `PATH="/opt/bin"`, a later
merge failed in Portuale with "spawning real bash ... failed: No such file
or directory" (atlas `g19_path opt-only`, 2026-12-24 step 1) while Portage
327efffc9 finished rc 0 with the basic tool directories still on the phase
`PATH`. The charter's healthy-installation goal requires every build to keep
the basic tool directories (`/usr/bin`, `/bin`) on its `PATH` alongside the
env.d entries.

The control keeps an env.d `PATH` that already names the basic directories:
their order survives and no entry is duplicated.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import (
    CATEGORY,
    _emerge,
    _installed,
    _scenario,
)
from test_1325_env_d_colon_and_space_separated import envd_ebuild


def _build_pkg(repo, name):
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        "S=${WORKDIR}\n"
        'src_compile() { printf "%s\\n" "$PATH" > compile-path; }\n'
        "src_install() {\n"
        '\tdodir /usr/share/x\n'
        '\tcp compile-path "${ED}/usr/share/x/path"\n'
        '\techo y > y\n'
        '\tinsinto /usr/share/x\n'
        '\tdoins y\n'
        "}\n"
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=compile install\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path, emerge_binary, path_value):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    envd_ebuild(repo, "p1338e", {"50p": f'PATH="{path_value}"'})
    _build_pkg(repo, "p1338pl")
    write_repo_categories(repo)
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1338e-1")
    assert rc == 0, out
    return root, env


def test_a_later_build_keeps_the_basic_tool_directories(emerge_binary, tmp_path):
    root, env = _setup(tmp_path, emerge_binary, "/opt/bin")
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1338pl-1")
    assert rc == 0, out
    assert _installed(root, "p1338pl-1"), out
    assert (root / "usr/share/x/y").read_text() == "y\n", out
    entries = (root / "usr/share/x/path").read_text().strip().split(":")
    assert "/opt/bin" in entries, entries
    assert "/usr/bin" in entries, entries
    assert "/bin" in entries, entries


def test_an_env_d_path_with_the_basic_directories_keeps_its_order(
    emerge_binary, tmp_path
):
    root, env = _setup(tmp_path, emerge_binary, "/opt/bin:/usr/bin:/bin")
    rc, out = _emerge(emerge_binary, env, "--oneshot", "--nodeps", f"={CATEGORY}/p1338pl-1")
    assert rc == 0, out
    entries = (root / "usr/share/x/path").read_text().strip().split(":")
    assert entries.index("/opt/bin") < entries.index("/usr/bin") < entries.index("/bin"), entries
    assert entries.count("/opt/bin") == 1, entries
    assert entries.count("/usr/bin") == 1, entries
    assert entries.count("/bin") == 1, entries
