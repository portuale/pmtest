"""Backlog #1370: `FEATURES=fixlafiles` rewrites `.la` files after `src_install`.

Expected behaviour from Portage (`lib/portage/util/lafilefixer.py`,
`rewrite_lafile`; run from `doebuild.py`, `_post_src_install_uid_fix`): a
`.la` file's `dependency_libs` turns each `/usr/lib64/libbar.la` into
`-L/usr/lib64 -lbar`, de-duplicates `-L` and `-l` entries, and `SIZE` is
measured after the rewrite. The atlas fixture `g24_postinstall` gives
`dependency_libs=' -L/usr/lib64 -lbar -lz'` and `SIZE` 165.

Temporary roots and a generated repository. The oracle is the installed `.la`
file, its `SIZE` entry, the installed database and the printed line.
"""

import hashlib
import os
import subprocess

from conftest import write_repo_categories

CATEGORY = "dev-libs"
LA_BODY = (
    'src_install() {\n'
    '\tdodir /usr/lib64\n'
    "\tprintf '%s\\n' \"# libfoo.la - a libtool library file\" \"dlname=''\" "
    "\"library_names=''\" \"old_library='libfoo.a'\" "
    "\"dependency_libs=' -L/usr/lib64 -L/usr/lib64 /usr/lib64/libbar.la -lz -lz'\" "
    "\"installed=yes\" \"libdir='/usr/lib64'\" > \"${ED}/usr/lib64/libfoo.la\"\n"
    '\techo a > "${ED}/usr/lib64/libfoo.a"\n'
    '}\n'
)
CLEAN_LA_BODY = (
    'src_install() {\n'
    '\tdodir /usr/lib64\n'
    "\tprintf '%s\\n' \"# libclean.la - a libtool library file\" \"dlname=''\" "
    "\"library_names=''\" \"old_library=''\" \"dependency_libs=' -lm'\" "
    "\"installed=yes\" \"libdir='/usr/lib64'\" > \"${ED}/usr/lib64/libclean.la\"\n"
    '}\n'
)


def _write_ebuild(repo, pn, body):
    pf = f"{pn}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n' + body
    )
    pkg = repo / CATEGORY / pn
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        "DEFINED_PHASES=install\n"
        f"DESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path, pn, body, features=""):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1370\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1370\n\n[t1370]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\nDISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{tmp_path / "pkgdir"}"\n'
        'FEATURES="-news -binpkg-multi-instance -network-sandbox -ipc-sandbox '
        f'-pid-sandbox -usersandbox -userpriv -sandbox {features}"\n'
        'PORTAGE_COMPRESS=""\n'
    )
    for name in ("pt", "dist", "pkgdir"):
        (tmp_path / name).mkdir()
    _write_ebuild(repo, pn, body)
    write_repo_categories(repo)
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    env.pop("PORTAGE_BINHOST", None)
    env.pop("FEATURES", None)
    return root, env


def _emerge(emerge_binary, env, atom):
    run = subprocess.run(
        [str(emerge_binary), "--oneshot", atom],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
    )
    return run.returncode, run.stdout + run.stderr


def test_fixlafiles_rewrites_the_la_file_and_size(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1370la", LA_BODY)
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1370la-1")
    assert rc == 0, out
    la = root / "usr/lib64/libfoo.la"
    assert la.is_file(), out
    text = la.read_text()
    assert "dependency_libs=' -L/usr/lib64 -lbar -lz'" in text, text
    assert "/usr/lib64/libbar.la" not in text, text
    assert "Fixing .la files" in out, out
    assert "usr/lib64/libfoo.la" in out, out
    size = int((root / "var/db/pkg" / CATEGORY / "p1370la-1/SIZE").read_text())
    expected = sum(
        p.stat().st_size for p in (root / "usr/lib64").iterdir() if p.is_file()
    )
    assert size == expected, (size, expected, out)


def test_a_clean_la_file_is_left_alone(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1370clean", CLEAN_LA_BODY)
    before = None
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1370clean-1")
    assert rc == 0, out
    la = root / "usr/lib64/libclean.la"
    assert la.is_file(), out
    text = la.read_text()
    assert "dependency_libs=' -lm'" in text, text
    assert "Fixing .la files" not in out, out
    size = int((root / "var/db/pkg" / CATEGORY / "p1370clean-1/SIZE").read_text())
    assert size == la.stat().st_size, (size, la.stat().st_size, out)
    del before


def test_fixlafiles_disabled_leaves_the_la_file_untouched(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1370off", LA_BODY, features="-fixlafiles")
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1370off-1")
    assert rc == 0, out
    text = (root / "usr/lib64/libfoo.la").read_text()
    assert "-L/usr/lib64 -L/usr/lib64 /usr/lib64/libbar.la -lz -lz" in text, text
    assert "Fixing .la files" not in out, out
