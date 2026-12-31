"""The YARES field binder: finds the newest PDF, reads it on this laptop, and turns its checklists into ones you can tick.

Pages headed OPERATOR RECORD are personal. They are dropped as the file is read, before anything is saved or shown."""
import hashlib
import json
import pathlib
import re
import subprocess

from .. import tools

CODED = re.compile(r"(.*?)\s*\b([A-Z]\d{1,2})$")
NAMED = re.compile(r"binder|yares|\bares\b", re.I)
PRIVATE = re.compile(r"OPERATOR RECORD", re.I)
FOOT = re.compile(r"^\s*Contents\s+Record\s+Cards\b.*$", re.M)
FOLDER = pathlib.Path.home() / "Downloads"


class BinderError(Exception):
    """Shown to the user."""


def newest(folder=None):
    f = [p for p in pathlib.Path(folder or FOLDER).glob("*.pdf") if NAMED.search(p.name)]
    return max(f, key=lambda p: p.stat().st_mtime, default=None)


def choices(folder=None):
    """Every PDF in Downloads, newest first."""
    try:
        f = [(p.stat().st_mtime, p.name) for p in pathlib.Path(folder or FOLDER).iterdir() if p.suffix.lower() == ".pdf" and p.is_file()]
    except OSError:
        return []
    return [n for _, n in sorted(f, reverse=True)][:200]


def _run(*a):
    try:
        r = tools.run(a, capture_output=True, timeout=60)
    except FileNotFoundError:
        raise BinderError("The PDF reader (Poppler) is missing. Settings, Setup, Extras on the HF side has the link.")
    except subprocess.TimeoutExpired:
        raise BinderError("Reading the PDF took too long.")
    if r.returncode:
        raise BinderError("That PDF couldn't be read.")
    return r.stdout


def any_pages(text):
    """Pages of a PDF that isn't laid out like the YARES binder: all of them, named by their first line."""
    out = []
    for n, raw in enumerate(text.removesuffix("\f").split("\f"), 1):
        if PRIVATE.search(raw):
            continue
        lines = [re.sub(r"\s+", " ", x).strip() for x in raw.splitlines() if x.strip()]
        name = next((x for x in lines if re.search(r"[^\W\d_]{3}", x)), "")
        out.append({"page": n, "group": "Pages", "code": "", "title": f"{n}. {name[:70]}" if name else f"Page {n}",
                    "text": raw.strip("\n") if lines else "This page is a picture with no text. Choose As printed to see it."})
    return out


def like_ours(text):
    """The YARES binder heads most pages with a section and a code, such as REFERENCE B18."""
    heads = [re.split(r"\s{3,}", p.strip().splitlines()[0].strip())[0] for p in text.split("\f") if p.strip()]
    return sum(bool(CODED.match(h)) and h.upper() == h for h in heads) >= max(1, len(heads) * 0.3)


def split_pages(text):
    if not like_ours(text):
        return any_pages(text)
    out = []
    for n, raw in enumerate(text.split("\f"), 1):
        body = FOOT.sub("", raw).rstrip()
        lines = [x for x in body.splitlines() if x.strip()]
        if not lines:
            continue
        head = re.split(r"\s{3,}", lines[0].strip())[0]
        if PRIVATE.search(lines[0]) or n <= 2 or head == "NOTES":
            continue
        m = CODED.match(head)
        group, code = (m[1], m[2]) if m else (head, "")
        if head.startswith("FORMS"):
            group, code = "FORMS", re.sub(r"^FORMS\s+", "", head)
        rest = lines[1:]
        title = re.split(r"\s{4,}", rest[0].strip())[0] if rest else head
        if group != "FORMS" and len(rest) > 1 and not re.match(r"PURPOSE|[^\w(]|[A-Z]?\d", rest[1].strip()) and title.startswith(code + " ") and len(rest[1].strip()) < 45 and "PURPOSE" in " ".join(rest[2:3]):
            title += " " + rest[1].strip()
        out.append({"page": n, "group": group.title(), "code": code, "title": re.sub(rf"^{re.escape(code)}\s+", "", title) if code else title,
                    "text": "\n".join(body.splitlines()).strip("\n").split("\n", 1)[-1].strip("\n")})
    return out


def checklist(text):
    """Tick boxes (one or two columns) and numbered steps, with their headings: [{head, items}]."""
    out, left, right, col, num = [], None, None, 999, False
    def sec(h):
        out.append({"head": h, "items": []})
    for line in text.splitlines():
        s = line.strip()
        if not s:
            left = right = None if not num else left
            continue
        h = re.match(r"[A-Z]\d{1,2}\.\d+\s+(.+)", s)
        if h:
            sec(h[1]); left = right = None; num = False; continue
        at = [m.start() for m in re.finditer(r"\[ \]", line)]
        if at:
            if not out: sec("")
            num, items = False, out[-1]["items"]
            two = len(at) > 1 or at[0] > 45
            if two: col = at[-1]
            if at[0] < 45:
                left = {"text": line[at[0] + 3:col if two else None].strip()}; items.append(left)
                if not two and col < 999 and line[col:].strip() and line[col - 2:col].strip() == "":
                    left["text"] = line[at[0] + 3:col].strip()
                    if right: right["text"] += " " + line[col:].strip()
            if two:
                if at[0] >= 45 and line[:col].strip() and left: left["text"] += " " + line[:col].strip()
                right = {"text": line[at[-1] + 3:].strip()}; items.append(right)
            elif not two and not line[col:].strip(): right = None
            continue
        m = re.match(r"\s{0,6}(\d{1,2})\.\s+(\S.*)", line)
        if m:
            if not out: sec("")
            left, num = {"text": m[2].strip()}, True
            out[-1]["items"].append(left); continue
        if re.match(r"(•|PURPOSE|NOTE|See also|Source)", s) or num and re.match(r"\s{2}", line) and s[0].isupper() and left and left["text"].endswith("."):
            left = right = None; num = False; continue
        a, b = (line[:col].strip(), line[col:].strip()) if col < 999 and not num else (s, "")
        if a and left: left["text"] += " " + a
        if b and right: right["text"] += " " + b
    return [{"head": x["head"], "items": [i["text"] for i in x["items"] if i["text"]]} for x in out if x["items"]]


WANTED = ("D3", "D2", "D4", "A1", "A2", "A19", "A18", "A10", "B18", "B16", "B17")


class Binder:
    def __init__(self, folder):
        self.dir = pathlib.Path(folder)
        try:
            self.d = json.loads((self.dir / "binder.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.d = {"name": "", "pages": []}

    def load(self, path=None, folder=None, name=""):
        """name is one of choices(). Without it: the PDF chosen last time, or the newest one that's named like a binder."""
        if name:
            if name not in choices(folder):
                raise BinderError("That PDF isn't in Downloads any more.")
            path = pathlib.Path(folder or FOLDER) / name
        elif not path and self.d.get("chosen") and pathlib.Path(self.d["path"]).is_file():
            path = self.d["path"]
        p = pathlib.Path(path) if path else newest(folder)
        if not p or not p.is_file():
            raise BinderError("No binder PDF was found in Downloads. Save one there, then choose it from the list.")
        pages = split_pages(_run("pdftotext", "-layout", str(p), "-").decode("utf-8", "replace"))
        if not pages:
            raise BinderError("That PDF has no pages Grayline can show.")
        self.dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        for f in self.dir.glob("page-*.png"):
            f.unlink()
        self.d = {"name": p.name, "path": str(p), "chosen": not NAMED.search(p.name), "made": p.stat().st_mtime, "id": hashlib.sha256(p.read_bytes()).hexdigest()[:16], "pages": pages}
        f = self.dir / "binder.json"
        f.touch(mode=0o600)
        f.write_text(json.dumps(self.d), encoding="utf-8")
        return len(pages)

    def update_ready(self, folder=None):
        p = newest(folder)
        if self.d.get("chosen"):                # keep to the one that was chosen, unless it changed
            p = pathlib.Path(self.d["path"])
            p = p if p.is_file() else None
        return bool(p and (not self.d["pages"] or p.stat().st_mtime > self.d.get("made", 0) + 1))

    def index(self):
        return [{k: p[k] for k in ("page", "group", "code", "title")} for p in self.d["pages"]]

    def page(self, n):
        for p in self.d["pages"]:
            if p["page"] == n:
                return p
        raise BinderError("That page isn't available.")

    def picture(self, n):
        """The page as it looks in the PDF. Refuses private pages, because page() doesn't have them."""
        self.page(n)
        f = self.dir / f"page-{n}.png"
        if not f.exists():
            if not pathlib.Path(self.d["path"]).is_file() or hashlib.sha256(pathlib.Path(self.d["path"]).read_bytes()).hexdigest()[:16] != self.d["id"]:
                raise BinderError("The binder PDF has moved or changed. Import it again to see page pictures.")
            _run("pdftoppm", "-r", "110", "-f", str(n), "-l", str(n), "-singlefile", "-png", self.d["path"], str(f.with_suffix("")))
        return f.read_bytes()

    def search(self, q):
        w, out = q.lower().split(), []
        for p in self.d["pages"] if w else []:
            t = (p["title"] + " " + p["code"] + " " + p["text"]).lower()
            if all(x in t for x in w):
                i = max(0, p["text"].lower().find(w[0]) - 50)
                out.append((-sum((p["title"] + p["code"]).lower().count(x) * 20 + t.count(x) for x in w),
                            {**{k: p[k] for k in ("page", "group", "code", "title")}, "bit": re.sub(r"\s+", " ", p["text"][i:i + 170]).strip()}))
        return [x for _, x in sorted(out, key=lambda x: x[0])][:40]

    def lists(self):
        out = []
        for code in WANTED:
            ps = [p for p in self.d["pages"] if p["code"] == code]
            if ps:
                s = checklist("\n".join(p["text"] for p in ps))
                if s:
                    out.append({"code": code, "title": ps[0]["title"], "page": ps[0]["page"], "sections": s})
        return out
