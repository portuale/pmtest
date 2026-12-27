"""Shared setup for the quickpkg / unmerge-backup staging tests (#1329, #1330, #1153).

The tests run the package manager as root through `sudo -n` (ownership
assertions need chown), so the suite itself stays unprivileged and every PM
invocation and root-tree inspection goes through sudo.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

CATEGORY = "dev-libs"


def passwordless_sudo():
    sudo = shutil.which("sudo")
    if sudo is None:
        return None
    probe = subprocess.run([sudo, "-n", "true"], capture_output=True, check=False)
    return [sudo, "-n"] if probe.returncode == 0 else None


def require_sudo():
    sudo = passwordless_sudo()
    if sudo is None:
        pytest.skip("passwordless sudo unavailable")
    return sudo


def write_ebuild(repo: Path, name: str, body: str) -> None:
    pf = f"{name}-1"
    text = (
        f'EAPI=8\nDESCRIPTION="{pf}"\nSLOT="0"\nKEYWORDS="amd64"\n'
        'S="${WORKDIR}"\n'
        f"src_install() {{\n{body}\n}}\n"
    )
    pkg = repo / CATEGORY / name
    pkg.mkdir(parents=True, exist_ok=True)
    (pkg / f"{pf}.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache" / CATEGORY
    cache.mkdir(parents=True, exist_ok=True)
    (cache / pf).write_text(
        f"DEFINED_PHASES=install\nDESCRIPTION={pf}\nEAPI=8\nKEYWORDS=amd64\n"
        "SLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )


def _binaries(tmp_path: Path):
    managers = Path(__file__).resolve().parents[1] / "managers"
    if str(managers) not in sys.path:
        sys.path.insert(0, str(managers))
    import registry

    product = Path(registry.applet("emerge")).resolve()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    for name in ("emerge", "ebuild"):
        link = bin_dir / name
        if not link.exists():
            link.symlink_to(product)
    sestante = product.parent / "sestante"
    assert sestante.is_file(), sestante
    return bin_dir / "emerge", sestante


def setup(tmp_path: Path, name: str, body: str, make_conf_extra: str = ""):
    from conftest import write_repo_categories

    sudo = require_sudo()
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    pkgdir = tmp_path / "pkgdir"
    for d in (
        cfg / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
        root / "var/lib/portage",
        root / "var/db/pkg",
        tmp_path / "pt",
        tmp_path / "dist",
        tmp_path / "home",
        tmp_path / "tmp",
        pkgdir,
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("tquickpkg\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\nUSE=""\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = tquickpkg\n\n[tquickpkg]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    # sestante reads the config under ROOT (it has no PORTAGE_CONFIGROOT);
    # share the same files so quickpkg sees the same repo, profile and
    # make.conf as emerge.
    root_cfg = root / "etc/portage"
    root_cfg.mkdir(parents=True)
    for cfg_name in ("make.conf", "repos.conf"):
        (root_cfg / cfg_name).symlink_to(cfg / "etc/portage" / cfg_name)
    (root_cfg / "make.profile").symlink_to(repo / "profiles/default")
    (cfg / "etc/portage/make.conf").write_text(
        f'PORTAGE_TMPDIR="{tmp_path / "pt"}"\n'
        f'DISTDIR="{tmp_path / "dist"}"\n'
        f'PKGDIR="{pkgdir}"\n'
        'FEATURES="-news -binpkg-multi-instance -network-sandbox -ipc-sandbox '
        '-pid-sandbox -usersandbox -userpriv -sandbox"\n'
        'PORTAGE_COMPRESS=""\n'
        'BINPKG_COMPRESS="bzip2"\n'
        + make_conf_extra
    )
    (root / "var/lib/portage/world").write_text("")
    write_ebuild(repo, name, body)
    write_repo_categories(repo)

    env = {
        "PATH": "/usr/sbin:/usr/bin:/sbin:/bin",
        "EMERGE_LOG_DIR": os.environ["EMERGE_LOG_DIR"],
        "HOME": str(tmp_path / "home"),
        "TMPDIR": str(tmp_path / "tmp"),
        "LANG": "C.UTF-8",
        "NOCOLOR": "yes",
        "PORTAGE_CONFIGROOT": str(cfg),
        "PORTAGE_REPOSITORIES": (
            f"[DEFAULT]\nmain-repo = tquickpkg\n\n[tquickpkg]\nlocation = {repo}\n"
        ),
        "ROOT": str(root),
        "PORTAGE_TMPDIR": str(tmp_path / "pt"),
        "DISTDIR": str(tmp_path / "dist"),
        "PKGDIR": str(pkgdir),
        "PMTEST_REPOS_FILTER": "off",
        "CLEAN_DELAY": "0",
        "PORTAGE_LOGDIR": "",
        "PORTUALE_DETERMINISTIC": "1",
    }
    emerge, sestante = _binaries(tmp_path)
    return SimpleNamespace(
        sudo=sudo,
        repo=repo,
        cfg=cfg,
        root=root,
        pkgdir=pkgdir,
        env=env,
        emerge=emerge,
        sestante=sestante,
        name=name,
        atom=f"{CATEGORY}/{name}",
        pf=f"{name}-1",
    )


def run(sc, argv, timeout=300):
    command = [
        *sc.sudo,
        "env",
        *(f"{k}={v}" for k, v in sc.env.items()),
        *map(str, argv),
    ]
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=timeout,
    )
    return result.returncode, result.stdout + result.stderr


def ok(sc, argv, timeout=300):
    rc, out = run(sc, argv, timeout=timeout)
    assert rc == 0, out
    return out


_INSPECT = (
    "import json, os, stat, sys\n"
    "p = sys.argv[1]\n"
    "st = os.lstat(p)\n"
    "attrs = {}\n"
    "if not stat.S_ISLNK(st.st_mode):\n"
    "    for name in os.listxattr(p):\n"
    "        attrs[name] = os.getxattr(p, name).decode('utf-8', 'surrogateescape')\n"
    "print(json.dumps({'mode': stat.S_IMODE(st.st_mode), 'uid': st.st_uid,\n"
    "                  'gid': st.st_gid, 'mtime': int(st.st_mtime),\n"
    "                  'dev': st.st_dev, 'ino': st.st_ino, 'nlink': st.st_nlink,\n"
    "                  'xattrs': attrs}))\n"
)


def inspect(sc, path: Path):
    result = subprocess.run(
        [*sc.sudo, sys.executable, "-c", _INSPECT, str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)


def chown_chmod_mtime_xattr(sc, path: Path, uid, gid, mode, mtime, xattrs=None):
    code = (
        "import os, sys\n"
        "p = sys.argv[1]\n"
        "os.chown(p, int(sys.argv[2]), int(sys.argv[3]))\n"
        "os.chmod(p, int(sys.argv[4]))\n"
        "os.utime(p, (int(sys.argv[5]), int(sys.argv[5])))\n"
        "for spec in sys.argv[6:]:\n"
        "    name, value = spec.split('=', 1)\n"
        "    os.setxattr(p, name, value.encode())\n"
    )
    args = [str(path), str(uid), str(gid), str(mode), str(mtime)] + [
        f"{k}={v}" for k, v in (xattrs or {}).items()
    ]
    result = subprocess.run(
        [*sc.sudo, sys.executable, "-c", code, *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def chown_mtime_symlink(sc, path: Path, uid, gid, mtime):
    code = (
        "import os, sys\n"
        "p = sys.argv[1]\n"
        "os.chown(p, int(sys.argv[2]), int(sys.argv[3]), follow_symlinks=False)\n"
        "os.utime(p, (int(sys.argv[4]), int(sys.argv[4])), follow_symlinks=False)\n"
    )
    result = subprocess.run(
        [*sc.sudo, sys.executable, "-c", code, str(path), str(uid), str(gid), str(mtime)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def read_text(sc, path: Path) -> str:
    result = subprocess.run(
        [*sc.sudo, "cat", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def archive_path(sc, binpkg_format="gpkg"):
    ext = "gpkg.tar" if binpkg_format == "gpkg" else "tbz2"
    return sc.pkgdir / CATEGORY / f"{sc.pf}.{ext}"


def collect_sestante_pkgdir(sc):
    """`sestante quickpkg` joins the configured PKGDIR under ROOT
    (`sestante::binpkgs::pkgdir`); move what it wrote to the host PKGDIR
    `emerge` reads."""
    nested = sc.root / str(sc.pkgdir).lstrip("/")
    if not nested.is_dir():
        return
    sc.pkgdir.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            *sc.sudo,
            "sh",
            "-c",
            'cp -a "$1"/. "$2"/ && rm -rf "$1"',
            "sh",
            str(nested),
            str(sc.pkgdir),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def make_pkgdir_readable(sc):
    result = subprocess.run(
        [*sc.sudo, "chmod", "-R", "a+rX", str(sc.pkgdir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _archive_members(tf):
    out = {}
    for member in tf:
        name = member.name
        while name.startswith("./"):
            name = name[2:]
        if name.startswith("image/"):
            name = name[len("image/"):]
        name = name.rstrip("/")
        if not name or name == ".":
            continue
        xattrs = {
            key[len("SCHILY.xattr."):]: value
            for key, value in (member.pax_headers or {}).items()
            if key.startswith("SCHILY.xattr.")
        }
        out[name] = {
            "mode": member.mode & 0o7777,
            "uid": member.uid,
            "gid": member.gid,
            "mtime": int(member.mtime),
            "xattrs": xattrs,
        }
    return out


def read_archive(path: Path):
    import tarfile

    if path.name.endswith(".gpkg.tar"):
        with tarfile.open(path, "r:*") as outer:
            image = next(
                m
                for m in outer.getmembers()
                if Path(m.name).name.startswith("image.tar")
            )
            with tarfile.open(fileobj=outer.extractfile(image), mode="r|*") as inner:
                return _archive_members(inner)
    with tarfile.open(path, mode="r|*") as tf:
        return _archive_members(tf)


def cleanup(sc):
    subprocess.run(
        [
            *sc.sudo,
            "rm",
            "-rf",
            str(sc.root),
            str(sc.pkgdir),
            str(sc.root.parent / "pt"),
            str(sc.root.parent / "dist"),
            str(sc.root.parent / "tmp"),
            str(sc.root.parent / "home"),
            str(sc.root.parent / "bin"),
        ],
        capture_output=True,
        check=False,
    )
