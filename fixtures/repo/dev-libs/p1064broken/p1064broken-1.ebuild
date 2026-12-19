EAPI=8
DESCRIPTION="fixture package: always fails to install, for the --cycle-break --keep-going test (#1064)"
SLOT="0"
KEYWORDS="amd64"
S="${WORKDIR}"

src_install() {
	die "p1064broken always fails"
}
