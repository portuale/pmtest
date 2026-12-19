EAPI=8
DESCRIPTION="fixture package: harfbuzz side of a --cycle-break pair (#1064), needs p1064ft"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"
DEPEND="dev-libs/p1064ft"
RDEPEND="dev-libs/p1064ft"

src_install() {
	# Record the USE of the p1064ft that was installed at build time.
	dodir /usr/share/p1064hb || die
	if has_version 'dev-libs/p1064ft[hb]'; then
		echo hb > "${D}/usr/share/p1064hb/ft-use.txt" || die
	else
		echo -hb > "${D}/usr/share/p1064hb/ft-use.txt" || die
	fi
}
