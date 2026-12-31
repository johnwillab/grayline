"""Everything the user typed or the radio heard, back out as a simple file: a spreadsheet (csv), plain text, or json."""
import csv
import io
import json
import time
import zipfile

P = {"E": "Emergency", "P": "Priority", "W": "Welfare", "R": "Routine", "": ""}
t = lambda x: time.strftime("%Y-%m-%d %H:%M", time.localtime(x)) if x else ""
FORMATS = ("csv", "txt", "json")


def _cell(x):
    x = "" if x is None else str(x)
    return "'" + x if x[:1] in "=+-@" and not x.replace(".", "").lstrip("+-").isdigit() else x       # stops a spreadsheet running a cell as a formula


def table(heads, rows):
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(heads)
    w.writerows([[_cell(x) for x in r] for r in rows])
    return f.getvalue()


def _text(title, facts, parts):
    L = [title, "=" * len(title)] + [f"{k}: {v}" for k, v in facts if v not in ("", None)]
    for head, heads, rows in parts:
        L += ["", head, "-" * len(head)] + ["  ".join(str(x) for x in r if x not in ("", None)) for r in rows] + ([] if rows else ["None"])
    return "\n".join(L) + "\n"


def _net(d, i):
    n = d.net_view(i)
    return n["name"], [("Date", t(n["opened"])), ("Closed", t(n["closed"])), ("Frequency", n["freq"]), ("Net control", n["ncs"]), ("Backup", n["backup"]), ("Kind", n["kind"])], [
        ("Check-ins", ["Call", "Name", "Location", "Tactical", "Traffic", "Notes", "In", "Out"], [[c["call"], c["name"], c["place"], c["tactical"], P.get(c["traffic"], ""), c["notes"], t(c["t_in"]), t(c["t_out"])] for c in n["stations"]]),
        ("Messages", ["Time", "From", "To", "Traffic", "Message"], [[t(m["t"]), m["frm"], m["too"], P.get(m["prec"], ""), m["text"]] for m in n["messages"]])], n


def _dep(d, i):
    n = d.dep_view(i)
    return n["name"], [("Kind", n["kind"]), ("Started", t(n["opened"])), ("Finished", t(n["closed"])), ("Agency", n["agency"]), ("Location", n["place"]), ("My tactical call", n["tactical"]), ("I was", "in charge" if n["role"] == "lead" else "an operator")], [
        ("Activity log", ["Time", "What"], [[t(a["t"]), a["text"]] for a in n["log"]]),
        ("Operators", ["Call", "Name", "Tactical", "Location", "Supervisor", "Status", "In", "Out"], [[p["call"], p["name"], p["tactical"], p["place"], p["boss"], p["status"], t(p["t_in"]), t(p["t_out"])] for p in n["posts"]]),
        ("Messages", ["Time", "From", "To", "Traffic", "Message"], [[t(m["t"]), m["frm"], m["too"], P.get(m["prec"], ""), m["text"]] for m in n["messages"]]),
        ("Checklist items done", ["Time", "Item"], [[t(x), k.split("|", 1)[-1]] for k, x in n["ticks"].items()])], n


def _simple(d, kind, heard, channels):
    if kind == "people":
        R = d.people(); return "Regulars and stations", ["Call", "Name", "Location", "Notes", "Regular", "Nets", "Last heard"], [[p["call"], p["name"], p["town"], p["notes"], "Yes" if p["regular"] else "", p["nets"], t(p["last"])] for p in R], R
    if kind == "nets":
        R = d.nets(); return "Past nets", ["Net", "Date", "Closed", "Frequency", "Net control", "Stations", "Messages"], [[n["name"], t(n["opened"]), t(n["closed"]), n["freq"], n["ncs"], n["count"], n["traffic"]] for n in R], R
    if kind == "deps":
        R = d.deps(); return "Deployments", ["Name", "Kind", "Started", "Finished", "Agency", "Location", "Tactical"], [[x["name"], x["kind"], t(x["opened"]), t(x["closed"]), x["agency"], x["place"], x["tactical"]] for x in R], R
    if kind == "messages":
        R = d.q("SELECT * FROM message ORDER BY t"); return "Messages", ["Time", "From", "To", "Traffic", "Message"], [[t(m["t"]), m["frm"], m["too"], P.get(m["prec"], ""), m["text"]] for m in R], R
    if kind == "aprs":
        R = d.aprs_all(); return "APRS messages", ["Time", "From", "To", "Message", "State"], [[t(m["t"]), m["frm"], m["too"], m["text"], m["state"]] for m in R], R
    if kind == "heard":
        R = [{k: v for k, v in s.items() if k != "raw"} for s in heard]
        return "APRS stations heard", ["Station", "What", "Latitude", "Longitude", "Says", "Heard", "Times"], [[s["call"], s.get("symbol", ""), *(s.get("ll") or ("", "")), s.get("text", ""), t(s["t"]), s["n"]] for s in R], R
    if kind == "channels":
        return "UVL-15W channels", ["Number", "Name", "Receive MHz", "Transmit MHz", "Tone", "Power"], [[c["n"], c["name"], c["rx"] / 1e6, "" if c["rxonly"] else c["tx"] / 1e6, c["tone"] or "", ["Low", "Mid", "High"][c["power"]]] for c in channels], channels
    raise ValueError("That can't be exported.")


def make(d, kind, i, fmt, heard=(), channels=()):
    """(file name, bytes) for one thing."""
    if fmt not in FORMATS:
        raise ValueError("Choose a spreadsheet, text or JSON file.")
    if kind in ("net", "dep"):
        name, facts, parts, raw = (_net if kind == "net" else _dep)(d, int(i))
        stem = f"{name} {time.strftime('%Y-%m-%d', time.localtime(raw['opened']))}"
        body = json.dumps(raw, indent=1) if fmt == "json" else _text(name, facts, parts) if fmt == "txt" else "\r\n".join(f"{_cell(h)}\r\n" + table(c, r) for h, c, r in parts if r or h in ("Check-ins", "Activity log"))
    elif kind == "script":
        from . import script
        s = d.one("script", i); stem, steps = "Script " + s["name"], json.loads(s["steps"])
        body = json.dumps(steps, indent=1) if fmt == "json" else script.as_text(steps) + "\n" if fmt == "txt" else table(["Part", "Words"], [[x["head"], x["text"]] for x in steps])
    else:
        title, heads, rows, raw = _simple(d, kind, heard, channels)
        stem = f"{title} {time.strftime('%Y-%m-%d', time.localtime(d.now()))}"
        body = json.dumps(raw, indent=1) if fmt == "json" else _text(title, [], [("List", heads, rows)]) if fmt == "txt" else table(heads, rows)
    return f"{stem}.{fmt}", ("\ufeff" if fmt == "csv" else "").encode() + body.encode()


def everything(d, heard=(), channels=()):
    f = io.BytesIO()
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as z:
        for k in ("people", "nets", "deps", "messages", "aprs", "heard", "channels"):
            n, b = make(d, k, 0, "csv", heard, channels); z.writestr(n, b)
        for folder, kind, sql in (("Nets", "net", "SELECT id FROM net"), ("Deployments", "dep", "SELECT id FROM dep"), ("Scripts", "script", "SELECT id FROM script")):
            for r in d.q(sql):
                for fmt in ("csv", "txt", "json") if kind != "script" else ("txt",):
                    n, b = make(d, kind, r["id"], fmt); z.writestr(f"{folder}/{r['id']} {n}".replace(":", "-"), b)
    return f"Grayline field records {time.strftime('%Y-%m-%d')}.zip", f.getvalue()
