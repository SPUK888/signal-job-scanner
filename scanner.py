#!/usr/bin/env python3
"""
Job Scanner - finds remote roles that fit YOUR profile, and says why they don't.

fetch job feeds -> dedupe (sqlite) -> a LOCAL model ranks them against your
profile -> deliver a short brief (Telegram, or an n8n webhook).

Set PROFILE below to describe yourself. Everything else follows from it: the
keyword pre-filter that keeps the model's workload small, and the prompt that
decides what is a genuine fit versus a stretch versus a waste of your time.

IT ONLY FINDS & REPORTS. It never applies for you - you apply yourself, manually.
Standard library only, no pip installs.
"""
import os, sys, json, sqlite3, re, html, urllib.request, urllib.parse
from datetime import datetime, timezone
import xml.etree.ElementTree as ET

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# ----------------------------- CONFIG ---------------------------------
OLLAMA_URL   = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5-coder:14b"
HERE         = os.path.dirname(os.path.abspath(__file__))
DB_PATH      = os.path.join(HERE, "job_seeker.db")
MAX_TO_BRAIN = 35
N8N_WEBHOOK  = os.environ.get("BART_N8N_WEBHOOK", "")   # same n8n->Telegram webhook is fine

# Each source = (kind, url). kind: "rss" | "remotive" | "remoteok"
# MEASURED relevance against your beat (2026-08-13), not guessed. Percentages are the
# share of a feed's listings that survive the fit filter:
#
#   n8n community jobs   76.0%   <- his actual market: freelance n8n gigs, real budgets
#   r/n8n                 ~40%   <- same crowd, some hiring posts
#   WWR back-end           3.8%
#   WeWorkRemotely all     1.8%
#   RemoteOK               0.4%  <- 271 listings, ONE relevant: coffee roasters and cashiers
#
# RemoteOK's public /api is a general board, not a remote-tech one, so it was burning a daily
# LLM pass triaging retail work. Demoted, not deleted, so the contrast stays measurable.
SOURCES = {
    # --- the lane that actually pays: freelance automation work ---
    "n8n community jobs":   ("rss",      "https://community.n8n.io/c/jobs/13.rss"),
    "r/n8n":                ("rss",      "https://www.reddit.com/r/n8n/new/.rss?limit=40"),
    # --- employed roles, kept but expected to be thin ---
    "WWR programming":      ("rss",      "https://weworkremotely.com/categories/remote-programming-jobs.rss"),
    "WWR back-end":         ("rss",      "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss"),
    "WeWorkRemotely (all)": ("rss",      "https://weworkremotely.com/remote-jobs.rss"),
    "Remotive":             ("remotive", "https://remotive.com/api/remote-jobs?limit=60"),
    # "RemoteOK":           ("remoteok", "https://remoteok.com/api"),   # 0.4% relevant - off
}

# ---- WHO YOU ARE -----------------------------------------------------------
# The model is told this verbatim. Be honest about level: overselling produces a
# brief full of roles that will reject you, which wastes the whole exercise.
PROFILE = """- Self-directed AI/automation builder. Skills: n8n, Python, Ollama/local LLMs,
  API and webhook integration, prompt engineering.
- Ships end to end and runs systems in production, but is not a senior engineer.
- Wants ~$1,000-1,500/month, fully remote, timezone-flexible (based in Asia)."""

# Only keep postings that touch your lane (keeps the noise down before the LLM).
FIT_KEYWORDS = [
    "automation", "n8n", "zapier", "make.com", "no-code", "no code", "low-code",
    "ai ", "a.i", "artificial intelligence", "machine learning", " ml ", "llm",
    "prompt", "python", "integration", "workflow", "rpa", "chatbot", "agent",
    "junior", "entry", "intern", "annotation", "data entry", "virtual assistant",
    "operations", "ops ", "zapier", "airtable", "api",
]
# ----------------------------------------------------------------------

def fetch(url, timeout=25):
    req = urllib.request.Request(url, headers={"User-Agent": "signal-jobscanner/1.0 (personal job search; +you@example.com)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()

def strip_html(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()

def parse_feed(raw):
    out = []
    try:
        root = ET.fromstring(raw)
    except Exception:
        return out
    ns = {"a": "http://www.w3.org/2005/Atom"}
    items = root.findall(".//item")
    if items:
        for it in items:
            out.append({
                "title":   strip_html(it.findtext("title")),
                "link":    (it.findtext("link") or "").strip(),
                "summary": strip_html(it.findtext("description"))[:400],
            })
    else:
        for it in root.findall(".//a:entry", ns):
            le = it.find("a:link", ns)
            out.append({
                "title":   strip_html(it.findtext("a:title", default="", namespaces=ns)),
                "link":    (le.get("href", "") if le is not None else ""),
                "summary": strip_html(it.findtext("a:summary", default="", namespaces=ns))[:400],
            })
    return out

def parse_remotive(raw):
    out = []
    try:
        data = json.loads(raw)
    except Exception:
        return out
    for j in data.get("jobs", []):
        title = f"{j.get('title','')} @ {j.get('company_name','')}".strip(" @")
        out.append({"title": title,
                    "link": j.get("url", "") or str(j.get("id", "")),
                    "summary": strip_html(j.get("description", ""))[:300]})
    return out

def parse_remoteok(raw):
    out = []
    try:
        data = json.loads(raw)
    except Exception:
        return out
    for j in data:
        if not isinstance(j, dict) or not j.get("position"):   # skip the leading legal/metadata object
            continue
        title = f"{j.get('position','')} @ {j.get('company','')}".strip(" @")
        summ = strip_html(j.get("description", "")) or " ".join(j.get("tags", []) or [])
        out.append({"title": title,
                    "link": j.get("url", "") or j.get("apply_url", ""),
                    "summary": summ[:300]})
    return out

def feed_items(kind, url):
    raw = fetch(url)
    if kind == "rss":      return parse_feed(raw)
    if kind == "remotive": return parse_remotive(raw)
    if kind == "remoteok": return parse_remoteok(raw)
    return []

def db():
    c = sqlite3.connect(DB_PATH)
    c.execute("create table if not exists seen("
              "link text primary key, title text, source text, first_seen text)")
    return c

def collect():
    c, new = db(), []
    for source, (kind, url) in SOURCES.items():
        try:
            feed = feed_items(kind, url)
        except Exception as e:
            print(f"[warn] {source}: {e}", file=sys.stderr); continue
        for it in feed:
            if not it["link"] or not it["title"]:
                continue
            if c.execute("select 1 from seen where link=?", (it["link"],)).fetchone():
                continue
            c.execute("insert or ignore into seen(link,title,source,first_seen) values(?,?,?,?)",
                      (it["link"], it["title"], source, datetime.now(timezone.utc).isoformat()))
            it["source"] = source
            new.append(it)
    c.commit(); c.close()
    return new

def relevant(items):
    """Keep only postings that touch your lane; fall back to all if none match."""
    hits = []
    for it in items:
        blob = (it["title"] + " " + it["summary"]).lower()
        if any(k in blob for k in FIT_KEYWORDS):
            hits.append(it)
    return hits or items

def brain(items):
    material = "\n".join(
        f"{i}. [{it['source']}] {it['title']} - {it['summary'][:180]}"
        for i, it in enumerate(items[:MAX_TO_BRAIN], 1)
    )
    prompt = f"""You are a sharp, honest job-matching scout. The candidate:
{PROFILE}

From the REMOTE JOB POSTINGS below, pick the 5-8 that BEST fit this person. For each write ONE line: "Role @ Company - why it fits + honest fit (STRONG or STRETCH)". Mark clearly SKIP for anything that is senior-only, needs years of experience, or looks like a scam/too-good-to-be-true - and say why in a few words, because the rejections are as useful as the matches. Then finish with "Scout's pick:" - the single best one to apply to today, and one honest sentence on how to pitch for it.

REMOTE JOB POSTINGS:
{material}

Format:
💼 JOB SEEKER BRIEF - {datetime.now().strftime('%a %d %b %Y')}
- <Role @ Company - why it fits + STRONG/STRETCH>
- <...>
🎯 Scout's pick: <best role + how to pitch>"""
    payload = {"model": OLLAMA_MODEL, "prompt": prompt, "stream": False,
               "options": {"temperature": 0.4, "num_predict": 900}}
    req = urllib.request.Request(OLLAMA_URL, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)["response"].strip()

def deliver(brief):
    print("\n" + "=" * 64 + "\n" + brief + "\n" + "=" * 64)
    out = os.path.join(HERE, "last_jobs_brief.txt")
    open(out, "w", encoding="utf-8").write(brief)
    print(f"[saved] {out}")
    # Preferred: direct Telegram (free, permanent, NO n8n dependency).
    tok, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    if tok and chat:
        try:
            url = f"https://api.telegram.org/bot{tok}/sendMessage"
            data = urllib.parse.urlencode({"chat_id": chat, "text": brief[:4000],
                                           "disable_web_page_preview": "true"}).encode()
            urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=30)
            print("[delivered] direct to Telegram (no n8n needed)"); return
        except Exception as e:
            print(f"[warn] direct Telegram failed: {e}", file=sys.stderr)
    if N8N_WEBHOOK:
        try:
            req = urllib.request.Request(
                N8N_WEBHOOK, data=json.dumps({"text": brief}).encode(),
                headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=30)
            print("[delivered] posted to n8n webhook -> Telegram")
        except Exception as e:
            print(f"[warn] n8n delivery failed: {e}", file=sys.stderr)
    else:
        print("[note] No delivery set - saved locally only. Set TG_BOT_TOKEN + "
              "TG_CHAT_ID (direct, permanent) or BART_N8N_WEBHOOK (n8n).")

if __name__ == "__main__":
    print(f"Job Seeker waking up... {len(SOURCES)} boards")
    new = collect()
    print(f"[collect] {len(new)} new posting(s)")
    if not new:
        print("No new postings. Standing down."); sys.exit(0)
    picks = relevant(new)
    print(f"[filter] {len(picks)} in your lane")
    brief = brain(picks)
    if brief:
        deliver(brief)
