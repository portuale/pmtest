"""A host named only in `PORTAGE_BINHOST` verifies signatures by default, so
its xpak packages are ignored. `FEATURES=binpkg-ignore-signature` lifts that
default when the index is listed, as it already does for gpkg at merge time;
a `binrepos.conf` section that asks for `verify-signature` keeps its answer
(owner decision, relayed 2026-12-25)."""

from test_emerge_pretend_contract import _default_inherit_env, _run

HINT = "To accept them, set FEATURES=binpkg-ignore-signature"


def _plan(emerge_binary, fixtures_root, fixture_env, tmp_path, features, section=""):
    env = _default_inherit_env(fixtures_root, fixture_env, tmp_path, False)
    cfg = tmp_path / "cfg" / "etc" / "portage"
    (cfg / "binrepos.conf").write_text(section.format(uri=f"file://{tmp_path}/binhost"))
    (cfg / "make.conf").write_text(
        f'FEATURES="-news"\nACCEPT_LICENSE="*"\nPORTAGE_BINHOST="file://{tmp_path}/binhost"\n'
    )
    env["FEATURES"] = features
    env.pop("PORTAGE_BINHOST", None)
    return _run(
        [str(emerge_binary)],
        ["-p", "--color=n", "--getbinpkg", "app-misc/s539"],
        env,
    )


def test_default_ignores_the_xpak_and_says_how_to_accept_it(
    emerge_binary, fixtures_root, fixture_env, tmp_path
):
    result = _plan(emerge_binary, fixtures_root, fixture_env, tmp_path, "")
    assert result.returncode == 1
    assert "Remote XPAK binpkgs" in result.stderr
    assert HINT in result.stderr


def test_ignore_signature_offers_the_xpak(
    emerge_binary, fixtures_root, fixture_env, tmp_path
):
    result = _plan(
        emerge_binary, fixtures_root, fixture_env, tmp_path, "binpkg-ignore-signature"
    )
    assert result.returncode == 0, result.stderr
    assert "app-misc/s539-1" in result.stdout
    assert "Remote XPAK binpkgs" not in result.stderr


def test_an_explicit_section_keeps_its_answer(
    emerge_binary, fixtures_root, fixture_env, tmp_path
):
    result = _plan(
        emerge_binary,
        fixtures_root,
        fixture_env,
        tmp_path,
        "binpkg-ignore-signature",
        "[own]\nsync-uri = {uri}\nverify-signature = true\n",
    )
    assert result.returncode == 1
    assert "Remote XPAK binpkgs" in result.stderr
    assert HINT not in result.stderr
