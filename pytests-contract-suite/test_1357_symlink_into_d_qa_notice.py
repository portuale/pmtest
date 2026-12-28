"""Backlog #1357: a symlink whose target is inside `${D}` is reported and fixed.

Expected behaviour from Portage (`dbapi/vartree.py`, `dblink.mergeme` and
`util/movefile.py`): for an EAPI that rewrites symlinks (`eapi.py`,
`eapi_rewrites_symlinks`: EAPI 8 and older) an absolute symlink pointing to
`${D}/usr/share/t` prints `QA Notice: Absolute symlink ... points to ...
inside the image directory.` and its recorded target loses the image prefix.
The atlas fixture `g17_types` (`dlink7`, EAPI 7) records that notice and
`CONTENTS` `sym /usr/share/l -> /usr/share/t` under Portage 327efffc9.

Temporary roots and a generated repository. The oracle is the printed notice,
the installed link and the installed `CONTENTS`.
"""

import hashlib
import os
import subprocess

from conftest import write_repo_categories

CATEGORY = "dev-libs"
INTO_D_BODY = (
    'src_install() {\n'
    '\tdodir /usr/share\n'
    '\techo 1 > "${ED}/usr/share/t"\n'
    '\tln -s "${ED}/usr/share/t" "${ED}/usr/share/l"\n'
    '}\n'
)
NORMAL_LINK_BODY = (
    'src_install() {\n'
    '\tdodir /usr/share\n'
    '\techo 1 > "${ED}/usr/share/t"\n'
    '\tln -s /usr/share/t "${ED}/usr/share/l"\n'
    '}\n'
)


def _write_ebuild(repo, pn, body, eapi="7"):
    pf = f"{pn}-1"
    text = (
        f'EAPI={eapi}\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n' + body
    )
    pkg = repo / CATEGORY / pn
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        "DEFINED_PHASES=install\n"
        f"DESCRIPTION={pf}\nEAPI={eapi}\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _scenario(tmp_path, pn, body, eapi="7"):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1357\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1357\n\n[t1357]\nlocation = {repo}\n"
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
    _write_ebuild(repo, pn, body, eapi=eapi)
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


def test_symlink_into_d_is_reported_and_shortened(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1357d", INTO_D_BODY)
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1357d-1")
    assert rc == 0, out
    assert "QA Notice: Absolute symlink" in out, out
    assert "inside the image directory" in out, out
    link = root / "usr/share/l"
    assert link.is_symlink(), out
    assert os.readlink(link) == "/usr/share/t", os.readlink(link)
    contents = (
        root / "var/db/pkg" / CATEGORY / "p1357d-1/CONTENTS"
    ).read_text()
    assert "sym /usr/share/l -> /usr/share/t" in contents, contents


def test_an_ordinary_absolute_symlink_is_left_alone(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1357ok", NORMAL_LINK_BODY)
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1357ok-1")
    assert rc == 0, out
    assert "inside the image directory" not in out, out
    link = root / "usr/share/l"
    assert os.readlink(link) == "/usr/share/t", os.readlink(link)
    contents = (
        root / "var/db/pkg" / CATEGORY / "p1357ok-1/CONTENTS"
    ).read_text()
    assert "sym /usr/share/l -> /usr/share/t" in contents, contents


def test_the_notice_is_kept_for_the_elog_modules(emerge_binary, tmp_path):
    """`PORTAGE_ELOG_SYSTEM=save` keeps it; the terminal shows it as an ebuild's own."""
    _, env = _scenario(tmp_path, "p1357c", INTO_D_BODY)
    env["PORTAGE_ELOG_SYSTEM"] = "save:qa"
    env["PORTAGE_LOGDIR"] = str(tmp_path / "log")
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1357c-1")
    assert rc == 0, out
    assert " * QA Notice: Absolute symlink" in out, out
    kept = "".join(p.read_text() for p in (tmp_path / "log/elog").rglob("*") if p.is_file())
    assert "QA: install" in kept and "QA Notice: Absolute symlink" in kept, kept
