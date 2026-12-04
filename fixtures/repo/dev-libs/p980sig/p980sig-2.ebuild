EAPI=8
DESCRIPTION="fixture package: signal mid-merge leaves a whole package (#980) -- version 2, 20,000 files"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	# 20,000 small files make the in-process copy long enough that a test
	# can land SIGINT while it runs; the content is deterministic (no
	# dates, no pids) so CONTENTS md5 checks are stable.
	dodir /usr/share/p980sig || die
	local i
	for i in $(seq 1 20000); do
		printf 'p980sig version 2 payload file %s\n' "${i}" > "${D}/usr/share/p980sig/v2-${i}.txt" || die
	done
	dodir /usr/bin || die
	printf '#!/bin/sh\necho p980sig version 2\n' > "${D}/usr/bin/p980sig" || die
	chmod 0755 "${D}/usr/bin/p980sig" || die
}

pkg_preinst() {
	# Exercises the pre-copy path: a signal here must stop the merge
	# before anything of version 2 reaches the live filesystem. The test
	# creates $EROOT/.p980preinst before starting the merge; a plain
	# merge has no marker and stays fast.
	if [[ -e "${EROOT}/.p980preinst" ]]; then
		sleep 9.7
	fi
}
