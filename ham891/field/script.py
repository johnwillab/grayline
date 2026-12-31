"""Net scripts: made for the kind of net, or pasted in. Blanks like {ncs} are filled as the net runs."""
import re

BLANKS = {"ncs": "your callsign", "net": "the net's name", "freq": "frequency", "backup": "backup net control", "last": "who just checked in", "missing": "regulars not heard yet", "count": "stations so far", "traffic": "who goes next with traffic", "time": "the time", "date": "the date"}
KINDS = ["Weekly", "Emergency", "Event", "SKYWARN", "Training", "Resource", "Open"]
# do: what the app puts next to the step
PRE = {"head": "Listen first", "text": "Is the frequency in use? This is {ncs}.", "do": ""}
BACK = {"head": "Backup", "text": "Is there a station to serve as backup net control?", "do": "backup"}
IN = {"head": "Check-ins", "text": "Stations wishing to check in, call now with your callsign, name, location, and whether you have traffic.", "do": "checkins"}
READ = {"head": "Read back", "text": "I have {last}. Any further check-ins?", "do": "checkins"}
ROLL = {"head": "Regulars", "text": "I haven't heard {missing}. Are you there?", "do": "checkins"}
TRAFFIC = {"head": "Traffic", "text": "{traffic}", "do": "traffic"}
LATE = {"head": "Late check-ins", "text": "This is {ncs}, net control for the {net}. Any late or missed check-ins, call now.", "do": "checkins"}
CLOSE = {"head": "Close", "text": "Any further traffic or comments? Hearing none, this net is closed at {time}. Thank you to all {count} stations. {ncs} clear.", "do": "close"}


def opening(t):
    return {"head": "Open", "text": t, "do": "open"}


def step(head, text, do=""):
    return {"head": head, "text": text, "do": do}


GENERIC = [opening("This is {ncs}, net control for the {net}. This is a directed net. All traffic goes through net control. Is there any emergency or priority traffic?"), BACK, IN, READ, TRAFFIC, LATE, CLOSE]


def build(kind, activity="", topic="", bulletins=""):
    a = activity.strip()
    say = [step("Announcements", bulletins.strip())] if bulletins.strip() else []
    ask = [step("Topic", topic.strip() + " I'll call each station for a turn.", "traffic")] if topic.strip() else []
    if kind == "Emergency":
        return [opening(f"This is {{ncs}}, net control for the {{net}}. This is an emergency net{' for ' + a if a else ''}. It is a directed net. Keep this frequency clear for emergency traffic. Is there any emergency traffic now?"), BACK,
                step("Situation", (f"Here is the situation. {a}. " if a else "") + "Do not go to the scene without an assignment."), step("Who is available", "Stations available to deploy, call with your callsign, location, and how long you can serve.", "checkins"), READ, *say, TRAFFIC,
                step("Status check", "This is {ncs}. Every post, stand by for a status check. Answer when I call you.", "traffic"), LATE, step("Before closing", "All posts, confirm you are released and traveling home safely."), CLOSE]
    if kind == "Event":
        return [opening(f"This is {{ncs}}, net control for {a or 'the {net}'}. This is a directed net. Use your tactical call, and give your FCC callsign when you finish. Medical traffic goes first: say break, break."), BACK,
                step("Posts check in", "I'll call each post. Answer with your tactical call, your callsign, and whether you're ready.", "checkins"), READ, step("Safety", "Call net control first for any injury. Give the exact place and never a name."), *say, TRAFFIC,
                step("Course status", "All posts, stand by for a status check. Tell me your first and last participant.", "traffic"), LATE, step("Release", "I'll release posts one at a time. Stay on the air until I call you."), CLOSE]
    if kind == "SKYWARN":
        return [opening(f"This is {{ncs}}, net control for the {{net}}. This SKYWARN net is active{' for ' + a if a else ''}. It is a directed net. Is there any tornado, funnel or injury to report?"), BACK, step("What to report", "Report only what you see or measure: hail size, wind over 58 miles an hour, damage, flooding, funnels or tornadoes. Give the place and time."),
                step("Spotters check in", "Spotters, call with your callsign and location.", "checkins"), READ, *say, step("Reports", "Any station with severe weather to report, call now.", "traffic"), LATE, step("Safety", "Stay clear of water, trees and power lines. Always keep a way out."), CLOSE]
    if kind == "Training":
        return [PRE, opening(f"This is {{ncs}}, net control for the {{net}}. This is a training net{' on ' + a if a else ''}. This is a drill. Is there any emergency traffic before we begin?"), BACK, IN, READ, *say, step("The exercise", (a or "Here is tonight's exercise") + ". Start your message with the words: this is a drill.", "traffic"), *ask, step("What we learned", "I'll call each station for one thing that went well and one to improve.", "traffic"), LATE, CLOSE]
    if kind == "Resource":
        return [opening(f"This is {{ncs}}, resource net control{' for ' + a if a else ''}. This net signs up volunteers and gives out assignments. Is there any emergency traffic?"), step("Volunteers", "Available stations, call with your callsign, location, equipment and hours you can serve.", "checkins"), READ, *say, step("Assignments", "Stand by for assignments. I'll give you a tactical call, a place, a contact and a frequency.", "traffic"), LATE, CLOSE]
    if kind == "Open":
        return [PRE, opening("This is {ncs} opening the {net}. This is an open net, so join in any time. Is there any emergency traffic?"), IN, READ, *say, *ask, step("Round table", "I'll go around the list. Say pass if you have nothing.", "traffic"), LATE, CLOSE]
    return [PRE, opening(f"Good evening. This is {{ncs}}, net control for the {{net}}{', ' + a if a else ''}, on {{freq}}. This is a directed net. All licensed amateurs are welcome. Is there any emergency or priority traffic?"), BACK, IN, READ, ROLL, *say, TRAFFIC, *ask, LATE, CLOSE]


def parse(text):
    """A pasted script. A blank line starts a new step; a short first line ending in a colon is its heading."""
    out = []
    for block in re.split(r"\n\s*\n", str(text).replace("\r", "").strip())[:80]:
        L = [x.strip() for x in block.strip().split("\n") if x.strip()]
        if not L:
            continue
        head = L.pop(0).rstrip(":") if len(L) > 1 and len(L[0]) < 50 and (L[0].endswith(":") or L[0].isupper()) else ""
        body = " ".join(L)
        low = (head + " " + body).lower()
        do = "close" if re.search(r"net (is|will be) (now )?closed|closing|secure the net|\bclose\b", low) else "backup" if "backup" in low or "alternate net control" in low else \
            "checkins" if re.search(r"check.?in|call now", low) else "traffic" if "traffic" in low and out else "open" if not out else ""
        out.append(step(head or body[:32].rsplit(" ", 1)[0], body[:3000], do))
    if not out:
        raise ValueError("Paste your script first, with a blank line between parts.")
    return out


def as_text(steps):
    return "\n\n".join(f"{s['head']}:\n{s['text']}" for s in steps)


def fill(text, v):
    text = re.sub(r"\[(your )?call( ?sign)?\]", "{ncs}", text, flags=re.I)
    return re.sub(r"\{(\w+)\}", lambda m: str(v.get(m[1], m[0])), text)
