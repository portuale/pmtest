EAPI=8
DESCRIPTION="fixture package: GLEP 74 tree-check AUX abort (files/extra.patch added after digest, unlisted)"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	echo "hello from treecheckauxabort" > "${T}/hello.txt" || die
	insinto /usr/share/${PN}
	doins "${T}/hello.txt"
}
