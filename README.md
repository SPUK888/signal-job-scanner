# SIGNAL — job scanner

Scans several job boards daily, judges each listing against a profile you write, and sends you
a short brief with the reasoning — **including why it rejected things**, which turns out to be
the useful half.

```
feeds ──▶ dedupe (sqlite) ──▶ keyword pre-filter ──▶ local LLM triage ──▶ brief + dashboard
```

## The finding that matters

The first version scanned whatever the popular remote-job APIs returned. After 686 listings it
had produced almost nothing worth reading, so I measured each source separately:

| Source | Relevant | Scanned | Hit rate |
|---|---|---|---|
| n8n community jobs | 19 | 25 | **76%** |
| WeWorkRemotely (all) | 2 | 112 | 1.8% |
| RemoteOK public API | 1 | 271 | **0.4%** |

RemoteOK's public `/api` is a general job board, not a remote-tech one — it was serving up
coffee roasters and warehouse work, and the agent was faithfully triaging every one of them.

**A scanner is only as good as its feeds, and you cannot tell which feeds are bad by reading
the brief — you have to measure them.** The dashboard now shows a per-source relevance rate for
exactly this reason, so a feed pointed at the wrong thing announces itself instead of quietly
wasting a daily pass for weeks.

## What's here

| File | |
|---|---|
| `scanner.py` | fetch → dedupe → filter → local LLM triage → Telegram brief |
| `dashboard.py` | builds a self-contained HTML dashboard from the database |

Both are standard library only, except that summarisation calls a local
[Ollama](https://ollama.com) model — so there's no API bill, whatever volume you scan.

## Setup

```bash
git clone https://github.com/SPUK888/signal-job-scanner
cd signal-job-scanner
cp .env.example .env        # Telegram bot token + chat id
ollama pull llama3.1
python scanner.py           # fetch, triage, send the brief
python dashboard.py         # writes signal.html
```

Then schedule `scanner.py` daily — Task Scheduler on Windows, cron on Linux.

## Configure it for yourself

Two things in `scanner.py`:

**`PROFILE`** — a few honest lines about who you are. The model is given this verbatim, so
overselling your level produces a brief full of roles that will reject you.

**`SOURCES`** — the feeds. Add your own, then *measure them* after a week and cut the ones that
aren't earning their place. That's the whole lesson of this repo.

Credentials come from the environment, never the source: `TG_BOT_TOKEN`, `TG_CHAT_ID`,
optionally `BART_N8N_WEBHOOK` to route through n8n instead.

## Design notes

- **The rejections are the product.** A brief that only lists matches gives you no way to tell
  whether the filter is working. Seeing *"SKIP — senior role, requires 5 years"* tells you the
  triage is sane; seeing it reject everything tells you the feeds are wrong.
- **Dedupe or you'll stop reading it.** Same story every morning kills the habit within a week.
- **Keyword pre-filter before the model**, so it only reads plausible candidates. Cheap even
  when the model is free, because it keeps the run short.
- **Scoring on the dashboard is deterministic keyword overlap**, not a model score — a number
  you can check beats a number you have to trust.

MIT licensed.
