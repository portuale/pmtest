EAPI=8
DESCRIPTION="fixture: ebuild fetch / fetchall; SRC_URI has a USE-conditional second file"
SRC_URI="p863-a-1.0.tar.gz flagb? ( p863-b-1.0.tar.gz )"
SLOT="0"
KEYWORDS="amd64"
IUSE="flagb"
