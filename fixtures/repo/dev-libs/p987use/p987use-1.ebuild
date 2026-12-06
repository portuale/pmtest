EAPI=8
DESCRIPTION="fixture package for #987: dependent on USE flag without default"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"
RDEPEND="dev-libs/p987fail[flag]"

# NOTE (#987 keep-going resume): exercises the USE-dep branch of
# met_by_installed_copy. The installed copy has no flag in IUSE, so
# [flag] is not met and this package must be dropped with a notice. If
# the check regressed to version-only matching, p987use would wrongly be
# kept and its merge attempted.

src_install() {
	insinto /usr/share/${PN}
	echo "${P}" > "${T}/version" || die
	doins "${T}/version"
}
