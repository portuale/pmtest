#! /bin/bash

if [[ $(id -u) -ne 0 ]] ; then
  echo "Must be root to be happy"
  exit 99
fi

#BASEDIR=/home/vivo/tmp/gentoo
BASEDIR=$( realpath ${0%/*} )
if [[ ! -d ${BASEDIR} ]] ; then echo "failed discovery of workdir" ; exit 1 ; fi

declare -a REPOS=( gentoo buildovl )
declare -A LAST_COMMIT
LAST_COMMIT["gentoo"]="61fc3c00f56d60185e9ed146f22a7c5e270ec576"
LAST_COMMIT["buildovl"]="1cb615be9e50e6f5e2bbb8446de8693ab22d37a6"
# The `--shallow-since` cutoff per repo for fetching its LAST_COMMIT:
# must stay AT OR BEFORE that commit's own date (gentoo 2026-12-19,
# buildovl 2026-12-15) or `git fetch --shallow-since` prunes the very
# commit being fetched -- and AT OR AFTER the shallow boundary of the
# local clone under repos/<repo> (the gentoo clone only holds complete history
# after its shallow boundary 22cdf70 (2026-10-23T07:15:37Z), an older cutoff fails with "Could not read"
# an object). Independent of DATESTART/the stage3 snapshot below --
# re-pin only when LAST_COMMIT changes too.
declare -A SHALLOW_SINCE
SHALLOW_SINCE["gentoo"]=2026-10-23T07:20:00Z
SHALLOW_SINCE["buildovl"]=2026-08-23T15:30:57Z
DATESTART=2026-08-23T15:30:57Z

STAGEID=stage3-amd64-systemd
# #281: portage version baked into the image below (single source of
# truth; passed into the `buildah unshare` heredoc via the environment,
# since the heredoc is quoted 'EOF' and sees no shell expansion).
PORTAGE_PIN=3.0.84-r1
STAGETS=${DATESTART//-/}
STAGETS=${STAGETS//:/}

#PORTUALE_EXECS=/home/vivo/repo/portage/PORTING/target/release

SU='sudo -su vivo'

rm -rf WORKDIR
mkdir WORKDIR
if [[ ! -d WORKDIR ]] ; then echo "failed creation of WORKDIR" ; exit 2 ; fi
pushd WORKDIR

mkdir -p differential-test-bed/{scripts,logs}

gcc -O2 -Wall -o init ../init.c
ret=$? ; if [[ ${ret} != 0 ]] ; then echo "compile init failed with err=${ret}" ; exit 3; fi

# A 0-byte tarball is what a failed download leaves behind: never reuse it.
[[ -s ${BASEDIR}/${STAGEID}-${STAGETS}.tar.xz ]] || rm -f ${BASEDIR}/${STAGEID}-${STAGETS}.tar.xz
if [[ ! -e ${BASEDIR}/${STAGEID}-${STAGETS}.tar.xz ]] ; then
  # https://www.gentoo.org/downloads/amd64/#stages
  # Real autobuilds layout is <timestamp>/<stageid>-<timestamp>.tar.xz
  # (not <stageid>/<timestamp>-<timestamp>.tar.xz); -O so the cache
  # check above and the tar -x below (both keyed on ${BASEDIR}/...) see
  # the same file wget actually produced.
  wget -O ${BASEDIR}/${STAGEID}-${STAGETS}.tar.xz https://distfiles.gentoo.org/releases/amd64/autobuilds/${STAGETS}/${STAGEID}-${STAGETS}.tar.xz
  ret=$? ; if [[ ${ret} != 0 ]] ; then rm -f ${BASEDIR}/${STAGEID}-${STAGETS}.tar.xz ; echo "download of stage3 failed with err=${ret}" ; exit 4; fi
fi
tar -xf ${BASEDIR}/${STAGEID}-${STAGETS}.tar.xz

# cp -a \
#   ${PORTUALE_EXECS}/{required-use-harness,atom-harness,portuale,versions-harness,use-reduce-harness} \
#   usr/local/bin/
# ret=$? ; if [[ ${ret} != 0 ]] ; then echo "copy portuale files failed with err=${ret}" ; exit 3; fi

# Clone repositories up to a known situation
pushd ./var/db/repos/
for repo in ${REPOS[@]} ; do
  mkdir ${repo}
  pushd ${repo}
  git init
  git remote add origin file://${BASEDIR}/repos/${repo}/
  # limit it with '--depth=...' or '--shallow-since=...'
  git fetch origin --shallow-since=${SHALLOW_SINCE[${repo}]} ${LAST_COMMIT[${repo}]}
  git reset --hard FETCH_HEAD
  popd # ${repo}
done

# porttest -- synthetic merge/packaging test overlay for L1/L5
# (source of truth: differential-test-bed/images/overlay/porttest/; ebuilds land in slice 3).
OVERLAY_SRC=""
for cand in \
  "${BASEDIR}/images/overlay/porttest" \
  "${BASEDIR}/../differential-test-bed/images/overlay/porttest" \
  "${BASEDIR}/../../differential-test-bed/images/overlay/porttest" ; do
  if [[ -d ${cand} ]] ; then OVERLAY_SRC=$( realpath "${cand}" ) ; break ; fi
done
if [[ -n ${OVERLAY_SRC} ]] ; then
  mkdir porttest
  cp -a "${OVERLAY_SRC}/." porttest/
  pushd porttest
  git init -q
  git add -A
  git -c user.email=porttest@localhost -c user.name=porttest \
      commit -qm "porttest overlay ($(date -u +%F))" || true
  popd # porttest
else
  echo "WARNING: porttest overlay source not found -- skipping (L1/L5 need it)" >&2
fi
popd # ./var/db/repos/

# Make internet available
cat << 'EOF' > etc/resolv.conf 
nameserver 1.1.1.1
nameserver 8.8.8.8
search f1r.eu
options timeout:1
options edns0
options use-vc
options no-tld-query
EOF


eselect news read &> /dev/null

pushd ./etc/portage/
echo 'USE="${USE} X alsa dbus icu libproxy"' > make.USE.conf
cat <<'EOF' >> make.conf
source /etc/portage/make.USE.conf
FEATURES="cgroup distlocks ebuild-locks -fail-clean multilib-strict noinfo observability pid-sandbox pkgdir-index-trusted preserve-libs protect-owned qa-unresolved-soname-deps sandbox sign split-elog split-log splitdebug strict unknown-features-warn unmerge-logs unmerge-orphans userfetch userpriv usersandbox usersync xattr"
EOF
echo '*/* PYTHON_SINGLE_TARGET: python3_14' > package.use/PYTHON_SINGLE_TARGET
echo '*/* minizip  opengl policykit qml text wayland -webengine' > package.use/kde-apps--kdecore-meta

# Repositories
mkdir repos.conf
cat << 'EOF' > repos.conf/gentoo.conf
[DEFAULT]
main-repo = gentoo
[gentoo]
location = /var/db/repos/gentoo
sync-type = git
sync-uri = https://github.com/gentoo-mirror/gentoo.git
EOF
cat << 'EOF' > repos.conf/buildovl.conf
[buildovl]
location = /var/db/repos/buildovl
sync-type = git
sync-uri = https://github.com/vivo75/buildovl.git
priority = 10
EOF
cat << 'EOF' > repos.conf/porttest.conf
[porttest]
location = /var/db/repos/porttest
sync-type = git
sync-uri = file:///var/db/repos/porttest
priority = 20
EOF
popd # ./etc/portage/
popd # WORKDIR

# Update uids/gids to userpriv container
UIDS=$(find WORKDIR -exec stat --format %u {} + | sort -un)
for uid in ${UIDS} ; do
  find WORKDIR -uid ${uid} -exec chown --no-dereference $(( 100000 + ${uid} )) {} +
done

GIDS=$(find WORKDIR -exec stat --format %g {} + | sort -un)
for gid in ${GIDS} ; do        
  find WORKDIR -gid ${gid} -exec chgrp --no-dereference $(( 100000 + ${gid} )) {} +
done

${SU} podman rmi localhost/test-portuale
# #281: handed into the quoted heredoc through the environment (the
# 'EOF' quoting means "$PORTAGE_PIN" below is expanded by the unshared
# shell, not here). `--preserve-env=PORTAGE_PIN` keeps just this one
# variable across sudo's env_reset (not `-E`: the rest of root's
# environment has no business in the rootless build).
export PORTAGE_PIN
sudo --preserve-env=PORTAGE_PIN -su vivo buildah unshare bash << 'EOF'
set -x
: "${PORTAGE_PIN:?PORTAGE_PIN not passed into buildah unshare}"

ctr=$(buildah from scratch)
mnt=$(buildah mount "$ctr")

# 3. Copia il contenuto di WORKDIR preservando uid/gid esattamente
#    (dentro unshare, 100000 è visto/gestibile come se stesso,
#    quindi cp -a può chownare correttamente i file)
cp -a WORKDIR/* "$mnt"/

buildah umount "$ctr"
#buildah config --user 1000 "$ctr"
buildah config --user 0 "$ctr"
buildah config --entrypoint '["/init"]' "$ctr"
# #281: bake the pin into the image so every layer's own portage-upgrade
# block is a no-op. The one-shot form keeps @world (and the L0 baselines)
# unchanged -- do NOT use scripts/00-install-portage.sh's non-oneshot
# `emerge -tv` here. Every layer already skips its own upgrade when the
# installed version equals its pin (layers/l0/in-container.sh,
# layers/l1/consume.sh, layers/l3/build-and-merge.sh, ...).
# (2026-09-30: the running image was produced as a derived layer instead
# -- `podman commit` over the previous image, backup tag
# `localhost/test-portuale:pre-281` -- so it matches this recipe except
# for build provenance.)
buildah run --network host "$ctr" -- env FEATURES="-cgroup -userpriv -usersandbox -userfetch -usersync -pid-sandbox -network-sandbox -ipc-sandbox" ACCEPT_KEYWORDS="~amd64" /usr/bin/emerge -q -1 --usepkg=n "=sys-apps/portage-$PORTAGE_PIN" </dev/null \
  || { echo "portage pin emerge failed" >&2; exit 1; }
buildah commit "$ctr" localhost/test-portuale:latest
buildah rm "$ctr"
EOF
${SU} podman images

# # L'utente effettivo del processo deve essere 1000
# podman run --rm localhost/test-portuale /usr/bin/id
# # I file copiati devono apparire di proprietà di uid 0 (root) dentro al container,
# # perché con il mapping rootless di default host-uid 100000 -> container-uid 0
# podman run --rm localhost/test-portuale sh -c 'ls -ln /TEST /usr/local/bin'

# podman run --rm \
#  -v ./differential-test-bed/scripts:/TEST/scripts \
#  -v ./differential-test-bed/logs:/TEST/logs \
#  -v /home/vivo/repo/portage/PORTING/target/release:/usr/local/bin \
#  localhost/test-portuale


# sudo usermod --add-subuids 100000-1065535 --add-subgids 100000-165535 "$(whoami)"
# podman run --rm -ti --user 100000 localhost/test-portuale:latest

# #EMERGE="/usr/bin/emerge --autounmask-backtrack=y"
# EMERGE="/usr/bin/emerge"
# EMERGE="/usr/local/bin/portuale emerge"
# 
# ${EMERGE} -tp app-editors/vim
# ${EMERGE} -ptv --getbinpkg=y app-editors/vim
# USE="-X -wayland" ${EMERGE} -p --columns app-editors/vim
# ${EMERGE} -p --getbinpkg=n kde-apps/kdecore-meta
# ${EMERGE} -p =app-portage/gentoolkit-0.8.0::gentoo
# ${EMERGE} -p '>=app-portage/eix-0.36.9'
