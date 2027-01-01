#!/bin/bash
# Builds dist/grayline_VERSION_all.deb for Ubuntu 24.04, Debian 13 and newer.
set -e
cd "$(dirname "$0")/.."; v="${1:-1.2.0}"; d="$(mktemp -d)"; trap 'rm -rf "$d"' EXIT
mkdir -p "$d/DEBIAN" "$d/usr/bin" "$d/usr/share/grayline" "$d/usr/share/applications" "$d/usr/share/icons/hicolor/scalable/apps" "$d/usr/share/doc/grayline" dist
cp -r ham891 ui "$d/usr/share/grayline/"; find "$d" -name __pycache__ -prune -exec rm -rf {} +
cp ui/grayline.svg "$d/usr/share/icons/hicolor/scalable/apps/grayline.svg"; cp README.md "$d/usr/share/doc/grayline/"; cp LICENSE "$d/usr/share/doc/grayline/copyright"
printf '#!/bin/sh\ncd /usr/share/grayline && exec python3 -B -m ham891 "$@"\n' > "$d/usr/bin/grayline"
printf '[Desktop Entry]\nType=Application\nName=Grayline\nComment=Ham station, APRS, net control and field deployments\nExec=grayline\nIcon=grayline\nCategories=HamRadio;Network;\nStartupWMClass=ham891\n' > "$d/usr/share/applications/grayline.desktop"
cat > "$d/DEBIAN/control" <<C
Package: grayline
Version: $v
Architecture: all
Maintainer: Grayline project <noreply@example.invalid>
Section: hamradio
Priority: optional
Depends: python3 (>= 3.10), python3-numpy, python3-serial, python3-gi, gir1.2-webkit2-4.1, python3-dbus, python3-cairo, python3-pil, alsa-utils
Recommends: libhamlib-utils, wsjtx, poppler-utils
Suggests: pat
Description: Ham station in one window
 FT8, Morse, Winlink, radio control, spots and logging on HF, and APRS, net control and field forms on VHF and UHF, and Meshtastic.
C
chmod -R u=rwX,go=rX "$d"; chmod 755 "$d/usr/bin/grayline"
dpkg-deb --root-owner-group --build "$d" "dist/grayline_${v}_all.deb"
