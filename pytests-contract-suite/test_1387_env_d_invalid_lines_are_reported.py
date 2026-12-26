"""Backlog #1387: invalid env.d lines are reported, not silently dropped.

Portage 3.0.84 reports a malformed env.d line as
`Invalid token 'of' (not '=')` (`lib/portage/util/__init__.py`, `getconfig`,
called from `lib/portage/util/env_update.py`, `_env_update`) and keeps going.
Portuale must name the file, line and cause on stderr, keep the valid files,
and finish the merge; an unterminated quote is also reported instead of
crashing the merge.

The control test checks a valid env.d file reports nothing and still writes
the generated files.
"""

from test_1325_env_d_colon_and_space_separated import merge_envd


def test_invalid_env_d_line_is_reported_and_merge_still_succeeds(emerge_binary, tmp_path):
    root, out = merge_envd(
        emerge_binary,
        tmp_path,
        {"50good": "GOOD=1\n", "99bad": "content of x/f\n"},
    )
    assert "99bad" in out, out
    assert "line 1" in out, out
    assert "Invalid token 'of' (not '=')" in out, out
    profile = (root / "etc/profile.env").read_text()
    assert "export GOOD='1'" in profile, profile


def test_unterminated_quote_is_reported_and_valid_file_still_merges(emerge_binary, tmp_path):
    root, out = merge_envd(
        emerge_binary,
        tmp_path,
        {"98broken": 'A="unterminated\n', "50good": "GOOD=1\n"},
    )
    assert "98broken" in out, out
    assert "line 1" in out, out
    assert "No closing quotation" in out, out
    profile = (root / "etc/profile.env").read_text()
    assert "export GOOD='1'" in profile, profile
    assert "export A=" not in profile, profile


def test_valid_env_d_reports_no_invalid_line(emerge_binary, tmp_path):
    root, out = merge_envd(emerge_binary, tmp_path, {"50good": "GOOD=1\n"})
    assert "Invalid token" not in out, out
    assert "No closing quotation" not in out, out
    profile = (root / "etc/profile.env").read_text()
    assert "export GOOD='1'" in profile, profile
    assert (root / "etc/ld.so.conf").is_file()
