# Grayline
> **Early test version.** It has been tested with pretend radios on Linux and Windows. Only an older version has been used on the air, and only with a
> Yaesu FT-891. Try your first transmission into a dummy load, stay near the radio, and please report what happens under Issues.

A whole ham station in one window, for Linux and Windows. Two sides, switched at the top left:
- **HF station**: FT8, FT4, JT9, automatic Morse, keyboard modes, SSTV, WSPR, Winlink mail with forms, radio control, spots, maps and the log.
- **VHF, UHF and field**: APRS map and messages, net control, deployments, ICS forms and a searchable field binder.

The first time it opens, Setup asks about you, your radio and your antenna, then a two-minute tour shows you around. Both are in Settings later.
**Try it with a pretend radio** opens a practice window that can't reach a real one.

## What it works with
| Connection | How |
|---|---|
| Yaesu FT-891 by USB | Grayline's own driver. The only radio it has been used with on the air |
| About 300 other radios by USB or serial | [Hamlib](https://hamlib.github.io), from Icom, Kenwood, Yaesu, Elecraft, Xiegu, FlexRadio and others |
| A radio another program shares | flrig or rigctld, on this computer or the network |
| A radio with no control cable | You turn the dial; Grayline does the sound and the timing |
| Keying | By command, a serial port's RTS or DTR line, VOX, or a sound adapter's own pin (Linux) |
| VHF and UHF packet | Any KISS TNC or radio: Bluetooth LE, USB, serial, paired Bluetooth, or network (Dire Wolf) |
| TYT UVL-15W | Also live tuning and reading channels, over Bluetooth |

What it can't do: a radio only gets the controls its Hamlib driver has. Channel programming is only for the UVL-15W and is locked until it has
been proven. 60 meters is left out. Encrypted and digital voice (DMR, D-STAR, Fusion) aren't supported.

## Install
**Ubuntu, Debian, Mint, Raspberry Pi OS, Fedora, Arch:** download this folder and run `./install.sh`. It says which packages are missing and the
command that installs them. On Ubuntu and Debian you can also build a package with `packaging/deb.sh`.

**Windows 10 and 11:** download `Grayline-Setup.exe` from [Releases](https://github.com/johnwillab/grayline/releases), or build it with `packaging/windows.ps1`. It includes Hamlib, Pat,
ardopcf and Poppler. Install [WSJT-X](https://wsjt.sourceforge.io/wsjtx.html) too, for FT8, FT4, JT9 and WSPR. The file isn't signed, so Windows
will warn about it the first time.

**The field binder** can be any PDF: save it in Downloads and choose it on the Binder page. You can read and search it without internet. Checklists
and job pages are only filled in from a binder laid out like the YARES one.

If a helper program is missing, only its part is off. Settings, Open Setup, Extras lists them.

## The log
- FT8, FT4 and JT9 contacts log themselves. For the rest, type a callsign at the top of the Log page and press Enter. The frequency and mode follow
  your radio, and it shows who they are and whether you've worked them before.
- **From a park:** set your park under Contest and park. Grayline counts toward the 10 contacts an activation needs and saves one file for each park
  and UTC day, named the way [Parks on the Air](https://docs.pota.app) asks. You upload it on their site.
- **World Radio League:** save your key in Settings, and each contact goes there a few seconds after you log it, with its name, state, grid and parks.
  Changes go both ways: an edit here is made there too, and a contact or correction made there comes back here. When it refuses one, the log says why
  and sends it again once you've fixed it.
- Names come from the public US and Canadian license records. They are remembered for 90 days, so they also work without internet.

## Transmitting
- Nothing transmits until you press something that says so. **Stop** and the Esc key always end it, on every page.
- Grayline keeps to your license's US segments and the bands you chose. Elsewhere it knows only the widest band edges for your region, so you must
  keep to your own country's rules. **You are the control operator.**
- A watchdog ends any transmission that runs too long, and digital power is held under the limit you set when the radio can report it.
- How the radio was set is saved when it connects and put back when you finish.

## If something doesn't work
- **"This account may not use serial ports yet" (Linux):** run `sudo usermod -aG dialout $USER`, then sign out and back in. Arch uses `uucp`.
- **The radio isn't answering:** the speed in Setup must match the radio's own menu, and no other program may be using the port.
- **It transmits but there's no power:** Setup, Sound: check *To the radio*, and try *Plain USB* if your radio has no data mode.
- **Keying from a sound adapter's pin (Linux):** the account needs access to it. Put this in `/etc/udev/rules.d/60-grayline.rules` and replug:
  `KERNEL=="hidraw*", ATTRS{idVendor}=="0d8c", TAG+="uaccess"`

## Where things are kept
Linux `~/.config/ham891` (its first name), Windows `%APPDATA%\Grayline`. Nothing is sent anywhere except the services you use: spots, callsign
lookups, Winlink, weather, and World Radio League or a DX cluster if you turn them on.

## For developers
`python3 -m ham891 --sim` runs with the pretend radio. `python3 -m pytest tests` runs the tests; `tests/e2e_*.py` use real decoders and sound loops.
Nothing in the tests talks to World Radio League: `tests/fake_wrl.py` stands in for it and refuses what its API document says it refuses.
The Windows installer also carries these programs, unchanged, each under its own license: [Hamlib](https://github.com/Hamlib/Hamlib/tree/4.7.2),
[Pat](https://github.com/la5nta/pat/tree/v1.1.0), [ardopcf](https://github.com/pflarue/ardop/tree/1.0.4.1.3) and
[Poppler](https://github.com/oschwartz10612/poppler-windows/tree/v26.09.0-0). The links lead to their source code.

Licensed under the GNU GPL version 3 or later. Parts of the UVL-15W code come from [CHIRP](https://chirpmyradio.com).
