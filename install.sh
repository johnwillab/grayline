#!/bin/bash
# Adds Grayline to the app menu and the terminal. Run again after moving this folder. Changes nothing outside your home folder.
set -e
here="$(cd "$(dirname "$0")" && pwd)"
if command -v apt >/dev/null; then how="sudo apt install"; py="python3-numpy python3-serial python3-gi gir1.2-webkit2-4.1 python3-dbus python3-cairo python3-pil"; more="libhamlib-utils wsjtx poppler-utils alsa-utils"
elif command -v dnf >/dev/null; then how="sudo dnf install"; py="python3-numpy python3-pyserial python3-gobject webkit2gtk4.1 python3-dbus python3-cairo python3-pillow"; more="hamlib wsjtx poppler-utils alsa-utils"
elif command -v pacman >/dev/null; then how="sudo pacman -S"; py="python-numpy python-pyserial python-gobject webkit2gtk-4.1 python-dbus python-cairo python-pillow"; more="hamlib wsjtx poppler alsa-utils"
else how="Install with your package manager:"; py="numpy, pyserial, pygobject, webkit2gtk 4.1, dbus-python, pycairo, pillow for Python 3"; more="hamlib, wsjtx, poppler, alsa-utils"; fi
if ! python3 -c "import sys; assert sys.version_info >= (3, 10); import numpy, serial, cairo, PIL" 2>/dev/null; then echo "Grayline needs Python 3.10 or newer and some packages first:"; echo "  $how $py"; exit 1; fi
python3 -c "import gi; gi.require_version('WebKit2','4.1')" 2>/dev/null || { echo "Without the window package, Grayline opens in your web browser. For its own window:"; echo "  $how $py"; }
missing=""; for c in arecord rigctld jt9 pdftotext; do command -v $c >/dev/null || missing="$missing $c"; done
[ -z "$missing" ] || { echo "Optional helpers not found:$missing. To get them:"; echo "  $how $more"; }
command -v pat >/dev/null || echo "For Winlink mail, install Pat from https://getpat.io"
command -v ardopcf >/dev/null || echo "For Winlink by radio, put ardopcf from https://github.com/pflarue/ardop/releases in ~/.local/bin"
id -nG | grep -qwE "dialout|uucp" || echo "To use a radio by cable: sudo usermod -aG dialout $USER, then sign out and back in. (On Arch the group is uucp.)"
mkdir -p ~/.local/bin ~/.local/share/applications ~/.local/share/icons
# The desktop remembers icons by file name, so a changed icon needs a new name to show up.
icon=~/.local/share/icons/grayline-$(sha256sum "$here/ui/grayline.svg" | cut -c1-8).svg
rm -f ~/.local/share/icons/grayline-????????.svg; cp "$here/ui/grayline.svg" "$icon"
for n in ham891 grayline; do printf '#!/bin/bash\ncd "%s" && exec python3 -m ham891 "$@"\n' "$here" > ~/.local/bin/$n; chmod +x ~/.local/bin/$n; done
cat > ~/.local/share/applications/ham891.desktop <<D
[Desktop Entry]
Type=Application
Name=Grayline
Comment=Ham station, APRS, net control and field deployments
Exec=$HOME/.local/bin/ham891
Icon=$icon
Categories=HamRadio;Network;
StartupWMClass=ham891
D
echo "Installed. Open Grayline from the app menu."
