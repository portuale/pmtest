"""Backlog #1371: the `preinst`/`postinst` QA checks run after those phases.

Expected behaviour from Portage (`doebuild.py`, `_post_phase_cmds`:
`preinst` runs `preinst_sfperms preinst_suid_scan preinst_qa_check`, `postinst`
runs `postinst_qa_check`) and the vendored `bin/postinst-qa-check.d/50xdg-utils`:
a package that installs a `.desktop` file with `MimeType=` and an icon theme
without calling the xdg update helpers still gets `mimeinfo.cache` and
`icon-theme.cache` written by the QA check. The atlas fixture `g24_xdg` run
through Portage 327efffc9 records those two caches under the root.

Temporary roots and a generated repository. The oracle is the files installed
under the root and the exit status.
"""

import hashlib
import os
import subprocess

from conftest import write_repo_categories

CATEGORY = "dev-libs"
XDG_BODY = (
    'src_install() {\n'
    "\tprintf '[Desktop Entry]\\nType=Application\\nName=a\\nExec=a\\nMimeType=text/x-a;\\n' > a.desktop\n"
    '\tinsinto /usr/share/applications; doins a.desktop\n'
    "\techo '[Icon Theme]' > index.theme; insinto /usr/share/icons/hicolor; doins index.theme\n"
    '\tprintf "x" > i.png; insinto /usr/share/icons/hicolor/48x48/apps; doins i.png\n'
    '}\n'
)
PLAIN_BODY = (
    'src_install() {\n'
    '\tdodir /usr/share/doc/p1371plain\n'
    '\techo plain > "${ED}/usr/share/doc/p1371plain/README"\n'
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


def _scenario(tmp_path, pn, body):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1371\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1371\n\n[t1371]\nlocation = {repo}\n"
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


def test_preinst_and_postinst_xdg_checks_create_the_caches(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1371xdg", XDG_BODY)
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1371xdg-1")
    assert rc == 0, out
    mimeinfo = root / "usr/share/applications/mimeinfo.cache"
    assert mimeinfo.is_file(), out
    assert "text/x-a=a.desktop;" in mimeinfo.read_text(), out
    icon_cache = root / "usr/share/icons/hicolor/icon-theme.cache"
    assert icon_cache.is_file(), out
    assert icon_cache.stat().st_size > 0, out


def test_a_package_without_xdg_content_creates_no_cache(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1371plain", PLAIN_BODY)
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1371plain-1")
    assert rc == 0, out
    assert not (root / "usr/share/applications/mimeinfo.cache").exists(), out
    assert not (root / "usr/share/icons/hicolor/icon-theme.cache").exists(), out
