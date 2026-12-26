"""Backlog #1360: a same-version reinstall keeps the two environments apart.

Reinstalling `dev-libs/p1360-1` runs the old instance's `pkg_prerm` and
`pkg_postrm` in the old instance's saved environment and everything else
(`pkg_preinst`, `pkg_postinst`) in the new one; the installed database
records the new one.

Expected values:
- Portage 327efffc9 `lib/portage/package/ebuild/doebuild.py`,
  `doebuild_environment`: `PORTAGE_BUILDDIR` is
  `$PORTAGE_TMPDIR/portage/._unmerge_/$CATEGORY/$PF` for `unmerge`, `prerm`,
  `postrm` and `cleanrm`, and `$PORTAGE_TMPDIR/portage/$CATEGORY/$PF`
  otherwise, "since package {pre,post}inst and {pre,post}rm may overlap".
- Portage's `dblink.treewalk()` clones and resets settings per installed
  instance (`lib/portage/dbapi/vartree.py`), so old hooks see their own
  saved USE and code and new hooks see the new build's.
- portage-atlas scenarios `g24_reinst_use` (row 155) and `g24_reinst`, run
  against Portage 327efffc9 on 2026-12-25/26: after the USE-change reinstall
  Portage's `pkg_postinst` prints `postinst USE_foo=on` and the installed
  database records `foo` in `USE` and in `environment.bz2`; `pkg_prerm` and
  `pkg_postrm` see `T=@/tmp/portage/._unmerge_/dev-libs/a-1/temp` while
  `pkg_preinst`/`pkg_postinst` see `T=@/tmp/portage/dev-libs/a-1/temp`.

Temporary roots and a generated repository. The oracle is the files the
hooks write, the paths in `T`, and the installed database.
"""

import bz2
import hashlib
import os
import subprocess

import pytest
from conftest import write_repo_categories

CATEGORY = "dev-libs"
NAME = "p1360"
PF1 = f"{NAME}-1"
PF2 = f"{NAME}-2"
ATOM1 = f"={CATEGORY}/{PF1}"
ATOM2 = f"={CATEGORY}/{PF2}"

USE_BODY = (
    'pkg_preinst() { echo "preinst USE_foo=$(usex foo on off)" > "${T}/state"; }\n'
    'pkg_prerm() { echo "prerm USE_foo=$(usex foo on off) T=${T}" > "${EROOT}/prerm-ran"; '
    'echo clobber-by-old-prerm > "${T}/state"; }\n'
    'pkg_postrm() { echo "postrm T=${T}" > "${EROOT}/postrm-ran"; }\n'
    'pkg_postinst() { echo "postinst USE_foo=$(usex foo on off) '
    'state=$(cat "${T}/state") T=${T}" > "${EROOT}/postinst-ran"; }\n'
)


def _code_body(tag):
    return (
        f'pkg_preinst() {{ SAVED="saved-by-preinst-{tag}"; }}\n'
        f'pkg_prerm() {{ SAVED="clobbered-by-old-prerm"; '
        f'echo "prerm-code={tag} T=${{T}}" > "${{EROOT}}/prerm-ran"; }}\n'
        f'pkg_postrm() {{ echo "postrm-code={tag} T=${{T}}" > "${{EROOT}}/postrm-ran"; }}\n'
        f'pkg_postinst() {{ echo "postinst-code={tag} '
        f'SAVED=${{SAVED-unset}} T=${{T}}" > "${{EROOT}}/postinst-ran"; }}\n'
    )


def _write_ebuild(repo, version, body):
    pf = f"{NAME}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'IUSE="foo"\n'
        "S=${WORKDIR}\n"
        'src_install() { dodir /usr/share/${PN}; '
        'echo ${PV} > "${ED}/usr/share/${PN}/v" || die; }\n'
        f"{body}\n"
    )
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        "DEFINED_PHASES=install preinst prerm postrm postinst\n"
        f"DESCRIPTION={pf}\nEAPI=8\nIUSE=foo\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    write_repo_categories(repo)


def _scenario(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1360\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1360\n\n[t1360]\nlocation = {repo}\n"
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
    env = dict(os.environ)
    env["PORTAGE_CONFIGROOT"] = str(cfg)
    env["ROOT"] = str(root)
    env["PORTAGE_TMPDIR"] = str(tmp_path / "pt")
    env["DISTDIR"] = str(tmp_path / "dist")
    env["PKGDIR"] = str(tmp_path / "pkgdir")
    env["NOCOLOR"] = "yes"
    env.pop("EMERGE_DEFAULT_OPTS", None)
    env.pop("PORTAGE_BINHOST", None)
    return repo, cfg, root, env


def _emerge(emerge_binary, env, *args):
    run = subprocess.run(
        [str(emerge_binary), "--color=n", *args, "--oneshot"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def _unmerge_temp(tmp_path, pf):
    return tmp_path / "pt" / "portage" / "._unmerge_" / CATEGORY / pf / "temp"


def _build_temp(tmp_path, pf):
    return tmp_path / "pt" / "portage" / CATEGORY / pf / "temp"


def _assert_recorded_use(root, pf, expected):
    entry = root / "var/db/pkg" / CATEGORY / pf
    assert (entry / "USE").read_text().split() == [expected]
    saved = bz2.decompress((entry / "environment.bz2").read_bytes()).decode()
    use_lines = [line for line in saved.splitlines() if line.startswith("declare -x USE=")]
    assert use_lines == [f'declare -x USE="{expected}"'], use_lines


@pytest.mark.parametrize("solver", [[], ["--solver=pubgrub"]], ids=["default", "pubgrub"])
def test_reinstall_runs_old_hooks_in_their_environment(
    emerge_binary, tmp_path, solver
):
    repo, cfg, root, env = _scenario(tmp_path)
    _write_ebuild(repo, "1", USE_BODY)
    use_file = cfg / "etc/portage/package.use"
    use_file.write_text(f"{CATEGORY}/{NAME} -foo\n")
    rc, out = _emerge(emerge_binary, env, *solver, ATOM1)
    assert rc == 0, out
    use_file.write_text(f"{CATEGORY}/{NAME} foo\n")
    rc, out = _emerge(emerge_binary, env, *solver, ATOM1)
    assert rc == 0, out

    unmerge_t = _unmerge_temp(tmp_path, PF1)
    build_t = _build_temp(tmp_path, PF1)
    assert (root / "prerm-ran").read_text().strip() == (
        f"prerm USE_foo=off T={unmerge_t}"
    ), out
    assert (root / "postrm-ran").read_text().strip() == (
        f"postrm T={unmerge_t}"
    ), out
    postinst = (root / "postinst-ran").read_text().strip()
    assert postinst == (
        f"postinst USE_foo=on state=preinst USE_foo=on T={build_t}"
    ), postinst
    _assert_recorded_use(root, PF1, "foo")


def test_reinstall_runs_the_new_ebuild_code(emerge_binary, tmp_path):
    repo, cfg, root, env = _scenario(tmp_path)
    _write_ebuild(repo, "1", _code_body("V1"))
    rc, out = _emerge(emerge_binary, env, ATOM1)
    assert rc == 0, out
    _write_ebuild(repo, "1", _code_body("V2"))
    rc, out = _emerge(emerge_binary, env, ATOM1)
    assert rc == 0, out

    unmerge_t = _unmerge_temp(tmp_path, PF1)
    build_t = _build_temp(tmp_path, PF1)
    assert (root / "prerm-ran").read_text().strip() == (
        f"prerm-code=V1 T={unmerge_t}"
    ), out
    assert (root / "postrm-ran").read_text().strip() == (
        f"postrm-code=V1 T={unmerge_t}"
    ), out
    postinst = (root / "postinst-ran").read_text().strip()
    assert postinst == (
        f"postinst-code=V2 SAVED=saved-by-preinst-V2 T={build_t}"
    ), postinst


def test_upgrade_to_a_new_version_keeps_the_new_environment(emerge_binary, tmp_path):
    """Opposite: the atlas `g24_reinst_use` control upgrade still works."""
    repo, cfg, root, env = _scenario(tmp_path)
    _write_ebuild(repo, "1", USE_BODY)
    use_file = cfg / "etc/portage/package.use"
    use_file.write_text(f"{CATEGORY}/{NAME} -foo\n")
    rc, out = _emerge(emerge_binary, env, ATOM1)
    assert rc == 0, out
    use_file.write_text(f"{CATEGORY}/{NAME} foo\n")
    _write_ebuild(repo, "2", USE_BODY)
    rc, out = _emerge(emerge_binary, env, ATOM2)
    assert rc == 0, out

    assert (root / "prerm-ran").read_text().strip() == (
        f"prerm USE_foo=off T={_unmerge_temp(tmp_path, PF1)}"
    ), out
    assert (root / "postrm-ran").read_text().strip() == (
        f"postrm T={_unmerge_temp(tmp_path, PF1)}"
    ), out
    postinst = (root / "postinst-ran").read_text().strip()
    assert postinst == (
        f"postinst USE_foo=on state=preinst USE_foo=on T={_build_temp(tmp_path, PF2)}"
    ), postinst
    assert not (root / "var/db/pkg" / CATEGORY / PF1).exists(), out
    _assert_recorded_use(root, PF2, "foo")
