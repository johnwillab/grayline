"""The app window: GTK and WebKit on Linux, Edge's WebView2 on Windows, or the person's own browser when neither is there."""
import importlib.util
import signal
import sys
import threading
import time
import webbrowser

from . import tools


def choose(browser=False):
    if browser:
        return "browser"
    if not tools.WINDOWS:
        try:
            _gtk()
            return "gtk"
        except (ImportError, ValueError):
            pass
    return "webview" if importlib.util.find_spec("webview") else "browser"


def run(kind, url, station):
    {"gtk": run_gtk, "webview": run_webview, "browser": run_browser}[kind](url, station)


def say(text):
    """One line to someone who may have no terminal."""
    if tools.WINDOWS:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, "Grayline", 0x40)
    else:
        print(text, file=sys.stderr)
        tools.notify("Grayline", text)


def ask_first(station, asked):
    """True when closing should wait: the radio is connected and hasn't been put back yet."""
    if asked or not station.radio.connected or not station.session.ready or station.radio.manual:
        return False
    asked.append(1)
    if station.keyed_at or station.tx_on or station.activity == "winlink":
        station.stop_tx("Window closed")
    threading.Timer(20, lambda: asked.clear() if station.fin["stage"] != "working" else None).start()
    return True


def stop_sending(station):
    """What the Stop button does, for when there is no page to press it on."""
    try:
        station.field.stop()
    finally:
        station.stop_tx("The window failed and was opened again")


def run_webview(url, station):
    import webview
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    w = webview.create_window("Grayline", url, width=1280, height=860, min_size=(800, 560), text_select=True)
    asked, done = [], []

    def closing():
        if not done and ask_first(station, asked):
            threading.Thread(target=w.evaluate_js, args=("dispatchEvent(new Event('closing'))",), daemon=True).start()
            return False

    def finish():
        done.append(1)
        station.shutdown()
        w.destroy()
    w.events.closing += closing
    station.close_window = lambda: threading.Thread(target=finish, daemon=True).start()
    webview.start(gui="edgechromium" if tools.WINDOWS else None, private_mode=True)
    station.shutdown()


def run_browser(url, station):
    """No window of our own. The page checks in twice a second, so a closed tab is noticed and nothing is left running."""
    done = threading.Event()
    station.close_window = done.set
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    if not webbrowser.open(url):
        print(f"Open this address in your web browser: {url}", flush=True)
    while not done.wait(1):
        gone = time.monotonic() - station.last_poll if station.last_poll else 0
        if gone > 150:                      # browsers slow a hidden tab down to once a minute
            if station.tx_on or station.keyed_at or station.activity != "idle":
                station.stop_tx("The page was closed")
                station.stop_all()
            break


def _gtk():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("WebKit2", "4.1")
    from gi.repository import Gio, GLib, Gtk, WebKit2
    return Gio, GLib, Gtk, WebKit2


def run_gtk(url, station):
    Gio, GLib, Gtk, WebKit2 = _gtk()
    GLib.set_prgname("ham891")
    w = Gtk.Window(title="Grayline")
    w.set_default_size(1280, 860)
    try:
        w.set_icon_from_file(str(tools.HERE / "ui" / "grayline.svg"))
    except GLib.Error:
        w.set_icon_name("network-wireless")
    v = WebKit2.WebView()
    v.connect("context-menu", lambda *a: True)
    home = url.split("?")[0]

    def outside(uri):
        if uri.startswith(("http://", "https://")):
            Gio.AppInfo.launch_default_for_uri(uri, None)

    def policy(_, d, kind):
        """The app's own page and the form frame stay here. Everything else goes to the web browser."""
        if kind == WebKit2.PolicyDecisionType.NEW_WINDOW_ACTION:
            outside(d.get_navigation_action().get_request().get_uri())
            d.ignore()
            return True
        if kind == WebKit2.PolicyDecisionType.NAVIGATION_ACTION:
            uri = d.get_navigation_action().get_request().get_uri()
            if not uri.startswith((home, "http://localhost:", "about:", "blob:", "data:")):
                if d.get_navigation_action().is_user_gesture():
                    outside(uri)
                d.ignore()
                return True
        return False
    v.connect("decide-policy", policy)
    v.load_uri(url)
    w.add(v)
    loop = GLib.MainLoop()          # not Gtk.main(): its exit can hang when the screen is locked

    asked = []

    def closing(*_):
        """First press with the radio connected: unkey, then ask about putting it back. Second press just closes."""
        if not ask_first(station, asked):
            return finish()
        v.run_javascript("dispatchEvent(new Event('closing'))", None, None)
        return True

    def finish(*_):
        station.shutdown()          # radio and PTT first, before any window cleanup
        loop.quit()
        return False
    died = []

    def page_died(*_):
        """The Stop button is on the page, so nothing may go on sending while it's gone. Stop, then bring the page back."""
        threading.Thread(target=stop_sending, args=(station,), daemon=True).start()
        died.append(time.monotonic())
        if len(died) < 4 or died[-1] - died[-4] > 60:
            v.load_uri(url)
        else:                                                 # it dies as fast as it comes back
            asked.append(1)                                   # so the first press on X closes
            w.remove(v)
            w.add(Gtk.Label(label="Grayline's window keeps failing on this computer. Sending has stopped.\nClose this window and open Grayline again."))
            w.show_all()
    v.connect("web-process-terminated", page_died)
    w.connect("delete-event", closing)
    station.close_window = lambda: GLib.idle_add(finish)
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        GLib.unix_signal_add(GLib.PRIORITY_HIGH, s, finish)
    w.show_all()
    loop.run()
