EAPI=8
DESCRIPTION="fixture package: #838 world package needing the new provider through a USE-conditional dependency, flag on by default"
SLOT="0"
KEYWORDS="amd64"
IUSE="+flag"
RDEPEND="flag? ( =dev-libs/p569prov-5.44* )"
