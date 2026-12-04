# Rate Outlook

What markets already price for 10 central banks (RBI, Fed, ECB, BoE, BoJ, PBoC, BoC, RBA, SNB, RBNZ), from free official data. No forecasts, no LLM-made numbers. Educational only; not investment advice.

- `scripts/fetch.py` pulls public sources, computes simple documented spreads, saves a daily snapshot and scores past meetings.
- `config/` holds hand-transcribed meeting calendars (with source URL and check date), mandates, and hand-verified policy changes.
- `data/latest.json` feeds the page; `data/snapshots/` is the track-record log.
- Refresh: GitHub Actions at 08:07 and 18:53 IST daily.
Gaps are shown as Unknown, never zero.
