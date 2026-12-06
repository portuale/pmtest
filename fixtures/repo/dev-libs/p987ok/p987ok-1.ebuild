EAPI=8
DESCRIPTION="fixture package for #987: dependent on a plain version atom"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"
RDEPEND=">=dev-libs/p987fail-1"

# NOTE (#987 keep-going resume): exercises the plain-atom branch of
# met_by_installed_copy. The installed 0/1 copy satisfies >=1 with no
# slot or USE constraint, so this package must merge. If the rewrite of
# the check broke the all-met path, p987ok would wrongly be dropped.

src_install() {
	insinto /usr/share/${PN}
	echo "${P}" > "${T}/version" || die
	doins "${T}/version"
}
