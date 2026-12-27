"""Backlog #1389: an invalid `.desktop` file gets a QA notice.

Expected behaviour from Portage (`doebuild.py`, `_post_src_install_uid_fix`
and `_merge_desktopfile_error`): a `.desktop` file under an XDG applications
directory is checked with `desktop-file-validate`; a `Type=Nonsense` value
prints `QA Notice: This package installs one or more .desktop files that do
not pass validation.` followed by the sorted validator error lines. The atlas
fixture `g24_postinstall` run through Portage 327efffc9 records that notice
and the `Type` error. The file itself is still installed unchanged.

Temporary roots and a generated repository. The oracle is the printed notice
and the installed `.desktop` file.
"""

import hashlib
import os
import subprocess

from conftest import write_repo_categories

CATEGORY = "dev-libs"
INVALID_BODY = (
    'src_install() {\n'
    "\tprintf '[Desktop Entry]\\nType=Nonsense\\nName=a\\n' > a.desktop\n"
    '\tinsinto /usr/share/applications; doins a.desktop\n'
    '}\n'
)
VALID_BODY = (
    'src_install() {\n'
    "\tprintf '[Desktop Entry]\\nType=Application\\nName=a\\nExec=a\\n' > a.desktop\n"
    '\tinsinto /usr/share/applications; doins a.desktop\n'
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
    (repo / "profiles/repo_name").write_text("t1389\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1389\n\n[t1389]\nlocation = {repo}\n"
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
    env.pop("XDG_DATA_DIRS", None)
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


def test_an_invalid_desktop_file_is_reported(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1389bad", INVALID_BODY)
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1389bad-1")
    assert rc == 0, out
    assert ".desktop files" in out, out
    assert "do not pass validation" in out, out
    assert 'value "Nonsense" for key "Type"' in out, out
    desk = root / "usr/share/applications/a.desktop"
    assert desk.is_file(), out
    assert "Type=Nonsense" in desk.read_text(), out


def test_a_valid_desktop_file_is_silent(emerge_binary, tmp_path):
    root, env = _scenario(tmp_path, "p1389ok", VALID_BODY)
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1389ok-1")
    assert rc == 0, out
    assert "do not pass validation" not in out, out
    assert (root / "usr/share/applications/a.desktop").is_file(), out


def test_invalid_qa_desktop_file_pattern_warns_and_build_continues(
    emerge_binary, tmp_path
):
    """A QA_DESKTOP_FILE pattern Rust's regex refuses (Python look-ahead is
    legal there) must not fail the install: warn, ignore the filter, and
    still validate the desktop file."""
    root, env = _scenario(
        tmp_path,
        "p1389look",
        "QA_DESKTOP_FILE='^(?=.*a).*$'\n" + INVALID_BODY,
    )
    rc, out = _emerge(emerge_binary, env, f"={CATEGORY}/p1389look-1")
    assert rc == 0, out
    assert "QA_DESKTOP_FILE" in out, out
    assert ".desktop files" in out, out
    assert "do not pass validation" in out, out
    assert 'value "Nonsense" for key "Type"' in out, out
    desk = root / "usr/share/applications/a.desktop"
    assert desk.is_file(), out
