EAPI=8
DESCRIPTION="fixture package: freetype side of a --cycle-break pair (#1064), IUSE=+hb pulls p1064hb"
SLOT="0"
KEYWORDS="amd64"
IUSE="+hb"
S="${WORKDIR}"
DEPEND="hb? ( dev-libs/p1064hb )"
RDEPEND="hb? ( dev-libs/p1064hb )"

src_install() {
	# Marker files in $EROOT let one fixture serve every scenario: the test
	# creates the marker before the merge, a plain merge has none.
	if [[ -e "${EROOT}/.p1064-die-with-hb" ]] && use hb; then
		die "p1064ft built with USE=hb"
	fi
	if [[ -e "${EROOT}/.p1064-die-without-hb" ]] && ! use hb; then
		die "p1064ft built with USE=-hb"
	fi
	dodir /usr/share/p1064ft || die
	if use hb; then
		echo hb > "${D}/usr/share/p1064ft/use.txt" || die
	else
		echo -hb > "${D}/usr/share/p1064ft/use.txt" || die
	fi
}
