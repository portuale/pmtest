EAPI=8
DESCRIPTION="fixture package: signal mid-merge leaves a whole package (#980) -- version 1, 200 files"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	# 200 small files, so the version 2 copy replaces a small installed
	# tree while the 20,000-file image is written into it. The content is
	# deterministic (no dates, no pids) so CONTENTS md5 checks are stable.
	dodir /usr/share/p980sig || die
	local i
	for i in $(seq 1 200); do
		printf 'p980sig version 1 payload file %s\n' "${i}" > "${D}/usr/share/p980sig/v1-${i}.txt" || die
	done
	dodir /usr/bin || die
	printf '#!/bin/sh\necho p980sig version 1\n' > "${D}/usr/bin/p980sig" || die
	chmod 0755 "${D}/usr/bin/p980sig" || die
}

pkg_postrm() {
	# Holds the removal window: `pkg_postrm` runs after the files are gone
	# and before the vdb entry is retired (dblink.unmerge), so a signal
	# there must still leave the package wholly removed. The test creates
	# $EROOT/.p980postrm before starting the removal; a plain removal has
	# no marker and stays fast.
	if [[ -e "${EROOT}/.p980postrm" ]]; then
		sleep 9.6
	fi
}
