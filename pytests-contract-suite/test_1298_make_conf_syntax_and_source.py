"""Backlog #1298: a syntax error or missing `source` in `make.conf` (or env file).

Portage `getconfig(..., tolerant=False, allow_sourcing=True)` raises on an
unclosed quote (`ValueError: No closing quotation` with the file and line
leader), an unexpected token (`ParseError: ... Invalid token ... (not '=')`),
or a missing `source` file (`ParseError: ... No such file or directory`),
and `emerge` exits 1 without planning packages (`lib/portage/util/__init__.py:719-893`,
`bin/emerge:73-75`).

Captured with pinned Portage `327efffc9` (`emerge --pretend --color=n` on
this tree shape, 2026-12-26):
- `make.conf` `USE="foo` unclosed: rc 1, stderr starts
  `"<...>/make.conf", line 4: No closing quotation`.
- `make.conf` `USE= foo bar` followed by `-O2`: rc 1, stderr
  `"<...>/make.conf", line 4: Invalid token '-O2' (not '=')`.
- `make.conf` `source /etc/portage/nothere.conf`: rc 1, stderr
  `"<...>/make.conf", line 2: /etc/portage/nothere.conf: No such file or directory`.
- `package.env` env file with unclosed quote: rc 1, stderr names the env
  file and `No closing quotation`.
- `package.env` env file with `source /nope_env_xyz`: rc 1, stderr has
  `"<...>/env/e", line 2: /nope_env_xyz: No such file or directory`.
- Opposite cases (Portage keeps accepting, `rc=0`): valid `source` to an
  existing file, `# Don't ...` comments, `CFLAGS=""`, and a `package.env`
  entry naming a missing env file (Portage warns `references non-existent
  file` and continues, rc 0).
"""

import hashlib
import os
import re
import subprocess

import pytest


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "repo"
    cfg = tmp_path / "cfg"
    root = tmp_path / "root"
    (cfg / "etc/portage").mkdir(parents=True)
    (repo / "profiles/default").mkdir(parents=True)
    (repo / "metadata").mkdir()
    (repo / "profiles/repo_name").write_text("t1298\n")
    (repo / "profiles/categories").write_text("app-misc\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\nACCEPT_KEYWORDS="amd64"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "profiles/info_vars").write_text("CFLAGS\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (cfg / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1298\n\n[t1298]\nlocation = {repo}\n"
    )
    (cfg / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    (root / "var/db/pkg").mkdir(parents=True)
    (root / "var/lib/portage").mkdir(parents=True)

    text = 'EAPI=8\nDESCRIPTION="b"\nSLOT="0"\nIUSE="foo bar"\nKEYWORDS="amd64"\n'
    pkg = repo / "app-misc/b"
    pkg.mkdir(parents=True)
    (pkg / "b-1.ebuild").write_text(text)
    cache = repo / "metadata/md5-cache/app-misc"
    cache.mkdir(parents=True)
    (cache / "b-1").write_text(
        f"DEFINED_PHASES=-\nDESCRIPTION=b\nEAPI=8\nIUSE=foo bar\nKEYWORDS=amd64\nSLOT=0\n"
        f"_md5_={hashlib.md5(text.encode()).hexdigest()}\n"
    )

    env = dict(os.environ)
    for key in ("ROOT", "PORTAGE_CONFIGROOT", "PORTAGE_REPOSITORIES", "USE", "CFLAGS"):
        env.pop(key, None)
    env.update(
        PORTAGE_CONFIGROOT=str(cfg),
        ROOT=str(root),
        PORTAGE_RUNNING_ROOT=str(root),
        PORTAGE_TMPDIR=str(tmp_path / "tmp"),
    )
    (tmp_path / "tmp").mkdir()
    return repo, cfg, root, env


def _pretend(emerge_binary, env):
    return subprocess.run(
        [emerge_binary, "-p", "--color=n", "app-misc/b"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


@pytest.mark.parametrize(
    "make_conf,words",
    [
        (
            'ACCEPT_KEYWORDS="amd64"\nUSE="foo\nCFLAGS=-O2\n',
            ("make.conf\", line ", "No closing quotation"),
        ),
        (
            'ACCEPT_KEYWORDS="amd64"\nUSE= foo bar\n-O2\nif true; then X=1; fi\n',
            ("make.conf\", line ", "Invalid token"),
        ),
        (
            'source /etc/portage/nothere.conf\nACCEPT_KEYWORDS="amd64"\n',
            ("make.conf\", line ", "/etc/portage/nothere.conf", "No such file or directory"),
        ),
    ],
    ids=["unclosed-quote", "stray-words", "missing-source"],
)
def test_make_conf_syntax_or_missing_source_aborts(emerge_binary, tree, make_conf, words):
    _, cfg, _, env = tree
    mc = cfg / "etc/portage/make.conf"
    mc.write_text(make_conf)
    result = _pretend(emerge_binary, env)
    combined = result.stdout + result.stderr
    assert result.returncode == 1, f"rc={result.returncode}\n{combined}"
    assert "[ebuild" not in result.stdout, result.stdout
    assert str(mc) in result.stderr, result.stderr
    for word in words:
        assert word in result.stderr, result.stderr
    assert re.search(r'"[^\n]*make\.conf", line \d+:', result.stderr), result.stderr


@pytest.mark.parametrize(
    "env_text,words",
    [
        ('USE="foo\n', ("No closing quotation",)),
        (
            "source /nope_env_xyz_c1\n",
            ("/nope_env_xyz_c1", "No such file or directory"),
        ),
    ],
    ids=["env-unclosed-quote", "env-missing-source"],
)
def test_package_env_file_syntax_or_missing_source_aborts(emerge_binary, tree, env_text, words):
    _, cfg, _, env = tree
    (cfg / "etc/portage/env").mkdir()
    env_file = cfg / "etc/portage/env/e"
    env_file.write_text(env_text)
    (cfg / "etc/portage/package.env").write_text("app-misc/b e\n")
    result = _pretend(emerge_binary, env)
    combined = result.stdout + result.stderr
    assert result.returncode != 0, f"expected failure, got:\n{combined}"
    assert "[ebuild" not in result.stdout, result.stdout
    assert str(env_file) in result.stderr or str(env_file) in result.stdout, combined
    for word in words:
        assert word in combined, combined


def test_valid_source_comments_and_empty_values_still_work(emerge_binary, tree):
    """Opposite case: valid `source` (chroot-absolute and relative), `# Don't`
    comments and quoted empty values are not syntax errors."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/extra.conf").write_text('CFLAGS="-O3"\n')
    (cfg / "etc/portage/make.conf").write_text(
        "# Don't fail on apostrophes\n"
        "\n"
        'CFLAGS=""\n'
        "source /etc/portage/extra.conf\n"
        "source extra2.conf\n"
        'USE="foo\n bar"\n'
    )
    (cfg / "etc/portage/extra2.conf").write_text('FEATURES=""\n')
    result = _pretend(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/b-1" in result.stdout and "[ebuild" in result.stdout, result.stdout

    info = subprocess.run(
        [emerge_binary, "--info", "--color=n"],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert info.returncode == 0, info.stdout + info.stderr
    assert 'CFLAGS="-O3"' in info.stdout, info.stdout


def test_missing_package_env_file_named_in_package_env_still_continues(emerge_binary, tree):
    """Opposite case: a missing file directly named by `package.env` is only a
    warning in Portage (rc 0), not a missing-`source` abort."""
    _, cfg, _, env = tree
    (cfg / "etc/portage/package.env").write_text("app-misc/b missingenv\n")
    result = _pretend(emerge_binary, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "app-misc/b-1" in result.stdout, result.stdout
