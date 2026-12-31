"""Finds and starts the separate programs Grayline uses, on Linux and Windows."""
import os
import pathlib
import shutil
import subprocess
import sys

WINDOWS = sys.platform == "win32"
HERE = pathlib.Path(getattr(sys, "_MEIPASS", pathlib.Path(__file__).parent.parent))
QUIET = {"creationflags": 0x08000000} if WINDOWS else {}            # no black console windows

# program: (what it's for, what stops working without it, where to get it, Ubuntu and Debian package)
ENGINES = {
    "rigctld": ("Hamlib", "Controlling radios other than the FT-891", "https://github.com/Hamlib/Hamlib/releases", "libhamlib-utils"),
    "jt9": ("WSJT-X", "FT8, FT4 and JT9", "https://wsjt.sourceforge.io/wsjtx.html", "wsjtx"),
    "wsprd": ("WSJT-X", "WSPR beacons", "https://wsjt.sourceforge.io/wsjtx.html", "wsjtx"),
    "pat": ("Pat", "Winlink mail", "https://getpat.io", ""),
    "ardopcf": ("ardopcf", "Winlink by radio", "https://github.com/pflarue/ardop/releases", ""),
    "pdftotext": ("Poppler", "The field binder", "https://github.com/oschwartz10612/poppler-windows/releases", "poppler-utils"),
}


def folders():
    from . import config
    out = [HERE / "tools", config.ROOT / "tools"]
    if WINDOWS:
        files = [pathlib.Path(os.environ[k]) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(k)]
        out += [pathlib.Path("C:/WSJT/wsjtx/bin")]
        for f in files:
            for pat in ("wsjtx/bin", "WSJT/wsjtx/bin", "hamlib*/bin", "Pat*", "ardop*", "poppler*/Library/bin", "Programs/Pat*"):
                out += sorted(f.glob(pat), reverse=True)
    return out


def find(name):
    """The full path of a program, or None."""
    exe = name + ".exe" if WINDOWS else name
    for d in folders():
        for f in (d / exe, *(d.glob(f"*/{exe}") if d.is_dir() else ()), *(d.glob(f"*/bin/{exe}") if d.is_dir() else ())):
            if f.is_file():
                return str(f)
    return shutil.which(name)


def path(name):
    """For a command line. A missing program then fails with FileNotFoundError, as usual."""
    return find(name) or name


def run(cmd, **kw):
    return subprocess.run([path(cmd[0]), *map(str, cmd[1:])], **{**QUIET, **kw})


def popen(cmd, **kw):
    return subprocess.Popen([path(cmd[0]), *map(str, cmd[1:])], **{**QUIET, **kw})


_job = None


def tied(cmd, **kw):
    """popen for something that must never outlive the app, because it may hold a transmit line on."""
    global _job
    if not WINDOWS:
        keep = shutil.which("setpriv")
        return subprocess.Popen([*([keep, "--pdeathsig", "TERM", "--"] if keep else []), path(cmd[0]), *map(str, cmd[1:])], **kw)
    p = popen(cmd, **kw)
    try:                                        # a Windows "job" that ends its programs when this one goes away
        import ctypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = ctypes.c_void_p
        if not _job:
            _job = k.CreateJobObjectW(None, None)
            info = (ctypes.c_byte * 144)()      # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on 64-bit; LimitFlags is at byte 16
            ctypes.c_uint32.from_buffer(info, 16).value = 0x2000
            k.SetInformationJobObject(ctypes.c_void_p(_job), 9, ctypes.byref(info), 144)
        k.AssignProcessToJobObject(ctypes.c_void_p(_job), ctypes.c_void_p(int(p._handle)))
    except (OSError, AttributeError):
        pass
    return p


def engines():
    """What's installed, for the Setup page."""
    return [{"id": k, "name": n, "for": f, "link": u, "package": p, "ok": bool(find(k))} for k, (n, f, u, p) in ENGINES.items()]


def country_file():
    """WSJT-X brings a list of callsign prefixes."""
    jt = find("jt9")
    out = [pathlib.Path(jt).parent.parent / "share/wsjtx/cty.dat"] if jt else []
    out += [d / "cty.dat" for d in folders()]
    return [*out, pathlib.Path("/usr/share/wsjtx/cty.dat"), pathlib.Path("/usr/share/hamradio-files/cty.dat")]


def notify(title, text):
    """A desktop notice. Never raises."""
    try:
        if WINDOWS:
            script = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing;$n=New-Object System.Windows.Forms.NotifyIcon;"
                      "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
                      "$n.ShowBalloonTip(8000,$env:GL_TITLE,$env:GL_TEXT,'Info');Start-Sleep 9;$n.Dispose()")
            popen(["powershell", "-NoProfile", "-Command", script], env={**os.environ, "GL_TITLE": title, "GL_TEXT": text or " "},
                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            popen(["notify-send", "-a", "Grayline", title, text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
