"""Backlog #1388: install-time build-log QA notices are printed.

Portage 327efffc9 (the atlas's pinned tree), `lib/portage/package/ebuild/
doebuild.py`, `_check_build_log`, called from `_emerge/EbuildPhase.py`
after a successful `install` phase:

- `^configure: WARNING: [Uu]nrecognized options: (.*)` prints
  `QA Notice: Unrecognized configure options:` followed by the options
  split on `, `.
- `^g?make\\[\\d+\\]: warning: jobserver unavailable:` prints
  `QA Notice: make jobserver unavailable:` followed by the matching line.

The atlas fixture `g23_qa` (2026-12-25) recorded both notices from Portage
while portuale printed neither. The control build has non-matching
warnings and stays silent.

Temporary roots and a generated repository. The oracle is the exit
status, the notice lines and the installed file.
"""

import hashlib
import os
import subprocess

from conftest import write_repo_categories

CATEGORY = "dev-libs"
NAME = "p1388qa"
ATOM = f"={CATEGORY}/{NAME}-1"


def _write_ebuild(repo, configure_body, prelude=""):
    pf = f"{NAME}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        f'{prelude}'
        'S="${WORKDIR}"\n'
        f'src_configure() {{ {configure_body}; }}\n'
        'src_compile() { :; }\n'
        'src_install() {\n'
        '\tinsinto /usr/s\n'
        '\techo install >x\n'
        '\tdoins x\n'
        '}\n'
    )
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=configure compile install\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)


def _scenario(tmp_path, configure_body, prelude=""):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1388\n")
    (repo / "profiles/categories").write_text(f"{CATEGORY}\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1388\n\n[t1388]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{tmp_path / "pkgdir"}"\n'
        'FEATURES="-news -binpkg-multi-instance -network-sandbox -ipc-sandbox '
        '-pid-sandbox -usersandbox -userpriv -sandbox"\n'
        'PORTAGE_COMPRESS=""\n'
    )
    for name in ("pt", "dist", "pkgdir"):
        (tmp_path / name).mkdir()
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    _write_ebuild(repo, configure_body, prelude)

    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_RUNNING_ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    env.pop("PORTAGE_BINHOST", None)
    return root, env


def _emerge(emerge_binary, env, atom):
    run = subprocess.run(
        [str(emerge_binary), "--color=n", "--quiet-build=n", atom],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def test_unrecognized_configure_options_and_jobserver_are_reported(
    emerge_binary, tmp_path
):
    root, env = _scenario(
        tmp_path,
        'echo "configure: WARNING: unrecognized options: --disable-zzz"; '
        'echo "make[1]: warning: jobserver unavailable: using -j1."',
    )
    rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 0, out
    assert "QA Notice: Unrecognized configure options:" in out, out
    assert "--disable-zzz" in out, out
    assert "QA Notice: make jobserver unavailable:" in out, out
    assert "make[1]: warning: jobserver unavailable: using -j1." in out, out
    assert (root / "usr/s/x").read_text() == "install\n", out


def test_non_matching_configure_warnings_are_silent(emerge_binary, tmp_path):
    """Opposite: lines that do not match the two patterns print nothing."""
    root, env = _scenario(
        tmp_path,
        'echo "configure: WARNING: something else"; '
        'echo "make[1]: warning: unrelated"',
    )
    rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 0, out
    assert "QA Notice: Unrecognized configure options:" not in out, out
    assert "QA Notice: make jobserver unavailable:" not in out, out
    assert (root / "usr/s/x").read_text() == "install\n", out


def test_invalid_qa_configure_options_pattern_warns_and_build_continues(
    emerge_binary, tmp_path
):
    """A QA_CONFIGURE_OPTIONS pattern Rust's regex refuses (Python look-ahead
    is legal there) must not fail the install: warn, ignore the filter, and
    still print the configure notice."""
    root, env = _scenario(
        tmp_path,
        'echo "configure: WARNING: unrecognized options: --disable-zzz"',
        prelude="QA_CONFIGURE_OPTIONS='^(?=.*--disable-zzz).*$'\n",
    )
    rc, out = _emerge(emerge_binary, env, ATOM)
    assert rc == 0, out
    assert "QA_CONFIGURE_OPTIONS" in out, out
    assert "QA Notice: Unrecognized configure options:" in out, out
    assert "--disable-zzz" in out, out
    assert (root / "usr/s/x").read_text() == "install\n", out
