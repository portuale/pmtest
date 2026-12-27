"""Backlog #1318: `portageq envvar` folds incremental variables.

Expected values follow Portage 3.0.83 `lib/portage/package/ebuild/config.py`
(`regenerate`): `-*` clears, `-token` removes, the sorted remaining flags are
joined; ACCEPT_LICENSE/ACCEPT_PROPERTIES/ACCEPT_RESTRICT are pruned at the
last `*`/`-*`; USE_EXPAND variables display the values present in the
resolved USE; ARCH contributes to USE.
"""

import os
import subprocess


def _make_tree(tmp_path):
    tree = tmp_path / "tree"
    repo = tree / "repo"
    for d in (
        tree / "etc/portage",
        repo / "profiles/default",
        repo / "metadata",
    ):
        d.mkdir(parents=True, exist_ok=True)
    (repo / "profiles/repo_name").write_text("t1318\n")
    (repo / "profiles/categories").write_text("dev-libs\n")
    (repo / "profiles/default/make.defaults").write_text(
        'ARCH="amd64"\n'
        'ACCEPT_KEYWORDS="amd64"\n'
        'USE_EXPAND="VIDEO_CARDS"\n'
        'VIDEO_CARDS="x"\n'
        'USE="foo"\n'
    )
    (repo / "profiles/default/eapi").write_text("8\n")
    (repo / "metadata/layout.conf").write_text("masters =\nthin-manifests = true\n")
    (tree / "etc/portage/make.conf").write_text(
        'USE="bar -foo"\n'
        'ACCEPT_KEYWORDS="-* ~amd64"\n'
        'ACCEPT_LICENSE="-* @EULA"\n'
        'ACCEPT_PROPERTIES="* -interactive"\n'
        'ACCEPT_RESTRICT="-* test"\n'
        'VIDEO_CARDS="-* y"\n'
        'CONFIG_PROTECT="-* /a /b -/a /c"\n'
        'FEATURES="${FEATURES} custom1 -custom1 custom2"\n'
    )
    (tree / "etc/profile.env").write_text('export USE="envdflag"\n')
    (tree / "etc/portage/repos.conf").write_text(
        f"[DEFAULT]\nmain-repo = t1318\n\n[t1318]\nlocation = {repo}\n"
    )
    (tree / "etc/portage/make.profile").symlink_to(repo / "profiles/default")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "PORTAGE_CONFIGROOT": str(tree),
        "ROOT": str(tree),
        "PORTAGE_REPOSITORIES": (
            f"[DEFAULT]\nmain-repo = t1318\n\n[t1318]\nlocation = {repo}\n"
        ),
    }
    return tree, env


def _envvar(portuale_binary, env, name):
    return subprocess.run(
        [str(portuale_binary), "portageq", "envvar", name],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_incremental_variables_are_folded(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    expected = {
        "USE": "amd64 bar envdflag video_cards_y\n",
        "ACCEPT_KEYWORDS": "~amd64\n",
        "ACCEPT_LICENSE": "@EULA\n",
        "ACCEPT_PROPERTIES": "* -interactive\n",
        "ACCEPT_RESTRICT": "test\n",
        "VIDEO_CARDS": "y\n",
        "CONFIG_PROTECT": "/b /c\n",
    }
    for name, want in expected.items():
        r = _envvar(portuale_binary, env, name)
        assert (r.returncode, r.stdout, r.stderr) == (0, want, ""), name
    r = _envvar(portuale_binary, env, "FEATURES")
    assert r.returncode == 0, r.stderr
    tokens = r.stdout.split()
    assert "custom2" in tokens and "custom1" not in tokens, r.stdout
    assert "assume-digests" in tokens, r.stdout


def test_environment_layer_overrides_the_fold(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    env.update(
        {
            "USE": "-* envflag",
            "ACCEPT_KEYWORDS": "amd64",
            "ACCEPT_LICENSE": "*",
            "VIDEO_CARDS": "x y",
        }
    )
    expected = {
        "USE": "amd64 envflag video_cards_x video_cards_y\n",
        "ACCEPT_KEYWORDS": "amd64 ~amd64\n",
        "ACCEPT_LICENSE": "*\n",
        "VIDEO_CARDS": "x y\n",
    }
    for name, want in expected.items():
        r = _envvar(portuale_binary, env, name)
        assert (r.returncode, r.stdout, r.stderr) == (0, want, ""), name


def test_plain_scalar_is_last_value_and_env_wins(portuale_binary, tmp_path):
    tree, env = _make_tree(tmp_path)
    (tree / "etc/portage/make.conf").write_text(
        (tree / "etc/portage/make.conf").read_text() + 'CFLAGS="-O1"\n'
    )
    r = _envvar(portuale_binary, env, "CFLAGS")
    assert (r.returncode, r.stdout) == (0, "-O1\n")
    env["CFLAGS"] = "-O2"
    r = _envvar(portuale_binary, env, "CFLAGS")
    assert (r.returncode, r.stdout) == (0, "-O2\n")
    r = _envvar(portuale_binary, env, "NO_SUCH_VAR_ANYWHERE")
    assert (r.returncode, r.stdout) == (1, "\n")
