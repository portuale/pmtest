"""Backlog #1296: EAPI 9 keeps the PMS-defined variables unexported.

PMS 11.1 (`ebuild-env-vars.tex`, `sec:ebuild-env-vars`, table
`tab:export-vars`) says EAPIs 0-8 export the defined variables and EAPI 9
does not; `SYSROOT`, `ESYSROOT`, `BROOT`, `TMPDIR` and `HOME` stay always
exported.  PMS 7.4 (`ebuild-vars.tex`, Magic ebuild-defined variables) and
PMS 5.3.2 (`profile-variables.tex`, Specific variables and their meanings)
apply the same rule, including the `USE_EXPAND` names and their
`USE_EXPAND_VALUES_<v>` companions.  Portage 327efffc9 on `g16_env 9`
(atlas row 90, 2026-12-26) shows `D`, `ED`, `ROOT`, `EROOT`, `USE` and the
others as `declare -r`/`declare --` (set, not exported), while `SYSROOT`,
`ESYSROOT`, `BROOT`, `HOME` and an ordinary `MYENVD` stay exported.

The opposite EAPI 8 control keeps the same variables exported.
"""

import hashlib
import os
import subprocess

import pytest

CATEGORY = "dev-libs"
NAME = "p1296eapi9"
PMS_VARS = (
    "D",
    "ED",
    "ROOT",
    "EROOT",
    "USE",
    "P",
    "PF",
    "PN",
    "PV",
    "PR",
    "PVR",
    "CATEGORY",
    "WORKDIR",
    "T",
    "A",
    "EBUILD_PHASE",
    "EBUILD_PHASE_FUNC",
    "MERGE_TYPE",
    "REPLACING_VERSIONS",
    "ARCH",
    "USE_EXPAND",
    "VIDEO_CARDS",
)
ALWAYS_EXPORTED = ("SYSROOT", "ESYSROOT", "BROOT", "HOME")

SETUP = (
    "pkg_setup() {\n"
    f'\tfor v in {" ".join(PMS_VARS)}; do\n'
    '\t\tif compgen -e | grep -qx "$v"; then echo "EXP $v"; else echo "NOEXP $v"; fi\n'
    '\t\tif [ -n "${!v+x}" ]; then echo "SET $v"; else echo "UNSET $v"; fi\n'
    "\tdone\n"
    f'\tfor v in {" ".join(ALWAYS_EXPORTED)}; do\n'
    '\t\tif compgen -e | grep -qx "$v"; then echo "EXP $v"; else echo "NOEXP $v"; fi\n'
    "\tdone\n"
    '\tif compgen -e | grep -qx MYENVD; then echo "EXP MYENVD"; else echo "NOEXP MYENVD"; fi\n'
    '\techo "D=${D}"\n'
    '\techo "USE=${USE}"\n'
    '\techo "P=${P}"\n'
    '\techo "MYENVD=${MYENVD-unset}"\n'
    "}\n"
)


def _write_ebuild(repo, eapi):
    pf = f"{NAME}-1"
    text = (
        f'EAPI={eapi}\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'IUSE="foo video_cards_y"\n'
        f"S=${{WORKDIR}}\n{SETUP}"
    )
    pkg_dir = repo / CATEGORY / NAME
    pkg_dir.mkdir(parents=True, exist_ok=True)
    path = pkg_dir / f"{pf}.ebuild"
    path.write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=setup\nDESCRIPTION={pf}\nEAPI={eapi}\n"
        'IUSE="foo video_cards_y"\nKEYWORDS=amd64\nSLOT=0\n'
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )
    return path


def _scenario(tmp_path, eapi):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir(parents=True)
    (repo / "profiles/repo_name").write_text("t1296\n")
    (repo / "profiles/categories").write_text(f"{CATEGORY}\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE="foo"\n'
        'USE_EXPAND="VIDEO_CARDS"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1296\n\n[t1296]\nlocation = {repo}\n"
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
    (root / "etc").mkdir(parents=True)
    (root / "etc/profile.env").write_text("export MYENVD='envd'\n")
    (root / "var/lib/portage").mkdir(parents=True)
    (root / "var/lib/portage/world").write_text("")

    ebuild = _write_ebuild(repo, eapi)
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
    return ebuild, env


def _ebuild_setup(ebuild_binary, ebuild, env):
    run = subprocess.run(
        [str(ebuild_binary), str(ebuild), "setup"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    return run.returncode, run.stdout + run.stderr


def test_eapi9_does_not_export_pms_variables(ebuild_binary, tmp_path):
    ebuild, env = _scenario(tmp_path, "9")
    rc, out = _ebuild_setup(ebuild_binary, ebuild, env)
    assert rc == 0, out
    for var in PMS_VARS:
        assert f"NOEXP {var}" in out, f"{var} must stay unexported\n{out}"
        assert f"SET {var}" in out, f"{var} must stay a shell variable\n{out}"
    for var in ALWAYS_EXPORTED:
        assert f"EXP {var}" in out, f"{var} stays exported\n{out}"
    assert "EXP MYENVD" in out, out
    assert "MYENVD=envd" in out, out
    assert "P=p1296eapi9-1" in out, out
    assert "D=" in out and "unset" not in out.split("D=")[1].splitlines()[0], out


def test_eapi8_still_exports_the_same_variables(ebuild_binary, tmp_path):
    """Opposite: EAPI 8 keeps the PMS variables exported."""
    ebuild, env = _scenario(tmp_path, "8")
    rc, out = _ebuild_setup(ebuild_binary, ebuild, env)
    assert rc == 0, out
    for var in PMS_VARS:
        assert f"EXP {var}" in out, f"{var} exported in EAPI 8\n{out}"
        assert f"SET {var}" in out, f"{var} set in EAPI 8\n{out}"
    for var in ALWAYS_EXPORTED:
        assert f"EXP {var}" in out, out
    assert "EXP MYENVD" in out, out


def test_unwritable_extra_source_file_warns_and_phase_runs(ebuild_binary, tmp_path):
    """A failed write of the EAPI 9 extra-source file must not silently leave
    the PMS variables exported: portuale warns and the phase still runs."""
    ebuild, env = _scenario(tmp_path, "9")
    text = ebuild.read_text().replace(
        "pkg_setup() {\n",
        "pkg_setup() {\n\tmkdir -p \"${T}/.portage-ebuild-extra-source-unpack\" || die\n",
    ) + '\nsrc_unpack() { echo ran > "${T}/unpack-ran"; }\n'
    ebuild.write_text(text)
    cache = (
        tmp_path
        / "repo/metadata/md5-cache"
        / CATEGORY
        / f"{NAME}-1"
    )
    cache.write_text(
        cache.read_text().replace(
            next(
                line
                for line in cache.read_text().splitlines()
                if line.startswith("_md5_=")
            ),
            f"_md5_={hashlib.md5(text.encode()).hexdigest()}",
        )
    )
    run = subprocess.run(
        [str(ebuild_binary), str(ebuild), "unpack"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
        stdin=subprocess.DEVNULL,
        timeout=120,
    )
    out = run.stdout + run.stderr
    assert run.returncode == 0, out
    assert ".portage-ebuild-extra-source-unpack" in out, out
    assert "keeping PMS variables exported" in out, out
    marker = tmp_path / "pt/portage" / CATEGORY / f"{NAME}-1/temp/unpack-ran"
    assert marker.read_text() == "ran\n", out
