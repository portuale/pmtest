EAPI=8
DESCRIPTION="fixture package: fails to build until its pinned dependency is rebuilt (stalefail)"
SLOT="0"
KEYWORDS="amd64"
DEPEND="=dev-libs/stalepin-1.0"
S="${WORKDIR}"

src_compile() {
	[[ -e ${ROOT}/usr/share/stalepin/rebuilt ]] || die "built against a stale stalepin"
}

src_install() {
	insinto /usr/share/${PN}
	echo ok > "${T}/f" || die
	doins "${T}/f"
}
