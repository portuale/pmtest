"""Backlog #1326: env.d continuations, export, quotes and comments.

env.d files use shell-style assignments: an optional `export` keyword,
single and double quotes with escapes, adjacent quoted parts, comments, and
backslash-newline continuations (including inside double quotes). A newline
inside double quotes stays in the value. Portage 3.0.84 reads these files
with `getconfig` (`lib/portage/util/__init__.py`) and writes the resulting
values to `/etc/profile.env` and `/etc/ld.so.conf`
(`lib/portage/util/env_update.py`, `_env_update`); the expected text below
is the shell assignment result, not Portage's mishandled continuation.

The control test keeps the existing simple quoted and commented forms green.
"""

from test_1325_env_d_colon_and_space_separated import merge_envd


def test_export_continuations_quotes_and_comments_are_parsed(emerge_binary, tmp_path):
    files = {
        "10a": (
            'export EDITOR="vi"\n'
            "export PATH=/opt/bin\n"
            'LDPATH="/opt/a:\\\n/opt/b"\n'
            'MANPATH="/m1\n/m2"\n'
            'Q="say \\"hi\\""\n'
            "R=a\\ b\n"
            "S=\"x'y\"\n"
            "T=$'\\n'\n"
            'V="a""b"\n'
            'W=a"b c"\n'
            "  # comment\n"
            "X=1#no\n"
            "Y=${HOME}/y\n"
        )
    }
    root, _ = merge_envd(emerge_binary, tmp_path, files)
    profile = (root / "etc/profile.env").read_text()
    assert "export EDITOR='vi'" in profile, profile
    assert "export PATH='/opt/bin'" in profile, profile
    assert "export MANPATH='/m1\n/m2'" in profile, profile
    assert "export Q='say \"hi\"'" in profile, profile
    assert "export R='a b'" in profile, profile
    assert "export S='x'y'" in profile, profile
    assert "export T=$'\\n'" in profile, profile
    assert "export V='ab'" in profile, profile
    assert "export W='ab c'" in profile, profile
    assert "export X='1'" in profile, profile
    assert "export Y='${HOME}/y'" in profile, profile
    assert "# comment" not in profile, profile
    ldso = (root / "etc/ld.so.conf").read_text()
    assert ldso.endswith("/opt/a\n/opt/b\n"), ldso


def test_simple_quoted_and_commented_env_d_still_merges(emerge_binary, tmp_path):
    files = {
        "10a": 'LDPATH="/usr/lib/foo"\nFOO=bar\n# whole-line comment\n'
        'EDITOR="vim" # later wins\n'
    }
    root, _ = merge_envd(emerge_binary, tmp_path, files)
    profile = (root / "etc/profile.env").read_text()
    assert "export FOO='bar'" in profile, profile
    assert "export EDITOR='vim'" in profile, profile
    assert "whole-line" not in profile, profile
    ldso = (root / "etc/ld.so.conf").read_text()
    assert ldso.endswith("/usr/lib/foo\n"), ldso
