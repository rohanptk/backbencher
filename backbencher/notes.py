"""Transcript to detailed lecture notes with a local model through Ollama."""
import json, os, re, urllib.error, urllib.request
from pathlib import Path

from . import engine as E

OLLAMA = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
if not OLLAMA.startswith("http"):
    OLLAMA = "http://" + OLLAMA
DEFAULT_MODEL = "qwen3:8b"
PART_WORDS = 2500  # ~15 min of lecture; small models summarise instead of note-taking when fed much more
OUT_RATIO = 0.6  # measured on a 90-min lecture with qwen3:8b (5,351 notes words / 8,705 transcript words) at notes words per transcript word; the app saves the measured value after each run
MARKER = "[PASTE YOUR RAW CLASS TRANSCRIPT HERE]"
FLAG = re.compile(r"\[(?:VERIFY|RECONSTRUCTED|UNCLEAR)\b[^\]\n]*\]")
TERM = re.compile(r"^\s*[-*]?\s*\*\*([^*\n]{1,60}?)\*\*\s*(?:—|–|-|:)\s*(\S.*)$", re.M)
SECTION = re.compile(r"^(#{2,3})\s+(?:\d+(?:\.\d+)*\.?\s+)?(.+)$", re.M)
EXTRA = re.compile(r"^##\s+(?:\d+(?:\.\d+)*\.?\s+)?(?:Open Items|Glossary)\b.*?(?=^#{1,2}\s|\Z)", re.M | re.S | re.I)
NOT_TERMS = {"definition", "example", "examples", "context", "conclusion", "application", "note", "summary", "key point",
             "key takeaway", "instructor remark", "date / session", "topics covered", "pros", "cons", "question", "answer"}
STYLE = [(" — ", " - "), ("—", " - "), ("–", "-"), ("⟶", "to"), ("→", "to"), ("⇒", "implies"), ("←", "from")]


# ---------- text
def split_transcript(txt, words=PART_WORDS):
    """Parts of about `words` words, cut on paragraph breaks; an over-long paragraph is cut on word count."""
    parts, cur, n = [], [], 0
    for para in (p.split() for p in txt.split("\n\n")):
        if cur and n + len(para) > words:
            parts.append(cur); cur, n = [], 0
        while len(para) > words:
            parts.append([" ".join(para[:words])]); para = para[words:]
        if para:
            cur.append(" ".join(para)); n += len(para)
    if cur:
        parts.append(cur)
    return ["\n\n".join(p) for p in parts]


def part_prompt(prompt_text, i, n):
    note = (f"\n\nNOTE: the transcript below is part {i} of {n} of one lecture. Write complete notes for this part only. "
            + ("Start with the title block. " if i == 1 else "Do not repeat the title, date or topics block; start directly with the first ## section. ")
            + "Do not write the Open Items or Glossary sections; they are compiled separately. "
              "Only write what was said in this part. Where the transcript is garbled, write [UNCLEAR: <best guess>] "
              "and move on; never fill a gap with general knowledge or generic headings. "
              "Write each definition on its own line as **Term** - definition.\n")
    return prompt_text.replace(MARKER, note + "\n" + MARKER) if MARKER in prompt_text else prompt_text.rstrip() + note


def clean_style(text):
    """The user's prompt asks for no em dashes or arrow glyphs; small models ignore that, so enforce it."""
    text = re.sub(r"^\s*<think>.*?</think>\s*", "", text, flags=re.S)
    for a, b in STYLE:
        text = text.replace(a, b)
    return text.strip() + "\n"


def assemble(parts):
    """Join per-part notes: one title block, sections renumbered, Open Items and Glossary compiled in code."""
    parts = [clean_style(p) for p in parts]
    glossary = {}
    for p in parts:
        for term, defn in TERM.findall(p):
            if term.strip().lower() not in NOT_TERMS and not defn.startswith("-"):  # skip labels and empty bullets
                glossary.setdefault(term.strip().lower(), (term.strip(), defn.strip()))
    body = []
    for i, p in enumerate(parts):
        p = EXTRA.sub("", p)
        if i:  # later parts: drop any repeated title/metadata the model wrote anyway
            p = re.sub(r"^(?:# .*|\*\*(?:Date|Topics covered|Session)[^\n]*)\n?", "", p, flags=re.M)
        body.append(p.strip())
    text, sec, sub = "\n\n".join(body), 0, 0

    def renumber(m):
        nonlocal sec, sub
        if m[1] == "##":
            sec, sub = sec + 1, 0
            return f"## {sec}. {m[2]}"
        sub += 1
        return f"### {max(sec, 1)}.{sub} {m[2]}"
    text = SECTION.sub(renumber, text)
    flags = list(dict.fromkeys(FLAG.findall(text)))
    text += "\n\n## Open Items to Verify\n\n" + ("\n".join(f"- [ ] {f}" for f in flags) or "None flagged.")
    text += "\n\n## Glossary\n\n" + ("\n".join(f"- **{t}** - {d}" for t, d in sorted(glossary.values(), key=lambda x: x[0].lower())) or "None collected.")
    return text + "\n"


# ---------- engines
def _json(url, body=None, timeout=10):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


def ollama_check(model):
    """Raise a plain-English error unless Ollama is running and has `model`. Returns True if it can think."""
    try:
        with _json(OLLAMA + "/api/tags") as r:
            names = {m["name"] for m in json.load(r).get("models", [])}
    except (urllib.error.URLError, OSError):
        raise RuntimeError("Ollama isn't running. Start Ollama from the Start menu, then try again.") from None
    if model not in names and f"{model}:latest" not in names:
        raise RuntimeError(f"The notes model isn't downloaded. In a terminal, run:  ollama pull {model}")
    try:
        with _json(OLLAMA + "/api/show", {"model": model}) as r:
            return "thinking" in json.load(r).get("capabilities", [])
    except (urllib.error.URLError, OSError, ValueError):
        return False


def ollama_chat(model, prompt, on_token=None, cancel=None, thinks=False):
    body = {"model": model, "stream": True, "messages": [{"role": "user", "content": prompt}],
            # Ollama's default context silently cuts the prompt; one part + prompt + notes fits in 16k
            "options": {"num_ctx": 16384, "num_predict": 8192, "temperature": 0.3}}
    if thinks:
        body["think"] = False
    out = []
    try:
        r = _json(OLLAMA + "/api/chat", body, timeout=900)  # CPU prefill can take minutes before the first token
    except urllib.error.HTTPError as ex:
        raise RuntimeError(f"Ollama refused the request: {ex.read().decode(errors='ignore')[:200]}") from None
    with r:
        for line in r:
            if cancel is not None and cancel.is_set():
                raise E.Cancelled()
            if not line.strip():
                continue
            msg = json.loads(line)
            if msg.get("error"):
                raise RuntimeError(f"Ollama: {msg['error']}")
            tok = msg.get("message", {}).get("content", "")
            out.append(tok)
            if on_token and tok:
                on_token(tok)
            if msg.get("done"):
                break
    return "".join(out)


def part_progress(done, size, total, written, expected):
    """Overall fraction: whole parts done plus this part's share, by transcript words.
    Within a part, progress = notes words written / notes words expected, held under 99% until the part ends."""
    inner = min(0.99, written / expected) if expected > 0 else 0
    return (done + size * inner) / total if total else 0


def make_notes(txt, prompt_text, model=None, status=None, cancel=None, ratio=OUT_RATIO):
    """The notes for one transcript, as Markdown text.
    `status(message, fraction)` gets progress, at most once per whole percent. `ratio` is the expected
    notes words per transcript word; after each part it is replaced by what this run actually produced."""
    model = model or DEFAULT_MODEL
    status = status or (lambda m, f: None)
    chunks = split_transcript(txt)
    sizes = [len(c.split()) for c in chunks]
    total, done, wrote_total, parts, shown = sum(sizes), 0, 0, [], [-1]

    def report(msg, frac):
        if int(frac * 100) != shown[0]:
            shown[0] = int(frac * 100)
            status(msg, frac)

    thinks = ollama_check(model)
    for i, (chunk, size) in enumerate(zip(chunks, sizes), 1):
        msg = f"Writing notes, part {i} of {len(chunks)}"
        expected, wrote = size * ratio, [0]

        def on_token(tok, msg=msg, size=size, expected=expected, wrote=wrote):
            wrote[0] += sum(ch.isspace() for ch in tok)  # whitespace count is a cheap word count
            report(msg, part_progress(done, size, total, wrote[0], expected))
        report(msg, part_progress(done, size, total, 0, expected))
        parts.append(ollama_chat(model, E.build_prompt(part_prompt(prompt_text, i, len(chunks)), chunk), on_token, cancel, thinks))
        done += size
        wrote_total += wrote[0]
        ratio = wrote_total / done if wrote_total else ratio  # calibrate the later parts on this lecture's own rate
    status("Notes written", 1.0)
    return assemble(parts)


def notes_path(base):
    return Path(base).with_name(Path(base).name + " - notes.md")


def save_notes(base, text, fallback=E.DATA / "Unsaved"):
    """Write next to the transcript; if that folder is gone (USB unplugged), into `fallback`. Returns the path."""
    try:
        notes_path(base).write_text(text, encoding="utf-8")
        return notes_path(base)
    except OSError:
        Path(fallback).mkdir(parents=True, exist_ok=True)
        p = notes_path(Path(fallback) / Path(base).name)
        p.write_text(text, encoding="utf-8")
        return p


# ---------- self-check
def selftest():
    import http.server, tempfile, threading
    txt = "\n\n".join(" ".join(f"w{p}_{i}" for i in range(n)) for p, n in enumerate([1000, 1000, 1000, 6000]))
    parts = split_transcript(txt)
    assert " ".join(" ".join(parts).split()) == " ".join(txt.split())  # nothing lost or reordered
    assert all(len(p.split()) <= PART_WORDS for p in parts) and len(parts) == 5
    assert parts[0].count("\n\n") == 1  # first two paragraphs together, cut on the paragraph break
    assert split_transcript("") == [] and split_transcript("a b") == ["a b"]

    assert part_progress(0, 100, 200, 25, 50) == 0.25 and part_progress(100, 100, 200, 0, 50) == 0.5
    assert part_progress(100, 100, 200, 10**6, 50) == 199 / 200  # a long-winded part never claims 100% early
    assert part_progress(0, 0, 0, 0, 0) == 0
    assert "part 2 of 3" in part_prompt("go", 2, 3) and "title block" not in part_prompt("go", 2, 3)
    assert part_prompt("go " + MARKER, 1, 2).endswith(MARKER)

    a = ("<think>hmm</think># Pricing\n**Date / Session:** x\n## 1. Basics\n### 1.1 Cost\n**Margin** — price minus cost → profit [VERIFY — board: chart]\n"
         "## Glossary\n- **Junk** - from glossary\n**Example** - not a term\n**Cons** - - x\n")
    b = "# Pricing again\n**Topics covered:** y\n## 4. Value\n### Willingness\n[UNCLEAR: cheez]\n**Anchor**: first price seen\n[UNCLEAR: cheez]\n"
    out = assemble([a, b])
    assert "—" not in out and "→" not in out and "think" not in out and "Pricing again" not in out
    assert "## 1. Basics" in out and "### 1.1 Cost" in out and "## 2. Value" in out and "### 2.1 Willingness" in out
    assert out.count("- [ ] [UNCLEAR: cheez]") == 1 and "- [ ] [VERIFY - board: chart]" in out
    gl = out.split("## Glossary")[1]
    assert gl.index("**Anchor**") < gl.index("**Margin**") and "Junk" in gl and out.count("## Glossary") == 1
    assert "Example" not in gl and "Cons" not in gl
    assert "never fill a gap" in part_prompt("go", 1, 2)

    reqs = []
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def reply(self, obj, code=200):
            self.send_response(code); self.end_headers()
            for o in obj:
                self.wfile.write(json.dumps(o).encode() + b"\n")
        def do_GET(self):
            self.reply([{"models": [{"name": "tiny:latest"}]}])
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reqs.append(body)
            if self.path == "/api/show":
                return self.reply([{"capabilities": ["completion", "thinking"]}])
            self.reply([{"message": {"content": "## Part\n**T** - d"}, "done": False}, {"message": {"content": "\n"}, "done": True}])
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    global OLLAMA
    old, OLLAMA = OLLAMA, f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        try:
            make_notes(txt, "go", model="missing")
            assert False
        except RuntimeError as ex:
            assert "ollama pull missing" in str(ex)
        seen = []
        notes = make_notes(txt, "go", model="tiny", status=lambda m, f: seen.append((m, f)))
        chats = [r for r in reqs if "messages" in r]
        assert len(chats) == 5 and chats[0]["think"] is False and chats[0]["options"]["num_ctx"] == 16384
        fr = [f for _, f in seen]
        assert fr == sorted(fr) and seen[-1] == ("Notes written", 1.0) and "## 5. Part" in notes and "- **T** - d" in notes
        assert any(m == "Writing notes, part 5 of 5" for m, _ in seen)
        ev = threading.Event(); ev.set()
        try:
            ollama_chat("tiny", "x", cancel=ev)
            assert False
        except E.Cancelled:
            pass
    finally:
        srv.shutdown(); srv.server_close(); OLLAMA = old
    OLLAMA, dead = f"http://127.0.0.1:{srv.server_address[1]}", OLLAMA
    try:
        ollama_check("tiny")
        assert False
    except RuntimeError as ex:
        assert "isn't running" in str(ex)
    finally:
        OLLAMA = dead
    with tempfile.TemporaryDirectory() as d:
        p = save_notes(Path(d) / "gone" / "Lec", "n", fallback=Path(d) / "fb")
        assert p == Path(d) / "fb" / "Lec - notes.md" and p.read_text() == "n"
    print("notes selftest ok")
