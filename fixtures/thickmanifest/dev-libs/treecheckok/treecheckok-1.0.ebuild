EAPI=8
DESCRIPTION="fixture package: GLEP 74 tree-check control (complete Manifest, always merges)"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	echo "hello from treecheckok" > "${T}/hello.txt" || die
	insinto /usr/share/${PN}
	doins "${T}/hello.txt"
}
