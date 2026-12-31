"""Progress toward the well-known awards, from the log on this laptop."""
STATES = ("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD "
          "TN TX UT VT VA WA WV WI WY").split()
PARKS = {10: "Bronze", 20: "Silver", 30: "Gold", 40: "Platinum", 50: "Diamond", 75: "Sapphire"}      # Parks on the Air's levels, then every hundred
CONTS = {"NA": "North America", "SA": "South America", "EU": "Europe", "AF": "Africa", "AS": "Asia", "OC": "Oceania"}


def progress(rows):
    """rows: contacts already described with country and cont."""
    c, s, g, p, w, mine, matrix = {}, {}, {}, {}, set(), {}, {}
    for x in sorted(rows, key=lambda x: x["ts"]):
        if x.get("country"):
            c.setdefault(x["country"], x["call"])
            matrix.setdefault(x["country"], set()).add(f"{x['band']} {'Voice' if x['mode'] in ('SSB', 'USB', 'LSB', 'AM', 'FM') else 'CW' if x['mode'] == 'CW' else 'Digital'}")
        if x["state"] in STATES and x.get("country") in ("United States", "Alaska", "Hawaii"):
            s.setdefault(x["state"], x["call"])
        if len(x["grid"] or "") >= 4:
            g.setdefault(x["grid"][:4].upper(), x["call"])
        for r in filter(None, (x["park"] or "").split(",")):
            p[r] = p.get(r, 0) + 1
        if x.get("cont") in CONTS:
            w.add(x["cont"])
        for r in filter(None, (x["my_park"] or "").split(",")):
            d = mine.setdefault(f"{r} {x['ts'][:10]}", set())
            d.add((x["call"], x["band"], x["mode"]))
    goal = next((k for k in PARKS if k > len(p)), (len(p) // 100 + 1) * 100)
    return {"countries": {"n": len(c), "of": 100, "have": sorted(c)}, "states": {"n": len(s), "of": 50, "have": s, "need": [x for x in STATES if x not in s]},
            "grids": {"n": len(g), "of": 100, "have": sorted(g)}, "parks": {"n": len(p), "of": goal, "level": PARKS.get(goal, ""), "have": p},
            "continents": {"n": len(w), "of": 6, "need": [n for k, n in CONTS.items() if k not in w]},
            "activations": [{"what": k, "n": len(v), "ok": len(v) >= 10} for k, v in sorted(mine.items(), key=lambda kv: kv[0].split()[1], reverse=True)],
            "matrix": {k: sorted(v) for k, v in sorted(matrix.items())}}
