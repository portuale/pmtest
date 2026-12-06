EAPI=8
DESCRIPTION="fixture package for #987: dependent pinned to sub-slot 0/2"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"
RDEPEND="dev-libs/p987fail:0/2"

# NOTE (#987 keep-going resume): exercises the sub-slot branch of
# met_by_installed_copy. The installed copy is slot 0/1, so :0/2 is not
# met and this package must be dropped with a notice. If the check
# regressed to version-only matching, p987sub would wrongly be kept and
# its merge attempted.

src_install() {
	insinto /usr/share/${PN}
	echo "${P}" > "${T}/version" || die
	doins "${T}/version"
}
