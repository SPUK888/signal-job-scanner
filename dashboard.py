"""SIGNAL — build the dashboard from REAL data.

The published SIGNAL page was a design with a hardcoded array of seven invented jobs, a
permanently-lit "LIVE" badge, and a render bug that left the list empty. Meanwhile
job_seeker.py was genuinely running every day at 12:15 and filling job_seeker.db with real
listings. A true front end and a working back end, never introduced to each other.

This joins them. Every number on the page now comes from the database or it does not appear.

RELEVANCE SCORING
The db stores (link, title, source, first_seen) — no fit score, because the LLM's verdicts go
into the text brief rather than the table. Rather than invent scores, this computes an honest,
deterministic one from keyword overlap with your beat, and shows exactly which terms
matched. A number you can check beats a number you have to trust.

It also exposes the finding that matters: RemoteOK's public API is a general feed, so most of
what the agent triages every day is retail and hospitality work. That is visible on the page
as a per-source relevance rate, because a scanner quietly reading the wrong feed is the kind
of thing that stays hidden for weeks.

Usage:  python signal_build.py        -> writes signal.html
"""
import sqlite3, os, re, html
from datetime import datetime, timedelta, timezone
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "job_seeker.db")
OUT = os.path.join(HERE, "signal.html")
BRIEF = os.path.join(HERE, "last_jobs_brief.txt")

# your beat, weighted. These are the words that make a listing worth his time.
BEAT = {
    "n8n": 10, "automation": 8, "workflow": 6, "zapier": 6, "make.com": 6, "no-code": 5,
    "nocode": 5, "low-code": 5, "integration": 5, "webhook": 5, "api": 4, "rpa": 6,
    "ai": 4, "llm": 7, "gpt": 5, "prompt": 5, "agent": 6, "chatbot": 5, "openai": 5,
    "python": 4, "script": 3, "data": 2, "analyst": 3, "sql": 3, "dashboard": 3,
    "junior": 3, "entry": 3, "remote": 1,
}
NOISE = ("coffee", "roaster", "hostess", "cashier", "warehouse", "labourer", "laborer",
         "driver", "nurse", "retail", "merchandis", "janitor", "cook", "server",
         "post office", "manufacturing", "store manager", "barista")


def score(title):
    """Return (0-100, matched terms). Deterministic and explainable — no model involved."""
    t = (title or "").lower()
    if any(n in t for n in NOISE):
        return 0, ["off-beat"]
    hits = [w for w in BEAT if w in t]
    if not hits:
        return 0, []
    raw = sum(BEAT[w] for w in hits)
    return min(99, int(raw / 28 * 100)), sorted(hits, key=lambda w: -BEAT[w])[:4]


def load():
    if not os.path.exists(DB):
        return []
    c = sqlite3.connect(DB)
    c.text_factory = lambda b: b.decode("utf-8", "replace")
    rows = list(c.execute("SELECT title, source, link, first_seen FROM seen "
                          "ORDER BY first_seen DESC LIMIT 400"))
    c.close()
    out = []
    for title, source, link, seen in rows:
        s, hits = score(title)
        out.append({"title": title or "", "source": source or "", "link": link or "",
                    "seen": seen or "", "fit": s, "hits": hits})
    return out


def ago(iso):
    try:
        t = datetime.fromisoformat(iso)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        d = datetime.now(timezone.utc) - t
        h = d.total_seconds() / 3600
        return f"{int(h)}h ago" if h < 24 else f"{int(h//24)}d ago"
    except Exception:
        return "-"


def build():
    jobs = load()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    new_today = [j for j in jobs if j["seen"][:10] == today]
    relevant = [j for j in jobs if j["fit"] >= 40]
    relevant.sort(key=lambda j: (-j["fit"], j["seen"]), reverse=False)
    relevant.sort(key=lambda j: -j["fit"])
    top = relevant[:20]

    # per-source relevance rate — the number that exposes a feed reading the wrong thing
    per_src = {}
    for j in jobs:
        d = per_src.setdefault(j["source"], {"n": 0, "rel": 0})
        d["n"] += 1
        d["rel"] += 1 if j["fit"] >= 40 else 0

    scanned = 0
    if os.path.exists(DB):
        c = sqlite3.connect(DB)
        scanned = c.execute("SELECT COUNT(*) FROM seen").fetchone()[0]
        first = c.execute("SELECT MIN(first_seen) FROM seen").fetchone()[0] or ""
        c.close()
    else:
        first = ""

    last_run = "never"
    if os.path.exists(BRIEF):
        last_run = datetime.fromtimestamp(os.path.getmtime(BRIEF)).strftime("%a %d %b %H:%M")
    stale = True
    try:
        stale = (datetime.now() - datetime.fromtimestamp(os.path.getmtime(BRIEF))).days >= 1
    except Exception:
        pass

    esc = html.escape
    cards = []
    for j in top:
        c = "#3FD08A" if j["fit"] >= 70 else ("#F2B24A" if j["fit"] >= 55 else "#6B7690")
        tags = "".join(f'<span class="tag">{esc(t)}</span>' for t in j["hits"])
        link = esc(j["link"]) if j["link"].startswith("http") else "#"
        cards.append(f"""<article class="job">
      <div class="ring"><svg width="44" height="44" viewBox="0 0 44 44">
        <circle cx="22" cy="22" r="18" fill="none" stroke="#232C40" stroke-width="4"></circle>
        <circle cx="22" cy="22" r="18" fill="none" stroke="{c}" stroke-width="4" stroke-linecap="round"
          stroke-dasharray="113.1" stroke-dashoffset="{113.1*(1-j['fit']/100):.1f}"
          transform="rotate(-90 22 22)"></circle></svg>
        <span class="pct">{j['fit']}</span></div>
      <div class="role"><div class="t"><a href="{link}" target="_blank" rel="noopener">{esc(j['title'][:110])}</a></div>
        <div class="tags"><span class="tag src">{esc(j['source'])}</span>{tags}</div></div>
      <div class="right"><span class="when">{ago(j['seen'])}</span></div>
    </article>""")

    src_rows = "".join(
        f'<span class="chip"><i style="background:{"#3FD08A" if d["rel"] else "#F2554A"}"></i>'
        f'{esc(s)} <b>{d["rel"]}/{d["n"]}</b></span>'
        for s, d in sorted(per_src.items(), key=lambda kv: -kv[1]["rel"]))

    empty = ('<div class="empty">Nothing cleared the relevance bar in the last 400 listings. '
             'That is a real result, not a bug — see the source panel above.</div>'
             if not top else "")

    doc = f"""<title>SIGNAL — Remote Job Scanner</title>
<style>
:root{{--bg:#0A0D14;--bg2:#0E121C;--surface:#141A28;--s2:#1A2233;--border:#232C40;--soft:#1B2333;
--ink:#EAF0FA;--dim:#94A0B8;--faint:#5E6B84;--acc:#4C8DFF;--good:#3FD08A;--mid:#F2B24A;
--mono:ui-monospace,"SF Mono","JetBrains Mono",Menlo,Consolas,monospace}}
*{{box-sizing:border-box}}html,body{{margin:0}}
body{{background:radial-gradient(1100px 500px at 82% -10%,rgba(76,141,255,.10),transparent 60%),var(--bg);
color:var(--ink);font:14px system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.5;min-height:100vh}}
.wrap{{max-width:1060px;margin:0 auto;padding:26px 20px 64px}}
.top{{display:flex;flex-wrap:wrap;gap:14px 18px;justify-content:space-between;align-items:center}}
.brand{{display:flex;align-items:center;gap:13px}}
.mark{{width:42px;height:42px;border-radius:11px;background:linear-gradient(155deg,#1c2a48,#111725);
border:1px solid var(--border);display:grid;place-items:center;position:relative}}
.mark::before{{content:"";position:absolute;width:15px;height:15px;border:2px solid var(--acc);border-radius:50%}}
.mark::after{{content:"";position:absolute;width:4px;height:4px;background:var(--acc);border-radius:50%}}
h1{{font-size:19px;letter-spacing:.24em;margin:0}}
.sub{{font-size:12px;color:var(--dim);margin-top:2px}}
.status{{display:inline-flex;align-items:center;gap:8px;font-size:12px;color:var(--dim);background:var(--surface);
border:1px solid var(--border);border-radius:999px;padding:7px 13px;font-family:var(--mono)}}
.dot{{width:8px;height:8px;border-radius:50%;background:{'#F2554A' if stale else 'var(--good)'}}}
.stats{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-top:24px}}
.stat{{background:var(--surface);border:1px solid var(--soft);border-radius:14px;padding:16px}}
.stat .n{{font-family:var(--mono);font-size:30px;font-weight:600;line-height:1}}
.stat .l{{font-size:11px;color:var(--faint);text-transform:uppercase;letter-spacing:.13em;margin-top:9px}}
.acc{{color:var(--acc)}}.hi{{color:var(--good)}}.warn{{color:var(--mid)}}
.panel{{background:linear-gradient(180deg,var(--bg2),var(--surface));border:1px solid var(--soft);
border-radius:16px;margin-top:14px;padding:16px}}
.ptitle{{font-size:11px;text-transform:uppercase;letter-spacing:.14em;color:var(--faint);margin-bottom:11px}}
.chips{{display:flex;flex-wrap:wrap;gap:7px}}
.chip{{font-family:var(--mono);font-size:12px;border:1px solid var(--border);background:var(--s2);
border-radius:8px;padding:6px 11px;color:var(--dim);display:flex;align-items:center;gap:8px}}
.chip i{{width:6px;height:6px;border-radius:50%;flex:none}}.chip b{{color:var(--ink)}}
.feedhead{{display:flex;justify-content:space-between;align-items:baseline;margin:30px 2px 12px;flex-wrap:wrap;gap:10px}}
.feedhead h2{{font-size:13px;text-transform:uppercase;letter-spacing:.16em;color:var(--dim);margin:0}}
.feedhead .meta{{font-size:12px;color:var(--faint);font-family:var(--mono)}}
.list{{display:flex;flex-direction:column;gap:10px}}
.job{{display:grid;grid-template-columns:44px 1fr auto;gap:14px;align-items:center;background:var(--surface);
border:1px solid var(--soft);border-radius:14px;padding:15px 17px}}
.job:hover{{border-color:#2A3D63;background:var(--s2)}}
.ring{{width:44px;height:44px;position:relative}}
.pct{{position:absolute;inset:0;display:grid;place-items:center;font-family:var(--mono);font-size:12px;font-weight:600}}
.role .t a{{color:var(--ink);text-decoration:none;font-weight:600;font-size:15px}}
.role .t a:hover{{color:var(--acc)}}
.tags{{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}}
.tag{{font-size:11px;color:var(--dim);background:var(--bg2);border:1px solid var(--soft);border-radius:6px;
padding:2px 8px;font-family:var(--mono)}}
.tag.src{{color:var(--acc);border-color:#2A3D63}}
.when{{font-size:12px;color:var(--faint);font-family:var(--mono)}}
.empty{{color:var(--dim);background:var(--surface);border:1px dashed var(--border);border-radius:14px;
padding:22px;text-align:center;font-size:13px}}
.foot{{margin-top:26px;border-top:1px solid var(--soft);padding-top:16px;font-size:12px;color:var(--faint);
display:flex;flex-wrap:wrap;gap:10px 16px;justify-content:space-between}}
.foot b{{color:var(--dim)}}
@media(max-width:720px){{.stats{{grid-template-columns:repeat(2,1fr)}}}}
</style>
<div class="wrap">
<header class="top">
  <div class="brand"><div class="mark"></div>
    <div><h1>SIGNAL</h1><div class="sub">Remote job scanner · real data from job_seeker.db</div></div></div>
  <span class="status"><span class="dot"></span> last run {esc(last_run)}</span>
</header>

<section class="stats">
  <div class="stat"><div class="n acc">{len(new_today)}</div><div class="l">Found today</div></div>
  <div class="stat"><div class="n">{scanned:,}</div><div class="l">Scanned since {esc(first[:10])}</div></div>
  <div class="stat"><div class="n {'hi' if top else 'warn'}">{top[0]['fit'] if top else 0}%</div><div class="l">Best fit</div></div>
  <div class="stat"><div class="n {'hi' if len(relevant) else 'warn'}">{len(relevant)}</div><div class="l">Relevant of last {len(jobs)}</div></div>
</section>

<section class="panel">
  <div class="ptitle">Sources — relevant / scanned (last {len(jobs)} listings)</div>
  <div class="chips">{src_rows}</div>
</section>

<div class="feedhead"><h2>Matched roles</h2>
  <span class="meta">scored on keyword fit · click to open</span></div>
<div class="list">{''.join(cards)}{empty}</div>

<div class="foot">
  <span>Live from <b>job_seeker.db</b> · scored deterministically, no invented numbers</span>
  <span>Built by <b>Scott Page</b> · Python + Ollama + Telegram, runs daily 12:15</span>
</div>
</div>"""
    with open(OUT, "w", encoding="utf-8") as f:
        f.write(doc)
    return {"scanned": scanned, "today": len(new_today), "relevant": len(relevant),
            "shown": len(top), "sources": per_src}


if __name__ == "__main__":
    r = build()
    print(f"signal.html written")
    print(f"  scanned total   : {r['scanned']:,}")
    print(f"  found today     : {r['today']}")
    print(f"  relevant/recent : {r['relevant']}   shown: {r['shown']}")
    print("  per source (relevant/scanned):")
    for s, d in sorted(r["sources"].items(), key=lambda kv: -kv[1]["rel"]):
        pct = d["rel"]/d["n"]*100 if d["n"] else 0
        print(f"    {s[:34]:<36}{d['rel']:>4}/{d['n']:<5} {pct:5.1f}%")
