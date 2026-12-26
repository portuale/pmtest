"""Backlog #1150: `package.env` applies `PORTAGE_ELOG_*` per package.

Portage 327efffc9 `lib/portage/package/ebuild/config.py::setcpv` reads
matching `package.env` env files into the `pkg` config layer, and
`lib/portage/elog/__init__.py::elog_process(cpv, mysettings)` reads
`PORTAGE_ELOG_SYSTEM` and `PORTAGE_ELOG_CLASSES` from that per-package
settings object. Portuale kept the run-wide resolved values for every
package.

The opposite keeps the default for packages the atom does not match.

Temporary roots and a generated repository. The oracle is the exit status,
the `Messages for package` blocks and the saved elog files.
"""

import hashlib

from conftest import write_repo_categories
from test_1073_uninstall_rows_are_executed import CATEGORY, _emerge, _scenario


def _write_ebuild(repo, name, version):
    pf = f"{name}-{version}"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        f'pkg_postinst() {{ elog "{name} log line"; ewarn "{name} warn line"; }}\n'
        "src_install() {\n"
        '\tdodir /usr/share/${PN}\n'
        '\techo x > "${ED}/usr/share/${PN}/v" || die\n'
        "}\n"
    )
    pkg_dir = repo / CATEGORY / name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / f"{pf}.ebuild").write_text(text)
    cache_dir = repo / "metadata/md5-cache" / CATEGORY
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / pf).write_text(
        f"DEFINED_PHASES=install postinst\nDESCRIPTION={pf}\nEAPI=8\n"
        f"KEYWORDS=amd64\nSLOT=0\n_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _setup(tmp_path):
    root, env = _scenario(tmp_path)
    repo = tmp_path / "repo"
    _write_ebuild(repo, "p1150a", "1")
    _write_ebuild(repo, "p1150b", "1")
    write_repo_categories(repo)
    cfg = tmp_path / "cfg"
    (cfg / "etc/portage/env").mkdir(parents=True, exist_ok=True)
    return root, env, cfg


def _write_package_env(cfg, env_line, atom):
    (cfg / "etc/portage/env/p1150env").write_text(env_line)
    (cfg / "etc/portage/package.env").write_text(f"{atom} p1150env\n")


def _block(out, cpv):
    marker = f"Messages for package {cpv}"
    at = out.find(marker)
    if at < 0:
        return ""
    nxt = out.find("Messages for package", at + len(marker))
    return out[at:] if nxt < 0 else out[at:nxt]


def test_package_env_elog_classes_applies_per_package(emerge_binary, tmp_path):
    _, env, cfg = _setup(tmp_path)
    _write_package_env(cfg, 'PORTAGE_ELOG_CLASSES="warn"\n', f"{CATEGORY}/p1150a")
    rc, out = _emerge(
        emerge_binary,
        env,
        "--color=n",
        f"={CATEGORY}/p1150a-1",
        f"={CATEGORY}/p1150b-1",
    )
    assert rc == 0, out
    a = _block(out, f"{CATEGORY}/p1150a-1")
    b = _block(out, f"{CATEGORY}/p1150b-1")
    assert "p1150a log line" not in a, out
    assert "p1150a warn line" in a, out
    assert "p1150b log line" in b, out


def test_package_env_elog_system_applies_per_package(emerge_binary, tmp_path):
    root, env, cfg = _setup(tmp_path)
    _write_package_env(cfg, 'PORTAGE_ELOG_SYSTEM="save"\n', f"{CATEGORY}/p1150a")
    rc, out = _emerge(
        emerge_binary,
        env,
        "--color=n",
        f"={CATEGORY}/p1150a-1",
        f"={CATEGORY}/p1150b-1",
    )
    assert rc == 0, out
    assert f"Messages for package {CATEGORY}/p1150a-1" not in out, out
    assert f"Messages for package {CATEGORY}/p1150b-1" in out, out
    saved = list((root / "var/log/portuale/elog").glob("dev-libs:p1150a-1:*.log"))
    assert saved, sorted((root / "var/log/portuale/elog").iterdir())
    assert "p1150a log line" in saved[0].read_text()


def test_package_env_for_another_atom_leaves_the_default(emerge_binary, tmp_path):
    """Opposite: a package.env entry for another atom does not filter this one."""
    _, env, cfg = _setup(tmp_path)
    _write_package_env(cfg, 'PORTAGE_ELOG_CLASSES="warn"\n', f"{CATEGORY}/other")
    rc, out = _emerge(emerge_binary, env, "--color=n", f"={CATEGORY}/p1150a-1")
    assert rc == 0, out
    a = _block(out, f"{CATEGORY}/p1150a-1")
    assert "p1150a log line" in a, out
    assert "p1150a warn line" in a, out
