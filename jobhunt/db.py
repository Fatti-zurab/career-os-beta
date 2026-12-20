import os, sqlite3, datetime
from .util import path

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies(
  ats TEXT, slug TEXT, name TEXT, source TEXT,
  status TEXT DEFAULT 'new',      -- new | ok | missing | error
  hot INTEGER DEFAULT 0,          -- 1 once it has ever posted something relevant
  jobs_count INTEGER DEFAULT 0, last_checked TEXT, last_error TEXT,
  PRIMARY KEY(ats, slug));
CREATE TABLE IF NOT EXISTS jobs(
  id TEXT PRIMARY KEY, ats TEXT, slug TEXT, company TEXT, native_id TEXT,
  title TEXT, location TEXT, emp_type TEXT, pay TEXT, url TEXT, description TEXT, published TEXT,
  first_seen TEXT, last_seen TEXT,
  rule_verdict TEXT, rule_reason TEXT, loc_class TEXT,
  screened_at TEXT, screen_json TEXT, tier TEXT, fit INTEGER, tier_reason TEXT,
  notified_at TEXT, user_status TEXT);
CREATE INDEX IF NOT EXISTS jobs_rule ON jobs(rule_verdict);
CREATE INDEX IF NOT EXISTS jobs_tier ON jobs(tier);
CREATE INDEX IF NOT EXISTS jobs_ats_rule ON jobs(ats, rule_verdict);
CREATE INDEX IF NOT EXISTS jobs_rule_reason ON jobs(rule_verdict, rule_reason);
CREATE INDEX IF NOT EXISTS jobs_screened ON jobs(screened_at);
CREATE TABLE IF NOT EXISTS yc_companies(
  slug TEXT PRIMARY KEY, name TEXT, website TEXT, one_liner TEXT, long_description TEXT,
  team_size INTEGER, batch TEXT, stage TEXT, regions TEXT, locations TEXT, tags TEXT, industries TEXT,
  yc_url TEXT, updated TEXT);
CREATE TABLE IF NOT EXISTS runs(started TEXT, kind TEXT, summary TEXT);
CREATE TABLE IF NOT EXISTS outreach(
  id INTEGER PRIMARY KEY AUTOINCREMENT, yc_slug TEXT UNIQUE, company TEXT, website TEXT, yc_url TEXT,
  score REAL, score_why TEXT, research TEXT, subject TEXT, body TEXT, idea TEXT, facts_used TEXT, gate_notes TEXT,
  status TEXT DEFAULT 'drafted',   -- drafted | sent | skipped | bad | replied | failed
  created TEXT, decided_at TEXT, tg_message_id INTEGER, notes TEXT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS news(link TEXT PRIMARY KEY, source TEXT, title TEXT, summary TEXT, published TEXT, processed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS targets(
  key TEXT PRIMARY KEY, norm TEXT, name TEXT, website TEXT, source TEXT, one_liner TEXT, description TEXT,
  team_size INTEGER, batch TEXT, stage TEXT, regions TEXT, tags TEXT, yc_url TEXT,
  funding_usd_m REAL, funding_round TEXT, funding_date TEXT, funding_url TEXT, funding_title TEXT,
  founders TEXT, iitr_alum INTEGER DEFAULT 0, iitr_evidence TEXT, country TEXT, enrich_sources TEXT, enriched_at TEXT, added TEXT);
CREATE INDEX IF NOT EXISTS targets_norm ON targets(norm);
"""

def now():
    return datetime.datetime.now().isoformat(timespec="seconds")

def connect():
    os.makedirs(path("data"), exist_ok=True)
    con = sqlite3.connect(path("data", "jobhunt.db"), timeout=60)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, col, typ in (("jobs", "closed_at", "TEXT"), ("targets", "sector", "TEXT"), ("targets", "city", "TEXT"), ("targets", "investors", "TEXT")):
        try:
            con.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, typ))
        except Exception:
            pass
    con.commit()
    return con
