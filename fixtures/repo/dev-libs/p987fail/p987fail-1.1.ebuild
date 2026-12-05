EAPI=8
DESCRIPTION="fixture package for #987: failing upgrade target, new slot 0/2 copy"
SLOT="0/2"
KEYWORDS="amd64"
S="${WORKDIR}"
IUSE="+flag"

# NOTE (#987 keep-going resume): this is the upgrade that fails under
# --keep-going (slot 0/2, flag default-on). It exercises the failure side
# of the resume check: because its merge dies, every dependent listed in
# the same world set is re-checked against the installed 0/1 copy. If
# this ebuild ever merged successfully, the resume path would not trigger
# at all and the p987 dependents would prove nothing.

src_compile() {
	die "p987fail build failure (fixture)"
}
