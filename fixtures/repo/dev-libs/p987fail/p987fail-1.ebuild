EAPI=8
DESCRIPTION="fixture package for #987: failing upgrade target, old slot 0/1 copy"
SLOT="0/1"
KEYWORDS="amd64"
S="${WORKDIR}"

# NOTE (#987 keep-going resume): this is the pre-installed copy of the
# failing package (slot 0/1, no IUSE). It exercises the "installed copy"
# side of the resume check: dependents whose atoms the 0/1 copy cannot
# satisfy must be dropped with a notice, the rest must merge. If the
# resume regressed to version-only matching, p987sub and p987use would
# wrongly be kept and attempted instead of dropped.

src_install() {
	insinto /usr/share/${PN}
	echo "${P}" > "${T}/version" || die
	doins "${T}/version"
}
