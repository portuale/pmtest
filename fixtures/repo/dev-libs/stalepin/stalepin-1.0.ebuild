EAPI=8
DESCRIPTION="fixture package: a pinned dependency whose installed copy is stale (stalepin)"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	insinto /usr/share/${PN}
	echo rebuilt > "${T}/rebuilt" || die
	doins "${T}/rebuilt"
}
