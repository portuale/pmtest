EAPI=8
DESCRIPTION="fixture package: the VDB entry records user package.use matches in PKGUSE"
SLOT="1"
KEYWORDS="amd64"
IUSE="aflag beta gamma delta python_targets_python3_13"
S="${WORKDIR}"

src_compile() { :; }

src_install() {
	dodir /usr/share/pkgusepkg
	echo "pkgusepkg payload" > "${ED}/usr/share/pkgusepkg/payload.txt" || die
}
