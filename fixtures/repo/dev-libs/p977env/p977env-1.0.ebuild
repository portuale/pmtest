EAPI=8
DESCRIPTION="fixture package: S3b records the phase environment and open fds"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	env | sort > "${T}/env.txt" || die
	ls -l /proc/self/fd > "${T}/fds.txt" || die
	insinto /p977
	doins "${T}/env.txt" "${T}/fds.txt"
}
