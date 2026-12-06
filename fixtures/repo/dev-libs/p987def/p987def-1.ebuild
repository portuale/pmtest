EAPI=8
DESCRIPTION="fixture package for #987: dependent on USE flag with (+) default"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"
RDEPEND="dev-libs/p987fail[flag(+)]"

# NOTE (#987 keep-going resume): exercises the USE-default branch of
# met_by_installed_copy. The installed copy lacks flag in IUSE, but the
# (+) default decides, so the atom is met and this package must merge. If
# defaults regressed to "missing IUSE means unmet", p987def would wrongly
# be dropped.

src_install() {
	insinto /usr/share/${PN}
	echo "${P}" > "${T}/version" || die
	doins "${T}/version"
}
