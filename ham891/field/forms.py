"""The forms used most in the field: what's on them, what the app can fill in, and printing them to PDF or text."""
import re
import time

T = lambda x, f="%H%M": time.strftime(f, time.localtime(x)) if x else ""
# name: (title, [(key, label, width in sixths, lines)], (table key, [(key, label, share)]), closing fields)
FORMS = {
    "213": ("ICS 213 General Message", [("incident", "1. Incident name", 6, 1), ("to", "2. To (name and position)", 6, 1), ("from", "3. From (name and position)", 6, 1), ("subject", "4. Subject", 3, 1), ("date", "5. Date", 2, 1), ("time", "6. Time", 1, 1),
                                        ("message", "7. Message", 6, 12), ("approved", "8. Approved by", 3, 1), ("position", "Position or title", 3, 1), ("reply", "9. Reply", 6, 7), ("replied", "10. Replied by", 3, 1), ("reply_time", "Date and time", 3, 1)], None, []),
    "214": ("ICS 214 Activity Log", [("incident", "1. Incident name", 3, 1), ("period", "2. Operational period", 3, 1), ("name", "3. Name", 2, 1), ("position", "4. ICS position", 2, 1), ("agency", "5. Home agency", 2, 1)],
            ("log", [("time", "Date and time", 2), ("text", "7. Notable activities", 8)]), [("prepared", "8. Prepared by", 4, 1), ("when", "Date and time", 2, 1)]),
    "309": ("ICS 309 Communications Log", [("incident", "1. Incident name", 3, 1), ("period", "2. Operational period", 3, 1), ("net", "3. Radio net name", 3, 1), ("operator", "4. Radio operator", 3, 1)],
            ("log", [("time", "Time", 1.2), ("from", "From", 2), ("to", "To", 2), ("text", "Message", 6)]), [("prepared", "6. Prepared by", 4, 1), ("when", "Date and time", 2, 1)]),
    "205": ("ICS 205 Radio Communications Plan", [("incident", "1. Incident name", 2, 1), ("when", "2. Date and time prepared", 2, 1), ("period", "3. Operational period", 2, 1)],
            ("log", [("ch", "Ch", .7), ("function", "Function", 1.5), ("name", "Channel name", 2.1), ("rx", "RX freq", 1.2), ("rxt", "RX tone", 1), ("tx", "TX freq", 1.2), ("txt", "TX tone", 1), ("mode", "Mode", .8), ("remarks", "Remarks", 2)]),
            [("special", "5. Special instructions", 6, 3), ("prepared", "6. Prepared by (COML)", 6, 1)]),
    "211": ("ICS 211 Check-In List (adapted)", [("incident", "1. Incident name", 3, 1), ("place", "2. Check-in location", 2, 1), ("date", "3. Date", 1, 1)],
            ("log", [("call", "Call", 1.3), ("name", "Name", 2), ("tactical", "Assignment", 2), ("place", "Location", 2), ("in", "In", .8), ("out", "Out", .8)]), [("prepared", "Prepared by", 6, 1)]),
    "net": ("Net Check-In Log", [("net", "Net name", 2, 1), ("date", "Date", 1, 1), ("freq", "Frequency and tone", 2, 1), ("ncs", "NCS / backup", 1, 1)],
            ("log", [("n", "#", .5), ("call", "Call", 1.3), ("name", "Name", 2), ("place", "Location / tactical", 2.4), ("traffic", "Traffic", 1.6), ("in", "In", .7), ("out", "Out", .7)]), []),
    "201": ("ICS 201 Incident Briefing", [("incident", "1. Incident name", 3, 1), ("number", "2. Incident number", 1, 1), ("start", "3. Date and time started", 2, 1), ("situation", "5. Situation summary and health and safety briefing", 6, 7), ("objectives", "7. Current and planned objectives", 6, 5), ("org", "9. Current organization", 6, 5), ("map", "4. Map or sketch (describe, or attach)", 6, 3)],
            ("log", [("time", "Time", 1), ("text", "8. Current and planned actions", 8)]), [("prepared", "6. Prepared by", 4, 1), ("when", "Date and time", 2, 1)]),
    "202": ("ICS 202 Incident Objectives", [("incident", "1. Incident name", 3, 1), ("period", "2. Operational period", 3, 1), ("objectives", "3. Objectives", 6, 9), ("emphasis", "4. Command emphasis", 6, 4), ("aware", "General situational awareness", 6, 4), ("safety", "5. Site safety plan required? Where is it?", 6, 1), ("attached", "6. Attached forms", 6, 1), ("prepared", "7. Prepared by", 4, 1), ("when", "Date and time", 2, 1), ("approved", "8. Approved by incident commander", 6, 1)], None, []),
    "203": ("ICS 203 Organization Assignment List", [("incident", "1. Incident name", 3, 1), ("period", "2. Operational period", 3, 1)], ("log", [("section", "Section", 2), ("position", "Position", 3), ("name", "Name", 4)]), [("prepared", "8. Prepared by", 4, 1), ("when", "Date and time", 2, 1)]),
    "204": ("ICS 204 Assignment List", [("incident", "1. Incident name", 2, 1), ("period", "2. Operational period", 2, 1), ("group", "3. Branch, division or group", 2, 1), ("staff", "4. Operations personnel", 6, 3)],
            ("log", [("call", "5. Call or team", 1.6), ("leader", "Leader", 2), ("tactical", "Tactical call", 1.8), ("contact", "Contact", 2), ("place", "Reporting location and notes", 3)]), [("work", "6. Work assignments", 6, 5), ("special", "7. Special instructions", 6, 4), ("comms", "8. Communications", 6, 3), ("prepared", "9. Prepared by", 4, 1), ("when", "Date and time", 2, 1)]),
    "205A": ("ICS 205A Communications List", [("incident", "1. Incident name", 3, 1), ("period", "2. Operational period", 3, 1)], ("log", [("position", "3. Assigned position", 2.5), ("name", "Name", 2.5), ("contact", "Ways to contact them", 4)]), [("prepared", "4. Prepared by", 4, 1), ("when", "Date and time", 2, 1)]),
    "206": ("ICS 206 Medical Plan", [("incident", "1. Incident name", 3, 1), ("period", "2. Operational period", 3, 1), ("aid", "3. Medical aid stations: name, location, contact, paramedics on site", 6, 5), ("ambulance", "4. Ambulance services: location, contact, ALS or BLS", 6, 4), ("hospital", "5. Hospitals: address, phone, travel time, trauma level, helipad", 6, 5), ("procedure", "6. Special medical emergency procedures", 6, 6), ("prepared", "7. Prepared by", 3, 1), ("approved", "8. Approved by safety officer", 3, 1)], None, []),
    "208": ("ICS 208 Safety Message and Plan", [("incident", "1. Incident name", 3, 1), ("period", "2. Operational period", 3, 1), ("message", "3. Safety message", 6, 16), ("safety", "4. Site safety plan required? Where is it?", 6, 1), ("prepared", "5. Prepared by", 4, 1), ("when", "Date and time", 2, 1)], None, []),
    "213RR": ("ICS 213RR Resource Request", [("incident", "1. Incident name", 3, 1), ("when", "2. Date and time", 2, 1), ("number", "3. Request number", 1, 1)], ("log", [("qty", "4. Qty", .8), ("kind", "Kind", 1.4), ("type", "Type", 1.2), ("text", "Description", 4), ("arrive", "Needed by", 1.4), ("cost", "Cost", .9)]),
              [("place", "5. Deliver or report to", 6, 1), ("sources", "6. Substitutes and suggested sources", 6, 2), ("prepared", "7. Requested by", 3, 1), ("priority", "8. Urgent, routine or low", 2, 1), ("approved", "9. Section chief", 1, 1), ("notes", "10 to 15. Logistics: order number, supplier, notes, approval", 6, 4), ("finance", "16 and 17. Finance: reply and signature", 6, 2)]),
    "221": ("ICS 221 Demobilization Check-Out (adapted)", [("incident", "1. Incident name", 3, 1), ("number", "2. Incident number", 1, 1), ("release", "3. Planned release", 2, 1), ("who", "4. Person or resource released", 6, 2)], ("log", [("unit", "6. Unit", 4), ("remarks", "Remarks", 3), ("signed", "Signed", 2)]),
            [("remarks", "7. Remarks", 6, 3), ("travel", "8. Travel: destination, arrival time, method, who was told", 6, 2), ("next", "9. Reassignment", 6, 1), ("prepared", "10. Prepared by", 4, 1), ("when", "Date and time", 2, 1)]),
    "aar": ("After-Action Report", [("incident", "Event or incident", 4, 1), ("date", "Dates", 2, 1), ("agency", "Served agency", 3, 1), ("lead", "ARES lead", 3, 1), ("people", "Participants, hours, stations", 6, 2), ("objectives", "Objectives", 6, 3),
                                    ("happened", "What happened", 6, 10), ("well", "Went well", 6, 4), ("improve", "Needs improvement", 6, 4), ("cause", "Root cause", 6, 3), ("actions", "Action items: what, who, by when", 6, 5)], None, []),
}


def describe():
    return {k: {"title": t, "fields": f + end, "table": tab, "top": len(f)} for k, (t, f, tab, end) in FORMS.items()}


def prefill(kind, cfg, dep=None, net=None, channels=()):
    """What the app already knows. Anything typed by hand is kept by the caller."""
    now, d, n = time.time(), dep or {}, net or {}
    who = " ".join(x for x in (cfg.get("name"), cfg.get("mycall")) if x)
    start, end = d.get("opened") or n.get("opened"), d.get("closed") or n.get("closed")
    period = f"{T(start, '%Y-%m-%d %H%M')} to {T(end, '%Y-%m-%d %H%M') if end else ''}".strip() if start else ""
    v = {"incident": d.get("name", ""), "period": period, "date": T(now, "%Y-%m-%d"), "time": T(now), "when": T(now, "%Y-%m-%d %H%M"), "prepared": who, "agency": d.get("agency", "")}
    msgs = d.get("messages") or n.get("messages") or []
    if kind == "213": v.update({"from": who})
    if kind == "214": v.update(name=who, position=d.get("tactical", ""), agency=cfg.get("group", ""), log=[{"time": T(a["t"], "%m-%d %H%M"), "text": a["text"]} for a in d.get("log", [])])
    if kind == "309": v.update(net=n.get("name", ""), operator=who, log=[{"time": T(m["t"]), "from": m["frm"], "to": m["too"], "text": f"[{m['prec']}] {m['text']}"} for m in msgs])
    if kind == "211": v.update(place=d.get("place", ""), log=[{"call": p["call"], "name": p["name"], "tactical": p["tactical"], "place": p["place"], "in": T(p["t_in"]), "out": T(p["t_out"])} for p in d.get("posts", [])])
    if kind == "net": v.update(net=n.get("name", ""), date=T(n.get("opened"), "%Y-%m-%d"), freq=n.get("freq", ""), ncs=" / ".join(x for x in (n.get("ncs"), n.get("backup")) if x),
                               log=[{"n": i, "call": c["call"], "name": c["name"], "place": " / ".join(x for x in (c["place"], c["tactical"]) if x), "traffic": {"E": "Emergency", "P": "Priority", "W": "Welfare", "R": "Routine"}.get(c["traffic"], ""), "in": T(c["t_in"]), "out": T(c["t_out"])} for i, c in enumerate(n.get("stations", []), 1)])
    if kind == "205":
        tone = lambda x: f"{x:.1f}" if x else "N/A"
        v["log"] = [{"ch": str(c["n"]), "function": "", "name": c["name"], "rx": f"{c['rx'] / 1e6:.3f}", "rxt": tone(c.get("rtone")), "tx": "N/A" if c.get("rxonly") else f"{c['tx'] / 1e6:.3f}", "txt": tone(c.get("tone")), "mode": "A", "remarks": "Receive only" if c.get("rxonly") else ""} for c in channels]
    P = [p for p in d.get("posts", [])]
    if kind == "201": v.update(start=period.split(" to")[0], org="\n".join(f"{p['tactical'] or p['call']}: {p['call']} {p['name']}" for p in P), log=[{"time": T(a["t"]), "text": a["text"]} for a in d.get("log", [])])
    if kind == "203": v["log"] = [{"section": a, "position": b, "name": who if b == "Communications unit (COML)" and d.get("role") != "member" else ""} for a, b in (("Command", "Incident commander"), ("Command", "Safety officer"), ("Command", "Public information officer"), ("Command", "Liaison officer"), ("Planning", "Chief"), ("Operations", "Chief"), ("Logistics", "Chief"), ("Logistics", "Communications unit (COML)"), ("Logistics", "Medical unit"), ("Finance", "Chief"))]
    if kind == "204": v.update(group="Communications", staff=f"Communications lead: {who}", comms=f"{n.get('name', '')} {n.get('freq', '')}".strip(), log=[{"call": p["call"], "leader": p["name"] or p["call"], "tactical": p["tactical"], "contact": n.get("freq", ""), "place": " / ".join(x for x in (p["place"], p["boss"] and "report to " + p["boss"], f"check in every {p['every']} min") if x)} for p in P])
    if kind == "205A": v["log"] = [{"position": "Communications lead", "name": who, "contact": f"{n.get('freq', '')} {cfg.get('mycall', '')}".strip()}] + [{"position": p["tactical"], "name": f"{p['name']} {p['call']}".strip(), "contact": f"{n.get('freq', '')} {p['call']}".strip()} for p in P]
    if kind == "221": v.update(who=who, log=[{"unit": x} for x in ("Supply", "Communications (radios, logs)", "Facilities", "Time unit (hours)", "Documentation (214s, 309s)", "Demobilization leader")])
    if kind == "aar":
        P = d.get("posts", [])
        hours = sum(((p["t_out"] or now) - p["t_in"]) / 3600 for p in P)
        v.update(date=period, lead="", people=f"{len({p['call'] for p in P})} operators, {hours:.1f} operator hours" if P else "", happened="\n".join(f"{T(a['t'], '%m-%d %H%M')} {a['text']}" for a in d.get("log", [])))
    return v


def text(kind, v):
    """Plain text, for Winlink or reading aloud."""
    title, f, tab, end = FORMS[kind]
    L = [title.upper(), ""]
    one = lambda k, label, w, n: L.append(f"{label}:" + ("\n" if n > 1 else " ") + str(v.get(k, "")))
    for x in f: one(*x)
    if tab:
        L += ["", " | ".join(c[1] for c in tab[1])] + [" | ".join(str(r.get(c[0], "")) for c in tab[1]) for r in v.get(tab[0], [])] + [""]
    for x in end: one(*x)
    return "\n".join(L).rstrip() + "\n"


def pdf(kind, v):
    """Letter size, black on white, table headings on every page."""
    import io

    import cairo
    title, f, tab, end = FORMS[kind]
    W, H, M = (792, 612, 34) if kind == "205" else (612, 792, 40)
    out = io.BytesIO()
    s = cairo.PDFSurface(out, W, H)
    c, page, y = cairo.Context(s), 1, M

    def lay(t, size, w, bold=False):
        """Wrapped lines, ready to draw, and their height."""
        c.select_font_face("sans-serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        c.set_font_size(size * 1.12)
        wide, L = lambda x: c.text_extents(x).x_advance, []
        for para in re.sub(r"[\x00-\x08\x0b-\x1f]", " ", str(t)).split("\n"):
            cur = ""
            for word in para.split(" "):
                if wide(cur + word) <= w:
                    cur += word + " "
                    continue
                if cur: L.append(cur)
                while wide(word) > w and len(word) > 1:      # one very long word
                    n = next(i for i in range(len(word), 0, -1) if i == 1 or wide(word[:i]) <= w)
                    L.append(word[:n]); word = word[n:]
                cur = word + " "
            L.append(cur)
        return (L, size, bold), len(L) * size * 1.38

    def put(p, x, yy):
        L, size, bold = p
        c.select_font_face("sans-serif", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
        c.set_font_size(size * 1.12)
        for i, t in enumerate(L):
            c.move_to(x, yy + size * (1.12 + 1.38 * i)); c.show_text(t)

    def foot():
        p, _ = lay(f"{title}   Page {page}", 7, W - 2 * M); put(p, M, H - 26)

    def fresh():
        nonlocal page, y
        foot(); s.show_page(); page += 1; y = M

    def fields(L):
        nonlocal y
        i = 0
        while i < len(L):
            row, w = [], 0
            while i < len(L) and w + L[i][2] <= 6:
                row.append(L[i]); w += L[i][2]; i += 1
            made = [(k, *lay(lab, 6.5, W), *lay(v.get(k, ""), 9.5, (W - 2 * M) * ww / 6 - 10), ww, n) for k, lab, ww, n in row]
            hh = max(max(13 * n, vh) + lh + 7 for _, _, lh, _, vh, _, n in made)
            if len(row) == 1 and hh > H - 2 * M - 20:           # a long entry carries on over pages
                k, lab, ww, n = row[0]
                lines = str(v.get(k, "")).split("\n")
                put(lay(lab, 6.5, W)[0], M + 4, y + 2); y += 12
                for ln in lines:
                    p, ph = lay(ln, 9.5, W - 2 * M - 10)
                    if y + ph > H - M - 20: fresh()
                    put(p, M + 5, y); y += ph
                y += 6
                continue
            if y + hh > H - M - 12: fresh()
            x = M
            for k, lp, lh, vp, vh, ww, n in made:
                cw = (W - 2 * M) * ww / 6
                c.rectangle(x, y, cw, hh); c.set_line_width(.7); c.stroke()
                put(lp, x + 4, y + 2); put(vp, x + 5, y + lh + 3); x += cw
            y += hh

    p, ph = lay(title, 15, W - 2 * M, True); put(p, M, y); y += ph + 7
    fields(f)
    if tab:
        cols, tot = tab[1], sum(x[2] for x in tab[1])
        ws = [(W - 2 * M) * x[2] / tot for x in cols]

        def row(cells, bold=False):
            nonlocal y
            L = [lay(t, 7.5 if bold else 8.5, w - 6, bold) for t, w in zip(cells, ws)]
            hh = max([15] + [a[1] + 5 for a in L])
            if y + hh > H - M - 12:
                fresh()
                if not bold: row([x[1] for x in cols], True)
            x = M
            for (p, _), w in zip(L, ws):
                if bold: c.set_source_rgb(.9, .9, .9); c.rectangle(x, y, w, hh); c.fill(); c.set_source_rgb(0, 0, 0)
                c.rectangle(x, y, w, hh); c.set_line_width(.5); c.stroke(); put(p, x + 3, y + 2); x += w
            y += hh
        y += 6
        row([x[1] for x in cols], True)
        R = v.get(tab[0], [])
        for r in R: row([str(r.get(x[0], ""))[:1500] for x in cols])
        for _ in range(max(0, 12 - len(R))): row([""] * len(cols))
        y += 6
    fields(end)
    foot(); s.show_page(); s.finish()
    return out.getvalue()


def packet(parts):
    """Several filled-in forms as one PDF."""
    import pathlib
    import tempfile
    from .. import tools
    with tempfile.TemporaryDirectory() as t:
        L = []
        for i, (kind, v) in enumerate(parts):
            L.append(pathlib.Path(t) / f"{i:02d}.pdf")
            L[-1].write_bytes(pdf(kind, v))
        if len(L) > 1:
            tools.run(["pdfunite", *map(str, L), f"{t}/all.pdf"], check=True, timeout=30, capture_output=True)
            return pathlib.Path(t, "all.pdf").read_bytes()
        return L[0].read_bytes()
