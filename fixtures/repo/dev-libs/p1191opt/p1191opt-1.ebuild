EAPI=8
DESCRIPTION="fixture package: --cycle-break shape where turning hb off only weakens a USE dependency (#1191)"
SLOT="0"
KEYWORDS="amd64"
IUSE="+hb"
S="${WORKDIR}"
DEPEND="hb? ( dev-libs/p1191opthb ) dev-libs/p1191tls[hb?]"
RDEPEND="hb? ( dev-libs/p1191opthb ) dev-libs/p1191tls[hb?]"

src_install() {
	# The die marker lets one test fail the final build and resume it.
	if [[ -e "${EROOT}/.p1191-die-with-hb" ]] && use hb; then
		die "built with USE=hb"
	fi
	dodir /usr/share/${PN} || die
	echo $(usex hb hb -hb) > "${D}/usr/share/${PN}/use.txt" || die
}
