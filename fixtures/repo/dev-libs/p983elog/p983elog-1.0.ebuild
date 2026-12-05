EAPI=8
DESCRIPTION="fixture package: pkg_postinst emits one elog and one ewarn (#983)"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	dodir /usr/bin || die
	printf '#!/bin/sh\necho p983elog\n' > "${D}/usr/bin/p983elog" || die
	chmod 0755 "${D}/usr/bin/p983elog" || die
}

pkg_postinst() {
	# Exercises the structured-events elog path (#983): each call must
	# surface as one `elog` event line carrying the exact message. If that
	# branch regressed, the merge would still succeed but the event stream
	# would miss an `elog` line (or carry a mangled message, e.g. with the
	# escaped quotes lost).
	elog "hello 983"
	ewarn "careful \"983\""
}
