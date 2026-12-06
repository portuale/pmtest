EAPI=8
DESCRIPTION="fixture package: deterministic kill window inside the merge (#993 probe)"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	# One small file: the merge itself is instant, so the only observable
	# window comes from pkg_preinst below. The content is deterministic
	# (no dates, no pids) so CONTENTS md5 checks are stable.
	dodir /usr/share/p980kill || die
	printf 'p980kill payload\n' > "${D}/usr/share/p980kill/payload.txt" || die
}

pkg_preinst() {
	# Exercises the in-merge hold branch for the #993 probe: when the
	# probe created $EROOT/.p980kill-hold, leave $EROOT/.p980kill-preinst
	# BEFORE sleeping, so the probe can wait for the marker and then send
	# the kill while portuale is inside this package's merge. A plain
	# merge has no hold file and stays fast. If this branch regressed
	# (marker after the sleep, or no sleep at all), the probe would either
	# wait forever for the marker or never find a window to kill in.
	if [[ -e "${EROOT}/.p980kill-hold" ]]; then
		touch "${EROOT}/.p980kill-preinst" || die
		sleep 20
	fi
}
