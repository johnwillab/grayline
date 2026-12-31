"""What each job in a deployment needs: where the app opens, what to do first, ready-made reports, binder pages and forms."""
import re

START = ["Know your tactical call, your supervisor's name and the net frequency", "Radio check with net control", "Spare battery with you", "Sign the check-in list (ICS 211)"]
SIT = ("Situation report", ["Situation", "People here", "Needs", "Next report at"], "{me} with a situation report. {Situation}. {People here} people here. We need {Needs}. Next report at {Next report at}. Over.")
NEED = ("Ask for supplies", ["How many", "What", "Deliver to", "Needed by"], "{me} with a resource request. {How many} {What}. Deliver to {Deliver to}, needed by {Needed by}. Over.")
MOVE = ("Moving or arrived", ["Where", "Status"], "{me} is {Status} {Where}. Over.")
# words: how a tactical call like "Med 1" is recognized
JOBS = {
    "net": {"name": "Net control", "words": r"net ?control|\bncs\b|backup", "page": "Net control", "about": "You run the net. The net page opens for you.",
            "steps": ["Get the roster and the radio plan from the lead", "Name a backup net control", "Open the net on time", "Call for a check from every post on schedule", "Log every message"],
            "reports": [], "binder": ["A14", "B5", "B18", "A7"], "forms": ["net", "309", "213"]},
    "aprs": {"name": "APRS tracking", "words": r"aprs|track", "page": "APRS", "about": "You watch the map and tell net control where people are.",
             "steps": ["Put the radio on the APRS frequency", "Check that every tracker shows on the map", "Tell net control when a tracker stops moving or disappears"],
             "reports": [("Where someone is", ["Who", "Where", "Heading"], "{me}. {Who} is at {Where}, heading {Heading}. Over."), ("Lost tracker", ["Who", "Last place", "Last time"], "{me}. No position from {Who} since {Last time}. Last seen at {Last place}. Over.")],
             "binder": ["W7", "A17", "R1"], "forms": ["214", "309"]},
    "med": {"name": "Medical or first aid", "words": r"\bmed|first ?aid|aid ?station|ambul|hospital", "page": "", "about": "You are the radio for a medical post. Never say a patient's name on the air.",
            "steps": ["Meet the medical lead and learn who decides on 911", "Know the exact address or mile marker for an ambulance", "Agree on how patients are numbered", "Know where the AED and the nearest hospital are"],
            "reports": [("Call for an ambulance", ["Exact location", "Problem", "Age and sex", "Awake", "Breathing", "Care being given"], "Break, break. {me} with emergency traffic. Ambulance needed at {Exact location}. {Problem}. {Age and sex}. Awake: {Awake}. Breathing: {Breathing}. Care given: {Care being given}. Over."),
                        ("Patient update", ["Patient number", "Condition", "Time"], "{me} with priority traffic. Patient {Patient number}: {Condition} at {Time}. Over."), ("Patient moved", ["Patient number", "Taken to", "How", "Time"], "{me}. Patient {Patient number} left for {Taken to} by {How} at {Time}. Over."), NEED],
            "binder": ["M1", "M2", "M3", "M5", "M6", "M7", "M8", "M10", "M11", "A12"], "forms": ["213", "213RR", "214"], "patients": True},
    "shelter": {"name": "Shelter", "words": r"shelter|red ?cross|evac", "page": "", "about": "You are the shelter's link to the EOC.",
                "steps": ["Meet the shelter manager and agree who signs messages", "Find an outside antenna spot and power", "Set the times for headcount reports"],
                "reports": [("Headcount", ["People", "Room for", "Medical needs", "Supplies low"], "{me} headcount. {People} people here, room for {Room for}. Medical needs: {Medical needs}. Low on {Supplies low}. Over."), SIT, NEED],
                "binder": ["E6", "A5", "A17", "A12"], "forms": ["213", "213RR", "309", "214"]},
    "eoc": {"name": "EOC or agency", "words": r"\beoc|liaison|\bdes\b|agency|hospital", "page": "", "about": "You pass messages between an agency and the net.",
            "steps": ["Report to the communications unit leader", "Get the agency's list of who may send messages", "Write every message on an ICS 213 and read it back"],
            "reports": [SIT, NEED], "binder": ["L6", "A7", "A5", "A11"], "forms": ["213", "309", "213RR", "214"]},
    "rover": {"name": "SAG, sweep or rover", "words": r"\bsag\b|sweep|rover|mobile|shadow|lead (car|rider)|vehicle", "page": "", "about": "You move with the event and report where you are.", "aprs": True,
              "steps": ["Fuel, water and a charged radio", "Turn on your APRS beacon if the lead wants it", "Stop before you use the radio if you're driving alone"],
              "reports": [MOVE, ("Pickup", ["Bib number", "Where", "Why", "Taking them to"], "{me}. Picked up number {Bib number} at {Where}, {Why}. Taking them to {Taking them to}. Over."), ("Last rider", ["Bib number", "Where", "Time"], "{me}. Last participant is number {Bib number} at {Where}, {Time}. Over."), NEED],
              "binder": ["A17", "V1", "V2", "M1"], "forms": ["214"]},
    "post": {"name": "Checkpoint or rest stop", "words": r"check ?point|rest|course|corner|start|finish|water|mile|gate|parking", "page": "", "about": "You report from one spot.",
             "steps": ["Find the stop's captain", "Pick a spot where net control hears you", "Know how to call for medical help"],
             "reports": [("First and last through", ["First at", "Last at", "How many"], "{me}. First through at {First at}, last at {Last at}, {How many} so far. Over."), NEED, ("Hazard", ["What", "Where"], "{me} with priority traffic. {What} at {Where}. Over.")],
             "binder": ["A4", "A12", "M1", "D6"], "forms": ["214", "213"]},
    "weather": {"name": "SKYWARN spotter", "words": r"skywarn|spotter|weather|storm", "page": "", "about": "You report what you see, not what you guess.",
                "steps": ["Know two ways out", "Park clear of trees and power lines", "Report only what you see or measure"],
                "reports": [("Hail", ["Size", "Where", "Time"], "{me} with a weather report. Hail, {Size}, at {Where}, {Time}. Over."), ("Wind", ["Speed", "Measured or estimated", "Damage", "Where", "Time"], "{me} with a weather report. Wind {Speed} miles an hour, {Measured or estimated}, at {Where}, {Time}. Damage: {Damage}. Over."),
                            ("Tornado or funnel", ["What", "Direction from you", "Moving", "Where", "Time"], "Break, break. {me} with emergency weather traffic. {What}, to my {Direction from you}, moving {Moving}. I am at {Where}, {Time}. Over."), ("Flooding", ["What", "Where", "Time"], "{me} with a weather report. Flooding: {What} at {Where}, {Time}. Over.")],
                "binder": ["A13", "S1", "B12", "B15"], "forms": ["213", "214"]},
    "supply": {"name": "Logistics or staging", "words": r"logist|supply|staging|resource", "page": "", "about": "You track people and equipment.",
               "steps": ["Start a check-in list (ICS 211)", "Write down who took which equipment"], "reports": [NEED, SIT], "binder": ["A2", "B8", "B19"], "forms": ["211", "213RR", "221", "214"]},
    "damage": {"name": "Damage survey", "words": r"damage|survey|assess", "page": "", "about": "You report what is damaged and where.",
               "steps": ["Go in pairs", "Stay clear of wires and water", "Report streets and numbers"],
               "reports": [("Damage", ["Address", "What", "People hurt", "Road open"], "{me}. Damage at {Address}: {What}. Injuries: {People hurt}. Road open: {Road open}. Over."), MOVE], "binder": ["A17", "A12", "H1", "M1"], "forms": ["213", "214"]},
    "hazmat": {"name": "Hazmat support", "words": r"hazmat|chemical", "page": "", "about": "You stay uphill, upwind and far away.",
               "steps": ["Stay uphill and upwind", "Take your place from the incident commander", "Leave when told, without waiting"], "reports": [SIT, ("Placard seen", ["Number", "Where", "Leak or smoke"], "{me} with priority traffic. Placard {Number} at {Where}. {Leak or smoke}. Over.")], "binder": ["H1", "H2", "H3", "H4", "H5"], "forms": ["213", "214"]},
    "any": {"name": "General operator", "words": r"$^", "page": "", "about": "You listen, answer and write things down.",
            "steps": ["Tell net control before you leave the frequency"], "reports": [SIT, NEED, MOVE], "binder": ["A4", "A3", "A2", "A12"], "forms": ["213", "214", "309"]},
}


def guess(text):
    t = (text or "").lower()
    return next((k for k, j in JOBS.items() if re.search(j["words"], t)), "any")


def describe():
    return {k: {**{x: v for x, v in j.items() if x != "words"}, "start": START, "reports": [{"name": a, "ask": b, "say": c} for a, b, c in j["reports"]]} for k, j in JOBS.items()}
