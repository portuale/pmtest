EAPI=8
DESCRIPTION="fixture package: the library of the --cycle-break shapes (#1191)"
SLOT="0"
KEYWORDS="amd64"
IUSE="+hb"
S="${WORKDIR}"

src_install() {
	# The die marker lets one test fail the final build and resume it.
	if [[ -e "${EROOT}/.p1191-die-with-hb" ]] && use hb; then
		die "built with USE=hb"
	fi
	dodir /usr/share/${PN} || die
	echo $(usex hb hb -hb) > "${D}/usr/share/${PN}/use.txt" || die
}
