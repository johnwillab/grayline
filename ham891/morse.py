"""Morse contacts for someone who doesn't know Morse: finds who is calling, answers at their speed, trades reports, logs it.

Contact decides what to say from the text alone, so it can be tested without a radio. Morse runs it on the air."""
import collections
import random
import re
import time

from . import bands, config, guard
from .digital import ID_EVERY
from .errors import Busy
from .modes import cw

HALF = 60                                      # Hz either side of our tone that must be legal and quiet
MATCH = 48                                     # Hz: closer than this is the same station
GIVE_UP = 20 * 60                              # seconds to wait for a chosen station
SEARCH = bands.SEARCH
DWELL = 15                                     # seconds on each step of a search
CALL = re.compile(r"(?:[A-Z0-9]{1,3}/)?(?:[A-Z]{1,2}|[0-9][A-Z])[0-9]{1,2}[A-Z]{1,4}(?:/[A-Z0-9]{1,4})?")
RST = re.compile(r"(?:^| |R|S|T)([3-5])([1-9N])([1-9N])(?= |$|[A-Z*])")
STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD "
             "TN TX UT VT VA WA WV WI WY DC".split())
WORDS = {"CQ": "calling anyone", "DE": "this is", "K": "(go ahead)", "KN": "(go ahead, only you)", "BK": "(back to you)", "SK": "(finished)",
         "AR": "(end of message)", "R": "received", "RR": "received", "TU": "thank you", "TNX": "thanks", "TKS": "thanks", "THX": "thanks",
         "UR": "your", "RST": "signal report", "ES": "and", "FER": "for", "FB": "great", "GM": "good morning", "GA": "good afternoon",
         "GE": "good evening", "GN": "good night", "OM": "friend", "YL": "friend", "HW": "how do you copy", "HW?": "how do you copy?", "CPY": "copy", "CPY?": "copy?",
         "AGN": "again", "AGN?": "again?", "PSE": "please", "NAME": "my name is", "OP": "operator", "QTH": "my location is", "WX": "weather",
         "RIG": "my radio is", "ANT": "antenna", "PWR": "power", "W": "watts", "QRZ?": "who is calling?", "QRZ": "who is calling?",
         "QRL?": "is this frequency in use?", "QRL": "this frequency is in use", "QSL": "confirmed", "QSL?": "did you get that?", "QSO": "contact",
         "QRM": "interference", "QRN": "static", "QSB": "fading", "QRP": "low power", "QRS": "please send slower", "QSY": "changing frequency",
         "73": "best regards", "72": "best regards", "88": "love and kisses", "POTA": "Parks on the Air", "SOTA": "Summits on the Air",
         "TEST": "contest", "EE": "(bye)", "E E": "(bye)", "HPE": "hope", "CUL": "see you later", "CUAGN": "see you again", "VY": "very",
         "DR": "dear", "ABT": "about", "HR": "here", "IS": "is", "NR": "number", "NR?": "number?", "?": "please repeat", "P2P": "park to park", "+": "(end of message)"}
NO_RST = re.compile(r"FIELD|\bFD\b|NAQP|SWEEP|\bSS\b")                # contests that trade no signal report


def near(a, b):
    """At most one letter wrong, missing or extra."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    i = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
    return a[i + 1:] == b[i + 1:] or a[i:] == b[i + 1:] or a[i + 1:] == b[i:]


def calls_in(text):
    return [w for w in text.replace("?", " ").replace("=", " ").split() if CALL.fullmatch(w) and not re.fullmatch(r"(UR|R|S|T)?[1-5E][1-9N]+N?N?", w)]


def names(text, call):
    """Is this callsign in the text? Allows one wrong letter and stray gaps."""
    if len(call) < 4:
        return call in text.split()
    t = text.replace(" ", "")
    return any(near(t[i:i + n], call) and t[i:i + n] for n in (len(call), len(call) - 1, len(call) + 1) for i in range(len(t) - n + 1))


def sender(text, not_me=""):
    """Whose callsign this over gives as its own."""
    good = [c for c in calls_in(text) if not (not_me and near(c, not_me))]
    after = [b for a, b in zip(text.split(), text.split()[1:]) if a == "DE" and b in good]
    if after:
        return collections.Counter(after).most_common(1)[0][0]
    return collections.Counter(good).most_common(1)[0][0] if good else ""


def report(text):
    m = RST.search(text)
    return "".join(m.groups()).replace("N", "9") if m else ""


def free(text):
    """The sender is calling anyone, or has just finished with somebody."""
    w = text.split()
    return "CQ" in w or "QRZ" in text or bool(re.search(r"\b(73|72|SK|E E|EE)\b[ A-Z0-9/]*$", text)) or w[-2:-1] == ["TU"] or w[-1:] == ["TU"]


def again(text):
    return bool(re.search(r"\b(AGN|RPT|NIL|(RST|NAME|QTH|NR|STATE|ST) ?\?)|^[ ?]*\?+[ ?]*$", text))


def asked(text):
    """Which part they want again: a person repeats just that, not the whole message."""
    t, out = text.replace(" ?", "?"), []
    for k, w in (("rst", "RST"), ("name", "NAME|OP"), ("state", "QTH|STATE|ST|SPC"), ("nr", "NR|EXCH")):
        if re.search(rf"\b(?:{w})(?:\?| (?:PSE )?AGN\b)|\b(?:AGN|PSE) (?:UR )?(?:{w})\b", t):
            out.append(k)
    return out


def details(text):
    out = {"rcvd": report(text)}
    m = re.search(r"\b(?:NAME|OP)(?: IS| HR)? ([A-Z]{2,12})\b", text)
    if m and m[1] not in WORDS:
        out["name"] = m[1].title()
    m = re.search(r"\bQTH(?: IS| HR| NR)? ([A-Z]{2,14}(?: [A-Z]{4,12})?)", text)
    if m:
        out["qth"] = m[1].title()
    m = re.search(r"[1-9N][1-9N] ([A-Z]{2})\b", text) or re.search(r"\bQTH [A-Z ]*?\b([A-Z]{2})\b", text)
    if m and m[1] in STATES and not (m[1] == "DE"):                  # DE nearly always means "this is"
        out["state"] = m[1]
    return {k: v for k, v in out.items() if v}


def explain(text):
    """The same message in ordinary English."""
    text = text.replace("E E", "EE")
    out = []
    for w in text.split():
        m = re.fullmatch(r"(?:UR|R)?([3-5])([1-9N])([1-9N])", w)
        x = "".join(m.groups()).replace("N", "9") if m else WORDS.get(w, w if CALL.fullmatch(w) or any(c.isdigit() for c in w) or w in STATES or "*" in w else w.lower())
        if not out or out[-1] != x:
            out.append(x)
    return " ".join(out).replace("your signal report", "your signal is")


class Contact:
    """One contact, answering or calling. hear() takes each finished over, tick() runs while it's quiet; both return what to send."""

    def __init__(self, cfg, call="", park="", brief=False, t=0.0):
        self.cfg, self.my = cfg, cfg["mycall"]
        self.dx, self.asked, self.votes = call, call, collections.Counter()
        self.cq, self.park = not call, park
        self.kind = "park" if brief or park or (not call and cfg["my_park"]) else "chat"      # chat, park, contest, or name (CWT and SST)
        self.state = "check" if self.cq else "wait"
        self.began = self.at = t
        self.tries = self.repeats = self.cqs = 0
        self.signed, self.told, self.patience = True, "", 9.0
        self.snr, self.got, self.note, self.log_it, self.over = 20.0, {}, "Making sure the frequency is free" if self.cq else "Waiting for them to finish or call CQ", False, False

    @property
    def brief(self):
        return self.kind != "chat"

    @property
    def rst(self):
        if self.kind == "contest":
            return "" if NO_RST.search(self.cfg["contest"]["name"]) else "599"
        return "" if self.kind == "name" else "599" if self.snr >= 19 else "579" if self.snr >= 14 else "559" if self.snr >= 9 else "539"

    # -- the messages. Each holds only what the other station needs at that point, and is short because they expect it to be.
    @property
    def _name(self):
        return (self.cfg["name"].upper().split() or [""])[0]

    @property
    def exch(self):
        """The contest exchange, without the signal report."""
        if self.kind == "name":
            return f"{self._name} {self.cfg['state']}" if self._name else ""
        c = self.cfg["contest"]
        return " ".join(x for x in (c["send"].upper(), f"{c['next']:03d}" if c["serial"] else "") if x) if c["name"] else ""

    def _what(self, text):
        """What sort of contact their CQ is for, which decides what they expect to hear."""
        if re.search(r"\b(SST|CWT)\b", text):
            self.kind = "name"
        elif re.search(r"\b(TEST|FD|MST|NAQP)\b", text):
            self.kind = "contest"
        elif re.search(r"\b(POTA|SOTA|WWFF)\b", text):
            self.kind = "park"

    def _call(self, twice=False):
        self.tries += 1
        self.state, self.note = "called", f"Calling {self.dx}"
        if self.brief:
            return f"{self.my} {self.my}" if twice else self.my
        return f"DE {self.my} {self.my} K"

    def _exchange(self, again=False, extra=()):
        """Report first, then only what this kind of contact trades. Said twice if they're weak or asked again."""
        self.note, self.told = f"Sending {self.dx} their report", self.dx
        two = again or self.snr < 9
        say = lambda *w: [x for v in w if v for x in ((v, v) if two else (v,))]
        r = self.rst.replace("9", "N")
        to = [self.dx] if self.cq else []
        if self.kind in ("contest", "name"):
            w = to + say(r, self.exch)
        elif self.kind == "park":
            w = to + ["TU"] + say(r, self.cfg["state"])
        else:
            w = to + ["TU", "UR"] + say(r)
            if self._name and ("name" in self.got or "name" in extra):
                w += ["NAME", self._name]
            if "qth" in self.got or "state" in self.got or "state" in extra:
                w += ["QTH", self.cfg["state"]]
        return " ".join(w + ["DE", self.my] + (["K"] if not self.brief else []))

    def _fill(self, parts):
        """Just the piece they asked for."""
        out = []
        for k in parts:
            if k in ("state", "nr") and self.kind in ("contest", "name"):
                k, v = "exch", self.exch
            elif k == "nr":
                continue
            else:
                v = {"rst": self.rst.replace("9", "N"), "name": self._name, "state": self.cfg["state"] if self.brief else self.cfg["qth"].strip().upper() or self.cfg["state"]}[k]
            if v and v not in out:
                out += [v, v]
        self.note = f"Repeating what {self.dx} asked for"
        return " ".join(out)

    def _cq(self):
        self.cqs += 1
        self.state, self.note = "cq", f"Calling CQ, {self.cqs} of 8"
        self.patience = random.uniform(7.5, 10.5)                    # nobody calls on a timer
        kind = "POTA " if self.cfg["my_park"] else ""
        return f"CQ CQ {kind}DE {self.my} {self.my} K"

    def _stop(self, note):
        self.over, self.note, self.state = True, note, "stopped"
        return ""

    def _finish(self):
        """Close politely. In a short exchange nothing more is needed, as long as our last message had our callsign in it."""
        self.log_it, self.state, self.note = True, "done", f"Finished with {self.dx}"
        self.over = True
        if self.brief and not self.cq:
            return "" if self.signed else f"73 DE {self.my}"
        fixed = f"{self.dx} " if self.cq and self.told != self.dx else ""      # they corrected their callsign: show we have it
        return f"{fixed}TU 73 DE {self.my}" + ("" if self.brief else " SK")

    # -- what they said
    def _learn(self, text, snr):
        self.snr = snr
        for k, v in details(text).items():
            self.got.setdefault(k, v)
        if self.kind in ("contest", "name"):
            w = [x for x in text.split() if x not in WORDS and not RST.fullmatch(x) and x not in calls_in(text) and not near(x, self.my)]
            if w:
                self.got.setdefault("exch", " ".join(w)[:40])
                if w[-1] in STATES:
                    self.got.setdefault("state", w[-1])
        for c in calls_in(text):                                     # they may correct a letter we misread
            if near(c, self.dx) and not near(c, self.my):
                self.votes[c] += 1
        if self.cq and self.votes:
            self.dx = self.votes.most_common(1)[0][0]

    def hear(self, text, snr, t):
        return self._sign(self._hear(text, snr, t))

    def tick(self, t):
        """Nobody is sending. Has it been quiet long enough to act?"""
        return self._sign(self._tick(t))

    def _sign(self, msg):
        if msg:
            self.signed = self.my in msg.split()
        return msg

    def _hear(self, text, snr, t):
        self.at = t
        me = names(text, self.my)
        others = [c for c in calls_in(text) if not near(c, self.my) and not (self.dx and near(c, self.dx))]
        if self.state in ("check", "check2"):
            return self._stop("Someone is using this frequency. Try again and the app will look for another.")
        if self.state == "wait":
            if others and not names(text, self.dx) and "DE" in text.split() and sender(text, self.my) in others:
                self.note = f"That sounds like {sender(text, self.my)}, not {self.dx}"
                return ""
            self._what(text)
            if self.kind == "contest" and not self.exch:
                return self._stop(f"{self.dx} is in a contest and expects a set exchange. Fill it in under Log, Contest and park, then press Call again.")
            if self.kind == "name" and not self.exch:
                return self._stop(f"{self.dx} expects your first name. Add it in Settings, then press Call again.")
            if free(text) or me:
                self.snr = snr
                return self._try()
            self.note = f"{self.dx} is talking to someone else. Waiting"
            return ""
        if self.state == "called":
            last = (text.replace(" ?", "?").split() or [""])[-1]
            if me and last.endswith("?") and near(last[:-1], self.my) and not report(text):      # "KD7XAB?": checking they have it right
                return self._try(True)
            if me or (report(text) and not others):
                self._learn(text, snr)
                self.state = "sent"
                return self._exchange(extra=asked(text))
            if again(text) or (text.endswith("?") and not others):
                return self._try(True)
            if free(text) and not others:
                return self._try()
            self.state, self.note = "wait", f"{self.dx} answered someone else. Waiting to try again"
            return ""
        if self.state == "sent":
            self._learn(text, snr)
            want = asked(text)
            if want or again(text):
                if self.repeats >= 3:
                    return self._stop(f"{self.dx} still couldn't copy after three repeats, so this isn't logged.")
                self.repeats += 1
                return self._fill(want) or self._exchange(again=True)
            if self.cq and not self.got.get("rcvd") and not re.search(r"\b(73|TU|R|RR)\b", text):
                if self.repeats < 2:
                    self.repeats += 1
                    return "RST?"
                return self._stop(f"{self.dx} never sent a report I could read, so this isn't logged. You can log it by hand if you caught it.")
            return self._finish()
        if self.state == "cq":
            if "CQ" in text.split():
                return ""
            who = sender(text, self.my)
            if who:
                self.dx = who
                self._learn(text, snr)
                self.state = "sent"
                return self._exchange()
            if len(text.replace(" ", "")) >= 3 and self.repeats < 3:
                self.repeats += 1
                self.note = "Someone answered, but the callsign wasn't clear. Asking again"
                return "AGN?"
        return ""

    def _try(self, twice=False):
        if self.tries >= 4:
            return self._stop(f"{self.dx} didn't answer after four calls.")
        return self._call(twice)

    def _tick(self, t):
        quiet = t - self.at
        if self.state == "check" and quiet > 4:
            self.state, self.at = "check2", t
            return f"QRL? DE {self.my}"
        if self.state == "check2" and quiet > 4 or self.state == "cq" and quiet > self.patience:
            if self.cqs >= 8:
                return self._stop("No answer after eight calls. Try another frequency, or the other band.")
            return self._cq()
        if self.state == "called" and quiet > 9:
            self.state, self.note = "wait", f"No answer yet. Waiting for {self.dx} to call again"
        if self.state == "wait" and t - self.began > GIVE_UP:
            return self._stop(f"Stopped waiting for {self.dx}.")
        if self.state == "sent" and quiet > 14:
            if self.repeats < 1:
                self.repeats += 1
                return self._exchange(again=True)
            return self._stop(f"{self.dx} went quiet before confirming, so this isn't logged. Log it by hand if you think they heard you.")
        return ""


# what the buttons send, in words a non-operator can choose from
SAY = {"call": ("Send my call", "{my} {my}"), "again": ("Ask them to repeat", "AGN?"), "slower": ("Ask them to slow down", "PSE QRS"),
       "report": ("Send their report", "UR {rst} {rst} {state} K"), "bye": ("Thanks and goodbye", "TU 73 DE {my} SK")}


class Morse:
    def morse_init(self):
        self.cw_log, self.cw_n, self.cw_heard = collections.deque(maxlen=120), 0, {}
        self.cw_contact, self.cw_reader, self._cw_say = None, None, []
        self.cw = {"tone": 700, "wpm": 0, "search": False, "live": "", "note": "", "call": ""}
        self._cw_dials, self._cw_moved, self._cw_retune = [], 0.0, None

    def cw_start(self, band, dial=None, tone=700, call="", search=False):
        if self.activity == "cw":
            self.digital_stop()
        dial = int(dial or SEARCH[band][3 if band == "20m" else min(2, len(SEARCH[band]) - 1)])
        self.may_start(dial, tone - HALF, tone + HALF, "cw")
        self._begin("cw", dial, tone - HALF, tone + HALF, "cw")
        self.rx.hint = "CW"
        self.cw_contact, self._cw_say, self._cw_retune = None, [], None
        self.st["freq"] = dial
        self.cw_reader = cw.Reader()
        self.cw.update(tone=tone, wpm=0, search=bool(search), live="", note="", call=call)
        self._cw_moved = time.time()
        self._run_digital(self._cw_loop)
        self.log(f"Morse on {band}. " + ("Searching for stations calling CQ." if search else "Listening."), "good")

    def _cw_ready(self):
        if self.activity != "cw":
            raise Busy("Start listening for Morse first.")

    def cw_search(self, on):
        self._cw_ready()
        if on and self.tx_on:
            raise Busy("Finish or stop this contact first.")
        self.cw["search"], self._cw_moved = bool(on), time.time()

    def cw_pick(self, hz, call=""):
        """Choose a signal to listen to. Moves the radio only if the signal isn't already in the passband."""
        self._cw_ready()
        if self.tx_on:
            raise Busy("Finish or stop this contact first.")
        tone = hz - self.st["freq"]
        self.cw["search"] = False
        if not 400 <= tone <= 2400:
            self.may_start(int(hz - 700), 700 - HALF, 700 + HALF, "cw")
            self._cw_retune, tone = int(hz - 700), 700
        self.cw.update(tone=round(tone), call=call.strip().upper(), live="", note="")

    def cw_work(self, call, park=""):
        """Answer this station and carry the contact through to the log."""
        self._cw_ready()
        call = call.strip().upper()
        if self.tx_on:
            raise Busy("Finish or stop this contact first.")
        if not CALL.fullmatch(call) or near(call, self.cfg["mycall"]):
            raise Busy("Their callsign isn't clear yet. Wait for them to send it again, or type it in.")
        guard.check(self._cw_retune or self.radio.freq(), self.cw["tone"] - HALF, self.cw["tone"] + HALF, "cw")
        self._cw_arm(Contact(self.cfg, call, park=park.strip().upper(), t=time.time()))
        h = min((x for x in list(self.cw_heard.values()) if x["call"] == call), key=lambda x: -x["t"], default=None)
        if h and time.time() - h["t"] < 6:                       # they've only just finished calling
            self._cw_first = (h["text"], h["snr"])

    def cw_cq(self):
        self._cw_ready()
        if self.tx_on:
            raise Busy("Finish or stop this contact first.")
        self.cw["search"] = False
        self.cw["tone"] = self.cw_reader.quiet_tone()
        self.cw["call"] = ""
        guard.check(self.radio.freq(), self.cw["tone"] - HALF, self.cw["tone"] + HALF, "cw")
        self._cw_arm(Contact(self.cfg, t=time.time()))

    def _cw_arm(self, c):
        self.abort.clear()
        self.tx_error, self._cw_first, self._cw_say = "", None, []
        self.cw["search"] = False
        self.cw_contact, self.tx_on = c, True
        self.cw["note"], self.cw["call"] = c.note, c.dx

    def cw_send(self, text="", say=""):
        """One message of your own, typed or from a button. The automatic contact stops, so the two never talk over each other."""
        self._cw_ready()
        call = self.cw["call"]
        if say:
            if "{call}" in SAY[say][1] and not call:
                raise Busy("Choose a station or type their callsign first.")
            text = SAY[say][1].format(my=self.cfg["mycall"], call=call, state=self.cfg["state"], rst=(self.cw_contact and self.cw_contact.rst or "599").replace("9", "N"))
        text = " ".join(w for w in "".join(c if c in cw.CODE else " " for c in text.upper()).split())
        if not text:
            raise Busy("Type something to send first.")
        if len(text) > 300:
            raise Busy("That's too long for Morse. Keep it under 300 letters.")
        if self.keyed_at:
            raise Busy("Wait until this message has been sent.")
        if self.cfg["mycall"] not in text and time.time() - self.last_id > ID_EVERY:
            text += f" DE {self.cfg['mycall']}"
        guard.check(self._cw_retune or self.radio.freq(), self.cw["tone"] - HALF, self.cw["tone"] + HALF, "cw")
        self.cw["search"] = False
        self.cw_contact, self.tx_on = None, False
        self.abort.clear()
        self.tx_error, self.cw["note"] = "", "You're sending by hand now. Log the contact yourself when it's done."
        self._cw_say = [text]
        return {"text": text, "means": explain(text), "seconds": round(sum(map(sum, cw.timing(text, self._cw_speed()))))}

    def _cw_speed(self):
        """Theirs, so they can read us, but within reason. Our own setting when nobody has been heard."""
        w = self.cw["wpm"]
        return int(round(max(10, min(25, w)))) if w and not (self.cw_contact and self.cw_contact.cq and self.cw_contact.state in ("check", "check2", "cq")) else self.cfg["cw_wpm"]

    # -- the loop
    def _cw_note(self, who, text, **k):
        self.cw_n += 1
        self.cw_log.append({"id": self.cw_n, "who": who, "t": time.time(), "text": text, "means": explain(text), **k})

    def _cw_loop(self, stop):
        r = self.cw_reader = cw.Reader()
        pos = self.rx.count
        while not stop.wait(0.1):
            if self._cw_retune:
                self.radio.set_freq(self._cw_retune)
                self.st["freq"], self._cw_retune = self._cw_retune, None
                r = self.cw_reader = cw.Reader()
                pos = self.rx.count
            c = self.cw_contact
            if c and not self.tx_on and not c.over:               # Stop was pressed
                self.cw_contact, c, self.cw["note"] = None, None, "Stopped."
            if self._cw_say:
                self._cw_transmit(self._cw_say.pop(0), r)
                pos = self.rx.count
                continue
            if not self._audio_ok():
                pos = 0
                continue
            x, pos = self.rx.fresh(pos)
            overs = r.feed(x) if len(x) else []
            for o in overs:
                self._cw_over(o)
            self._cw_live(r)
            if c and self.tx_on:
                if self._cw_contact_step(c, r, overs):
                    pos = self.rx.count
            if not self.cw["search"]:
                self.tasks.end("text")
            elif not self.tx_on:
                r = self._cw_search_step(r)
                pos = max(pos, self.rx.count - 1200)

    def _cw_mine(self, c, tone):
        return abs(tone - self.cw["tone"]) < (MATCH if not (c and c.cq) else 150 if c.state.startswith("check") else 300)

    def _cw_contact_step(self, c, r, overs):
        """Give the contact what was heard. Sends its reply once the frequency is quiet. True if we transmitted."""
        now, msg, T = time.time(), "", self.cw["tone"]
        if self._cw_first:
            msg, self._cw_first = c.hear(*self._cw_first, now), None
        for o in overs:
            if self._cw_mine(c, o["tone"]):
                if not c.cq:
                    self.cw["tone"] = T = round(o["tone"])        # stay exactly on them
                self.cw["wpm"] = round(o["wpm"])
                msg = c.hear(o["text"], o["snr"], now) or msg
        wide = 300 if c.cq and c.state in ("cq", "sent") else HALF * 2
        if r.busy(T - wide, T + wide, 1.2) and not msg:
            c.at = now if c.state != "wait" else c.at              # someone is still sending: let them finish
        elif not msg and not c.over:
            msg = c.tick(now)
        self.cw.update(note=c.note, call=c.dx)
        sent = False
        if msg:
            sent = self._cw_transmit(msg, r)
            c.at = time.time()
            if not sent:
                return False
        if c.over:
            self.tx_on = False
            if c.log_it:
                self._cw_log_contact(c)
            else:
                self.log("Morse: " + c.note, "warn")
        return sent

    def _cw_transmit(self, text, r):
        T, wpm = self.cw["tone"], self._cw_speed()
        self.ready_to_send(T - HALF, T + HALF, "cw")
        if self.cfg["mycall"] not in text and time.time() - self.last_id > ID_EVERY:      # short replies leave it out; the ten-minute rule doesn't
            text += f" DE {self.cfg['mycall']}"
        y = cw.transmit(text, T, wpm, self.cfg["audio_db"], cw.Fist(self.cfg["mycall"]) if self.cfg["cw_human"] else None)
        self._cw_note("tx", text, wpm=wpm)
        if self.cfg["mycall"] in text:
            self.last_id = time.time()
        self.cw["live"] = ""
        self.on_air(y, "Morse", f"Sending at {wpm} words a minute: {text}", quiet_ok=14)
        r.forget()
        return not self.abort.is_set()

    def _cw_log_contact(self, c):
        hz = self.st["freq"] + self.cw["tone"]
        band = guard.band_of(hz)
        con = {}
        if c.kind == "contest":
            k = self.cfg["contest"]
            con = {"contest": k["name"], "exch_sent": c.exch, "exch_rcvd": c.got.get("exch", "")}
        self.log_contact(call=c.dx, freq=hz / 1e6, band=band, mode="CW", rst_sent=c.rst, rst_rcvd=c.got.get("rcvd", ""), name=c.got.get("name", ""),
                         state=c.got.get("state", ""), park=c.park, power=self.cfg["power_digital"],
                         comment=f"QTH {c.got['qth']}" if c.got.get("qth") else c.got.get("exch", "") if c.kind == "name" else "", **con)
        if con and k["serial"]:                                       # the next station gets the next number
            config.update(self.cfg, {"contest": {**k, "next": k["next"] + 1}})
        self.log(f"Logged {c.dx} on {band} in Morse, sent {c.rst or c.exch}, received {c.got.get('rcvd') or c.got.get('exch') or 'no report'}.", "good")

    def _cw_over(self, o):
        hz = self.st["freq"] + o["tone"]
        if self._cw_mine(self.cw_contact, o["tone"]):
            self._cw_note("rx", o["text"], wpm=round(o["wpm"]))
        self._cw_row(hz, o["text"], o, time.time())

    def _cw_live(self, r):
        live, now = r.live(), time.time()
        self.cw["live"] = ""
        for s in live:
            if self._cw_mine(self.cw_contact, s["tone"]) and not self.cw["live"]:
                self.cw["live"] = s["text"]
                self.cw["wpm"] = round(s["wpm"])
            self._cw_row(self.st["freq"] + s["tone"], s["text"], s, now - s["idle"], live=True)
        for k in [k for k, v in list(self.cw_heard.items()) if now - v["t"] > 600]:
            del self.cw_heard[k]

    def _cw_row(self, hz, text, s, t, live=False):
        """One line per station heard. While they're still sending, the last word may be half a callsign, so it doesn't count."""
        k = next((k for k in self.cw_heard if abs(k - hz) < 45), round(hz))
        old = self.cw_heard.get(k, {})
        who = sender(" ".join(text.split()[:-1]) if live else text, self.cfg["mycall"])
        call = who or (old.get("call", "") if t - old.get("t", 0) < 120 else "")
        cq = "CQ" in text.split()
        row = {"hz": round(hz), "text": text, "wpm": round(s["wpm"]), "snr": round(s["snr"]), "t": t, "call": call,
               "cq": cq or (old.get("cq", False) and not text.strip().startswith(call or "-") and t - old.get("t", 0) < 30)}
        if call and call != old.get("call"):
            at = self.locate(call)
            row.update({x: at.get(x) for x in ("country", "km", "deg", "ll", "exact", "at", "at_from")})
            row["new"] = self.whats_new({**row, "grid": row.get("at") or ""})
            row["before"] = call in self.needs()["call"]
        else:
            row.update({x: old.get(x) for x in ("country", "km", "deg", "ll", "exact", "at", "at_from", "new", "before") if x in old})
        self.cw_heard[k] = row

    def _cw_search_step(self, r):
        """Step through the CW part of the band, staying a little longer where someone is calling."""
        gone = time.time() - self._cw_moved
        promising = any("CQ" in s["text"].split() and s["idle"] < 2 for s in r.live())
        steps = SEARCH[guard.band_of(self.st["freq"])]
        i = min(range(len(steps)), key=lambda i: abs(steps[i] - self.st["freq"]))
        self.tasks.set("text", "Searching for Morse", f"Listening at {self.st['freq'] / 1e6:.4f} MHz, step {i + 1} of {len(steps)}", min(1, gone / DWELL), max(0, DWELL - gone))
        if gone < DWELL or (promising and gone < 2 * DWELL):
            return r
        hz = steps[(i + 1) % len(steps)]
        self.radio.set_freq(hz)
        self.st["freq"], self._cw_moved = hz, time.time()
        self.cw_reader = cw.Reader()
        return self.cw_reader

    def cw_snapshot(self):
        c = self.cw_contact
        return {**self.cw, "means": explain(self.cw["live"]) if self.cw["live"] else "", "n": self.cw_n, "state": c.state if c else "", "cq": bool(c and c.cq),
                "sent": c.rst if c and c.state in ("sent", "done") else "", "got": c.got if c else {}, "speed": self._cw_speed()}

    def cw_rows(self):
        rows = sorted(list(self.cw_heard.values()), key=lambda r: (-bool(r["cq"] and r["call"]), -bool(r["call"]), -r["t"]))
        return {"heard": [{**r, "means": explain(r["text"])} for r in rows[:60]], "log": list(self.cw_log)}
