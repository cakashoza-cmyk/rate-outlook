#!/usr/bin/env python3
"""Rate Outlook data pipeline.

Pulls only free, public, official/primary sources. Every number carries a source
and an as-of date. Anything that cannot be fetched is recorded as null with a
reason, and the page shows it as Unknown. No forecasts are produced here: the
"outlook" is what market prices already imply, computed with simple, documented
arithmetic.
"""
import csv, io, json, os, re, sys, time, zipfile, datetime as dt
import urllib.request, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
CFG = os.path.join(ROOT, "config")
UA = "Mozilla/5.0 (compatible; rate-outlook/1.0; +https://github.com/cakashoza-cmyk/rate-outlook)"
TODAY = dt.datetime.now(dt.timezone.utc).date()
HIST_START = "2023-01-01"
LOG = []
PROXY_THRESH_BP = 25


def fmt_d(d):
    return dt.date.fromisoformat(d).strftime("%-d %b %Y")


def log(msg):
    LOG.append(msg)
    print(msg, flush=True)


def get(url, tries=3, timeout=60, binary=False):
    cache = os.environ.get("RO_CACHE")
    if cache:
        import hashlib
        os.makedirs(cache, exist_ok=True)
        cf = os.path.join(cache, hashlib.md5(url.encode()).hexdigest())
        if os.path.exists(cf):
            b = open(cf, "rb").read()
            return b if binary else b.decode("utf-8-sig", errors="replace")
        b = _get(url, tries, timeout, True)
        open(cf, "wb").write(b)
        return b if binary else b.decode("utf-8-sig", errors="replace")
    return _get(url, tries, timeout, binary)


def _get(url, tries=3, timeout=60, binary=False):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                return b if binary else b.decode("utf-8-sig", errors="replace")
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code}"
            if e.code in (401, 403, 429) or (e.code == 404 and "fred.stlouisfed.org" not in url):
                break  # never retry around a refusal or rate limit
        except Exception as e:  # timeouts etc.
            last = str(e)[:120]
        time.sleep(3 * (i + 1))
    raise RuntimeError(f"{last} for {url}")


def safe(name, fn, *a):
    t0 = time.time()
    try:
        r = fn(*a)
        log(f"[ok] {name} ({time.time()-t0:.1f}s)")
        return r
    except Exception as e:
        log(f"[warn] {name}: {e}")
        return None


def fnum(x):
    try:
        x = str(x).strip()
        if x in ("", "NA", "N/A", "-", "nan", "NaN", "ND", "."):
            return None
        return float(x)
    except Exception:
        return None


def val(v, as_of, source, url, **kw):
    d = {"value": v, "as_of": as_of, "source": source, "url": url}
    d.update(kw)
    return d


def last_obs(series):
    s = [(d, v) for d, v in series if v is not None]
    return s[-1] if s else (None, None)


def last_change(series):
    s = [(d, v) for d, v in series if v is not None]
    for i in range(len(s) - 1, 0, -1):
        if abs(s[i][1] - s[i - 1][1]) > 1e-9:
            return {"date": s[i][0], "from": s[i - 1][1], "to": s[i][1]}
    return None


def thin(series, step_days=7):
    """Keep weekly points plus every change point and the last point."""
    out, lastd, lastv = [], None, None
    for d, v in series:
        if v is None:
            continue
        dd = dt.date.fromisoformat(d)
        if lastd is None or (dd - lastd).days >= step_days or v != lastv:
            out.append([d, round(v, 4)])
            lastd, lastv = dd, v
    if series:
        d, v = last_obs(series)
        if d and (not out or out[-1][0] != d):
            out.append([d, round(v, 4)])
    return out


# ----------------------------------------------------------------- sources
def bis_policy(area):
    url = f"https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/D.{area}?startPeriod=2023-01-01&format=csv"
    rows = list(csv.DictReader(io.StringIO(get(url))))
    s = sorted((r["TIME_PERIOD"], fnum(r["OBS_VALUE"])) for r in rows)
    return s, url


def fred(series_id):
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={HIST_START}"
    rows = list(csv.reader(io.StringIO(get(url, tries=4))))
    return [(r[0], fnum(r[1])) for r in rows[1:] if len(r) > 1], f"https://fred.stlouisfed.org/series/{series_id}"


def nyfed_effr():
    url = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/1.json"
    r = json.loads(get(url))["refRates"][0]
    return r, url


def ust_curve():
    out = {}
    for y in (TODAY.year - 1, TODAY.year):
        url = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
               f"{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv")
        for r in csv.DictReader(io.StringIO(get(url))):
            m, d, yy = r["Date"].split("/")
            out[f"{yy}-{m}-{d}"] = r
    return [(k, out[k]) for k in sorted(out)], "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/TextView?type=daily_treasury_yield_curve"


def ecb_series(key, n=1100):
    flow, rest = key.split("/", 1)
    url = f"https://data-api.ecb.europa.eu/service/data/{flow}/{rest}?lastNObservations={n}&format=csvdata"
    rows = list(csv.DictReader(io.StringIO(get(url))))
    out = {}
    for r in rows:
        out.setdefault(r["KEY"], []).append((r["TIME_PERIOD"], fnum(r["OBS_VALUE"])))
    for k in out:
        out[k].sort()
    return out, url


def boe_iadb(codes):
    start = "01/Jan/2023"
    url = ("https://www.bankofengland.co.uk/boeapps/database/_iadb-fromshowcolumns.asp?csv.x=yes"
           f"&Datefrom={start}&Dateto=now&SeriesCodes={','.join(codes)}&CSVF=TN&UsingCodes=Y&VPD=Y&VFD=N")
    rows = list(csv.DictReader(io.StringIO(get(url))))
    out = {c: [] for c in codes}
    for r in rows:
        d = dt.datetime.strptime(r["DATE"], "%d %b %Y").date().isoformat()
        for c in codes:
            out[c].append((d, fnum(r.get(c))))
    return out, "https://www.bankofengland.co.uk/boeapps/database/"


def boe_ois():
    import openpyxl
    url = "https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/latest-yield-curve-data.zip"
    z = zipfile.ZipFile(io.BytesIO(get(url, binary=True)))
    name = [n for n in z.namelist() if n.startswith("OIS daily")][0]
    wb = openpyxl.load_workbook(io.BytesIO(z.read(name)), read_only=True, data_only=True)
    res = {}
    for sheet, key in (("1. fwds, short end", "fwd"), ("3. spot, short end", "spot")):
        rows = list(wb[sheet].iter_rows(values_only=True))
        months = None
        for r in rows:
            if r and r[0] == "months:":
                months = r
        data = [r for r in rows if r and isinstance(r[0], dt.datetime) and any(isinstance(x, (int, float)) for x in r[1:])]
        if not data or not months:
            raise RuntimeError("OIS sheet empty (start of month?)")
        last = data[-1]
        res[key] = {"date": last[0].date().isoformat(),
                    "by_month": {int(m): float(v) for m, v in zip(months[1:], last[1:]) if isinstance(m, (int, float)) and isinstance(v, (int, float))}}
    return res, "https://www.bankofengland.co.uk/statistics/yield-curves"


def mof_jgb():
    rows = {}
    for url in ("https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/historical/jgbcme_all.csv",
                "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/jgbcme.csv"):
        try:
            txt = get(url)
        except Exception as e:
            log(f"[warn] MOF {url}: {e}")
            continue
        hdr = None
        for r in csv.reader(io.StringIO(txt)):
            if r and r[0] == "Date":
                hdr = r
                continue
            if hdr and r and re.match(r"\d{4}/\d{1,2}/\d{1,2}", r[0]):
                y, m, d = r[0].split("/")
                k = f"{y}-{int(m):02d}-{int(d):02d}"
                if k >= HIST_START:
                    rows[k] = dict(zip(hdr, r))
    if not rows:
        raise RuntimeError("no MOF rows")
    return [(k, rows[k]) for k in sorted(rows)], "https://www.mof.go.jp/english/policy/jgbs/reference/interest_rate/index.htm"


def boj_tona():
    start = (TODAY - dt.timedelta(days=70)).strftime("%Y%m")
    url = f"https://www.stat-search.boj.or.jp/api/v1/getDataCode?format=json&lang=en&db=FM01&code=STRDCLUCON&startDate={start}"
    j = json.loads(get(url))
    v = j["RESULTSET"][0]["VALUES"]
    s = [(f"{str(d)[:4]}-{str(d)[4:6]}-{str(d)[6:]}", fnum(x)) for d, x in zip(v["SURVEY_DATES"], v["VALUES"])]
    return s, "https://www.stat-search.boj.or.jp/"


def valet(codes):
    url = f"https://www.bankofcanada.ca/valet/observations/{','.join(codes)}/json?start_date={HIST_START}"
    j = json.loads(get(url))
    out = {c: [] for c in codes}
    for o in j["observations"]:
        for c in codes:
            if c in o:
                out[c].append((o["d"], fnum(o[c]["v"])))
    return out, "https://www.bankofcanada.ca/valet/docs"


def rba_table(table):
    url = f"https://www.rba.gov.au/statistics/tables/csv/{table}-data.csv"
    rows = list(csv.reader(io.StringIO(get(url))))
    titles = rows[1]
    data = []
    for r in rows:
        if r and re.match(r"\d{2}-[A-Za-z]{3}-\d{4}", r[0]):
            d = dt.datetime.strptime(r[0], "%d-%b-%Y").date().isoformat()
            data.append((d, r))
    return titles, data, url


def asx_rba():
    url = "https://www.asx.com.au/content/dam/asx/data/market_exp.csv"
    return json.loads(get(url)), "https://www.asx.com.au/markets/trade-our-derivatives-market/futures-market/rba-rate-tracker"


def snb_cube(cube):
    url = f"https://data.snb.ch/api/cube/{cube}/data/csv/en"
    txt = get(url)
    lines = txt.splitlines()
    i = next(k for k, l in enumerate(lines) if l.startswith('"Date"') or l.startswith("Date"))
    out = {}
    for r in csv.reader(io.StringIO("\n".join(lines[i + 1:])), delimiter=";"):
        if len(r) >= 3:
            out.setdefault(r[1], []).append((r[0], fnum(r[2])))
    return out, f"https://data.snb.ch/en/topics/ziredev/cube/{cube}"


def rbi_home():
    url = "https://www.rbi.org.in/"
    t = get(url)
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", t, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"(&nbsp;|\s)+", " ", t)
    def g(p):
        m = re.search(p, t)
        return m.group(1) if m else None
    asof = g(r"T-bills : [0-9.]+%\*.*?# as on ([A-Z][a-z]+ \d{1,2}, \d{4})")
    mk = g(r"\* \* as on ([A-Z][a-z]+ \d{1,2}, \d{4})")
    def iso(s):
        try:
            return dt.datetime.strptime(s, "%B %d, %Y").date().isoformat()
        except Exception:
            return None
    return {
        "repo": fnum(g(r"Policy Repo Rate : ([0-9.]+)%")),
        "sdf": fnum(g(r"Standing Deposit Facility Rate : ([0-9.]+)%")),
        "tb91": fnum(g(r"91 day T-bills : ([0-9.]+)%")),
        "tb182": fnum(g(r"182 day T-bills : ([0-9.]+)%")),
        "tb364": fnum(g(r"364 day T-bills : ([0-9.]+)%")),
        "call": g(r"Call Rates : ([0-9.]+% - [0-9.]+%)"),
        "market_asof": iso(asof) or iso(mk),
    }, url


def shibor():
    url = "https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/shibor/shibor.json"
    j = json.loads(get(url))
    d = j["data"]["showDateCN"][:10]
    return {r["termCode"]: fnum(r["shibor"]) for r in j["records"]}, d, "https://www.shibor.org/"


def oecd_cpi():
    url = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.TPS,DSD_PRICES@DF_PRICES_ALL,1.0/"
           "USA+GBR+CHN+IND+CAN+AUS+NZL+JPN+CHE.M+Q.N.CPI.PA._T.N.GY?startPeriod=2025-01&format=csv")
    rows = list(csv.DictReader(io.StringIO(get(url))))
    out = {}
    for r in rows:
        v = fnum(r["OBS_VALUE"])
        if v is None:
            continue
        a, f, p = r["REF_AREA"], r["FREQ"], r["TIME_PERIOD"]
        cur = out.get(a)
        # prefer monthly; otherwise quarterly
        if cur is None or (f == "M" and (cur[2] != "M" or p > cur[0])) or (f == cur[2] and p > cur[0]):
            out[a] = (p, v, f)
    return out, "https://data-explorer.oecd.org/ (Prices: CPI, % y/y)"


def oecd_gdp():
    url = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.NAD,DSD_NAMAIN1@DF_QNA_EXPENDITURE_GROWTH_OECD,/"
           "Q..USA+GBR+JPN+CHN+IND+CAN+AUS+CHE+NZL.S1..B1GQ......GY.?startPeriod=2025-Q1&format=csv")
    rows = list(csv.DictReader(io.StringIO(get(url))))
    out = {}
    for r in rows:
        v = fnum(r["OBS_VALUE"])
        if v is None:
            continue
        a, p = r["REF_AREA"], r["TIME_PERIOD"]
        if a not in out or p > out[a][0]:
            out[a] = (p, v)
    return out, "https://data-explorer.oecd.org/ (Quarterly GDP, real, % y/y)"


def eurostat(ds, params):
    url = f"https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/{ds}?{params}&lastTimePeriod=1"
    j = json.loads(get(url))
    t = list(j["dimension"]["time"]["category"]["index"].keys())[0]
    v = list(j["value"].values())[0]
    return t, v, f"https://ec.europa.eu/eurostat/databrowser/view/{ds}/default/table"


def ons_cpi():
    url = "https://www.ons.gov.uk/generator?format=csv&uri=/economy/inflationandpriceindices/timeseries/d7g7/mm23"
    rows = list(csv.reader(io.StringIO(get(url))))
    m = [(r[0], fnum(r[1])) for r in rows if len(r) > 1 and re.match(r"^\d{4} [A-Z]{3}$", r[0])]
    p, v = m[-1]
    d = dt.datetime.strptime(p.title(), "%Y %b").strftime("%Y-%m")
    return d, v, "https://www.ons.gov.uk/economy/inflationandpriceindices/timeseries/d7g7/mm23"


def us_cpi():
    try:
        s, url = fred("CPIAUCNS")
        s = [(d, v) for d, v in s if v is not None]
        dd = dict(s)
        for d, v in reversed(s):
            prev = dd.get(f"{int(d[:4]) - 1}{d[4:]}")
            if prev:
                return d[:7], round((v / prev - 1) * 100, 2), url + " (BLS CPI-U, NSA; y/y computed)"
        raise RuntimeError("no month with a prior-year value")
    except Exception as e:
        log(f"[info] FRED CPI failed ({e}); using BLS public API v1")
    url = "https://api.bls.gov/publicAPI/v1/timeseries/data/CUUR0000SA0"
    j = json.loads(get(url))
    rows = {(int(r["year"]), r["period"]): float(r["value"]) for r in j["Results"]["series"][0]["data"] if r["period"].startswith("M") and fnum(r["value"]) is not None}
    for (y, m) in sorted(rows, reverse=True):
        prev = rows.get((y - 1, m))
        if prev:
            break
    else:
        raise RuntimeError("BLS: no month with a prior-year value")
    return f"{y}-{int(m[1:]):02d}", round((rows[(y, m)] / prev - 1) * 100, 2), "https://www.bls.gov/cpi/ (BLS CPI-U all items NSA; y/y computed)"


# ----------------------------------------------------------------- helpers
def spread_bp(y, r0):
    return None if (y is None or r0 is None) else round((y - r0) * 100)


def lean_from(bp):
    if bp is None:
        return "Unknown"
    if bp >= 15:
        return "Hikes priced"
    if bp <= -15:
        return "Cuts priced"
    return "Roughly on hold"


def next_meetings(cfg, n=3):
    if cfg.get("rule") == "lpr20":
        out, d = [], TODAY
        while len(out) < n:
            cand = dt.date(d.year, d.month, 20)
            while cand.weekday() >= 5:
                cand += dt.timedelta(days=1)
            if cand >= TODAY:
                out.append(cand.isoformat())
            d = (d.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        return out
    return [d for d in cfg["dates"] if d >= TODAY.isoformat()][:n]


def asof_series(series, key):
    for d, r in reversed(series):
        v = fnum(r.get(key))
        if v is not None:
            return d, v
    return None, None


# ----------------------------------------------------------------- banks
def build():
    meetings = json.load(open(os.path.join(CFG, "meetings.json")))
    targets = json.load(open(os.path.join(CFG, "targets.json")))
    overrides = json.load(open(os.path.join(CFG, "overrides.json")))

    cpi_o = safe("OECD CPI", oecd_cpi) or ({}, None)
    gdp_o = safe("OECD GDP", oecd_gdp) or ({}, None)

    banks = []
    BIS_URL = "https://data.bis.org/topics/CBPOL"

    def base(bid, name, country, ccy, area, oecd_code):
        return {"id": bid, "name": name, "country": country, "currency": ccy, "bis_area": area, "oecd": oecd_code,
                "policy": None, "meetings": None, "market": {"method": "none", "overnight": None, "tenors": [],
                "next_bp": None, "next_note": "", "m12_bp": None, "m12_note": "", "lean": "Unknown", "notes": []},
                "macro": {}, "history": {"policy": [], "market": None}}

    def set_policy(b, series, source, url, label=None, current=None, extra=None):
        """series: official daily history; current: optional fresher official value (dict)."""
        d, v = last_obs(series)
        lc = last_change(series)
        lc_src = {"source": source, "url": url} if lc else None
        if current and current["value"] is not None and (v is None or abs(current["value"] - v) > 1e-9 or current["as_of"] > (d or "")):
            if v is not None and abs(current["value"] - v) > 1e-9:
                ov = [o for o in overrides.get(b["id"], []) if abs(o["to"] - current["value"]) < 1e-9 and o["date"] > (d or "")]
                if ov:
                    lc = {"date": ov[-1]["date"], "from": ov[-1]["from"], "to": ov[-1]["to"]}
                    lc_src = {"source": "Official press release (hand-verified)", "url": ov[-1]["url"], "note": ov[-1]["note"]}
                else:
                    lc = {"date": None, "from": v, "to": current["value"], "after": d}
                    lc_src = {"source": "Unknown: official rate differs from series; change date not yet in data", "url": url}
                series = series + [(current["as_of"], current["value"])]
            d, v = current["as_of"], current["value"]
            source_cur, url_cur = current["source"], current["url"]
        else:
            source_cur, url_cur = source, url
        b["policy"] = {"value": v, "label": label, "as_of": d, "source": source_cur, "url": url_cur,
                       "last_change": dict(lc, **lc_src) if lc else None}
        if extra:
            b["policy"].update(extra)
        b["history"]["policy"] = thin([(x, y) for x, y in series if x >= HIST_START])
        return v

    def set_meet(b):
        c = meetings[b["id"]]
        nxt = next_meetings(c)
        b["meetings"] = {"next": nxt, "label": c["label"], "url": c["url"], "checked": c["checked"],
                         "status": "ok" if nxt else "Unknown: calendar needs updating"}

    def set_macro(b, cpi=None, gdp=None):
        t = targets[b["id"]]
        if cpi is None and b["oecd"] in cpi_o[0]:
            p, v, f = cpi_o[0][b["oecd"]]
            cpi = val(round(v, 2), p, "OECD Prices (national CPI, % y/y)" + (" quarterly" if f == "Q" else ""), "https://data-explorer.oecd.org/")
        if gdp is None and b["oecd"] in gdp_o[0]:
            p, v = gdp_o[0][b["oecd"]]
            gdp = val(round(v, 2), p, "OECD Quarterly National Accounts (real GDP, % y/y)", "https://data-explorer.oecd.org/")
        pol = b["policy"]["value"] if b["policy"] else None
        real = None
        if cpi and cpi.get("value") is not None and pol is not None:
            real = val(round(pol - cpi["value"], 2), cpi["as_of"], "Computed: policy rate minus latest CPI y/y (ex-post)", "")
        gap = None
        if cpi and cpi.get("value") is not None and t.get("mid") is not None:
            gap = round(cpi["value"] - t["mid"], 2)
        b["macro"] = {"cpi": cpi, "target": t, "cpi_gap": gap, "real_rate": real, "gdp": gdp}

    def add_tenor(b, tenor, y, asof, src, url, r0):
        b["market"]["tenors"].append({"tenor": tenor, "yield": y, "as_of": asof, "source": src, "url": url,
                                      "spread_bp": spread_bp(y, r0)})

    # ---------------- Fed
    b = base("fed", "Federal Reserve", "United States", "USD", "US", "USA")
    up = safe("FRED DFEDTARU", fred, "DFEDTARU")
    lo = safe("FRED DFEDTARL", fred, "DFEDTARL")
    ny = safe("NY Fed EFFR", nyfed_effr)
    bis = safe("BIS US", bis_policy, "US")
    if up and lo:
        lod = dict(lo[0])
        series = [(d, v) for d, v in up[0] if v is not None]
        rng = {d: (lod.get(d), v) for d, v in series}
        d, v = last_obs(series)
        cur = None
        if ny and ny[0]["effectiveDate"] > d:
            cur = val(ny[0]["targetRateTo"], ny[0]["effectiveDate"], "NY Fed (target range, upper bound)", ny[1])
        pv = set_policy(b, series, "FRED DFEDTARU/DFEDTARL (Federal Reserve Board)", up[1], label="upper bound", current=cur)
        low = (cur and ny[0]["targetRateFrom"]) or rng.get(d, (None,))[0]
        b["policy"]["range"] = [low, pv]
    elif ny:
        r = ny[0]
        series = (bis[0] if bis else [])
        set_policy(b, [], "NY Fed", ny[1], label="upper bound", current=val(r["targetRateTo"], r["effectiveDate"], "NY Fed (target range, upper bound)", ny[1]))
        b["policy"]["range"] = [r["targetRateFrom"], r["targetRateTo"]]
    set_meet(b)
    r0 = None
    if ny:
        r0 = ny[0]["percentRate"]
        b["market"]["overnight"] = val(r0, ny[0]["effectiveDate"], "EFFR, NY Fed", ny[1])
    ust = safe("US Treasury curve", ust_curve)
    if ust:
        for tn, col in (("3m", "3 Mo"), ("6m", "6 Mo"), ("1y", "1 Yr"), ("2y", "2 Yr")):
            d, y = asof_series(ust[0], col)
            add_tenor(b, tn, y, d, "US Treasury par yield curve (CMT)", ust[1], r0)
        b["history"]["market"] = {"label": "2y Treasury yield", "points": thin([(d, fnum(r.get("2 Yr"))) for d, r in ust[0]])}
    b["market"]["method"] = "proxy"
    b["market"]["next_note"] = "Not computed: fed funds futures (the true implied path) are not available from a free primary source."
    c = safe("US CPI", us_cpi)
    set_macro(b, cpi=val(c[1], c[0], "BLS CPI-U all items NSA, % y/y (computed)", c[2]) if c else None)
    b["market"]["notes"].append("Treasury bill/note yields minus EFFR. Includes term premium and bill supply effects; CMT yields are bond-equivalent, not OIS.")
    banks.append(b)

    # ---------------- ECB
    b = base("ecb", "European Central Bank", "Euro area", "EUR", "XM", None)
    dfr = safe("ECB DFR", ecb_series, "FM/D.U2.EUR.4F.KR.DFR.LEV")
    if dfr:
        set_policy(b, list(dfr[0].values())[0], "ECB Data Portal (deposit facility rate)", "https://data.ecb.europa.eu/data/datasets/FM/FM.D.U2.EUR.4F.KR.DFR.LEV", label="deposit facility rate")
    else:
        bis = safe("BIS XM", bis_policy, "XM")
        if bis: set_policy(b, bis[0], "BIS central bank policy rates", BIS_URL, label="deposit facility rate")
    set_meet(b)
    est = safe("ECB ESTR", ecb_series, "EST/B.EU000A2X2A25.WT", 10)
    r0 = None
    if est:
        d, r0 = last_obs(list(est[0].values())[0])
        b["market"]["overnight"] = val(r0, d, "€STR, ECB", "https://data.ecb.europa.eu/data/datasets/EST")
    yc = safe("ECB YC", ecb_series, "YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_3M+SR_6M+SR_1Y+SR_2Y", 800) or (time.sleep(20) or safe("ECB YC (retry)", ecb_series, "YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_3M+SR_6M+SR_1Y+SR_2Y", 800))
    if yc:
        for tn, k in (("3m", "SR_3M"), ("6m", "SR_6M"), ("1y", "SR_1Y"), ("2y", "SR_2Y")):
            s = yc[0].get(f"YC.B.U2.EUR.4F.G_N_A.SV_C_YM.{k}", [])
            d, y = last_obs(s)
            add_tenor(b, tn, round(y, 3) if y is not None else None, d, "ECB AAA euro area govt yield curve (spot)", "https://data.ecb.europa.eu/data/datasets/YC", r0)
        b["history"]["market"] = {"label": "2y AAA govt spot yield", "points": thin(yc[0].get("YC.B.U2.EUR.4F.G_N_A.SV_C_YM.SR_2Y", []))}
    b["market"]["method"] = "proxy"
    b["market"]["next_note"] = "Not computed: €STR futures/OIS are not available from a free primary source."
    b["market"]["notes"].append("AAA-rated euro govt spot yields minus €STR. Govt curve trades below OIS (scarcity/safety), so cuts may look larger than priced.")
    e = safe("Eurostat HICP", eurostat, "prc_hicp_minr", "geo=EA&unit=RCH_A&coicop18=TOTAL")
    g = safe("Eurostat GDP", eurostat, "namq_10_gdp", "geo=EA20&unit=CLV_PCH_SM&s_adj=SCA&na_item=B1GQ")
    set_macro(b, cpi=val(e[1], e[0], "Eurostat HICP (euro area, % y/y)", e[2]) if e else None,
              gdp=val(g[1], g[0], "Eurostat (EA20 real GDP, % y/y, SCA)", g[2]) if g else None)
    banks.append(b)

    # ---------------- BoE
    b = base("boe", "Bank of England", "United Kingdom", "GBP", "GB", "GBR")
    ia = safe("BoE IADB", boe_iadb, ["IUDBEDR", "IUDSOIA"])
    r0 = None
    if ia:
        set_policy(b, ia[0]["IUDBEDR"], "Bank of England database (Bank Rate, IUDBEDR)", ia[1], label="Bank Rate")
        d, r0 = last_obs(ia[0]["IUDSOIA"])
        b["market"]["overnight"] = val(r0, d, "SONIA, Bank of England (IUDSOIA)", ia[1])
    set_meet(b)
    ois = safe("BoE OIS", boe_ois)
    if ois and r0 is not None:
        fw, sp = ois[0]["fwd"], ois[0]["spot"]
        for tn, m in (("3m", 3), ("6m", 6), ("1y", 12), ("2y", 24)):
            y = sp["by_month"].get(m)
            add_tenor(b, tn + " OIS", round(y, 3) if y else None, sp["date"], "BoE UK OIS spot curve", ois[1], r0)
        nm = b["meetings"]["next"]
        if nm:
            md = dt.date.fromisoformat(nm[0])
            nd = dt.date.fromisoformat(nm[1]) if len(nm) > 1 else md + dt.timedelta(days=45)
            base_d = dt.date.fromisoformat(fw["date"])
            # forward 1-month-ish after the meeting, before the following meeting
            target_days = (md - base_d).days + min(20, max(5, (nd - md).days // 2))
            m_after = max(1, round(target_days / 30.4))
            f = fw["by_month"].get(m_after)
            if f is not None:
                b["market"]["next_bp"] = round((f - r0) * 100)
                b["market"]["next_note"] = f"OIS instantaneous forward at {m_after}m ({fw['date']} curve) minus SONIA. Small term premium possible."
        f12 = fw["by_month"].get(12)
        if f12 is not None:
            b["market"]["m12_bp"] = round((f12 - r0) * 100)
            b["market"]["m12_note"] = "OIS forward at 12m minus SONIA (true market-implied, OIS)."
        b["market"]["method"] = "true"
        b["market"]["notes"].append("UK OIS curve published daily by the Bank of England: a true market-implied path (risk-neutral; may include a small term premium).")
    else:
        b["market"]["method"] = "none"
        b["market"]["notes"].append("BoE OIS file unavailable on this run (it can be empty on the first business days of a month).")
    o = safe("ONS CPI", ons_cpi)
    set_macro(b, cpi=val(o[1], o[0], "ONS CPI annual rate (D7G7)", o[2]) if o else None)
    banks.append(b)

    # ---------------- BoJ
    b = base("boj", "Bank of Japan", "Japan", "JPY", "JP", "JPN")
    bis = safe("BIS JP", bis_policy, "JP")
    if bis:
        set_policy(b, bis[0], "BIS central bank policy rates (BoJ policy rate)", BIS_URL, label="short-term policy rate")
    set_meet(b)
    tona = safe("BoJ TONA", boj_tona)
    r0 = None
    if tona:
        d, r0 = last_obs(tona[0])
        b["market"]["overnight"] = val(r0, d, "Uncollateralized overnight call rate (TONA), BoJ", tona[1])
    jgb = safe("MOF JGB", mof_jgb)
    if jgb:
        for tn, col in (("1y", "1Y"), ("2y", "2Y")):
            d, y = asof_series(jgb[0], col)
            add_tenor(b, tn, y, d, "Japan MOF JGB interest rates", jgb[1], r0)
        b["history"]["market"] = {"label": "2y JGB yield", "points": thin([(d, fnum(r.get("2Y"))) for d, r in jgb[0]])}
    b["market"]["method"] = "proxy"
    b["market"]["next_note"] = "Not computed: TONA OIS/futures are not available from a free primary source."
    b["market"]["notes"].append("JGB 1y/2y yields minus TONA. No sub-1y JGB yields in the free MOF file.")
    set_macro(b)
    if not b["macro"].get("cpi"):
        b["macro"]["cpi"] = {"value": None, "reason": "Unknown: Japan CPI is on e-Stat, which needs a registered API key; OECD feed had no Japan rows this run."}
    banks.append(b)

    # ---------------- PBoC
    b = base("pboc", "People's Bank of China", "China", "CNY", "CN", "CHN")
    bis = safe("BIS CN", bis_policy, "CN")
    if bis:
        set_policy(b, bis[0], "BIS central bank policy rates (China series = 1-year Loan Prime Rate)", BIS_URL, label="1-year LPR")
    set_meet(b)
    sh = safe("Shibor", shibor)
    if sh:
        rates, d, url = sh
        r0 = rates.get("O/N")
        b["market"]["overnight"] = val(r0, d, "Shibor O/N (CFETS)", url)
        for tn, k in (("3m", "3M"), ("6m", "6M"), ("1y", "1Y")):
            add_tenor(b, tn + " Shibor", rates.get(k), d, "Shibor (CFETS)", url, r0)
    b["market"]["method"] = "none"
    b["market"]["next_note"] = "Not computed: no sound free market-implied measure for PBoC policy moves."
    b["market"]["m12_note"] = "Not computed. Shibor term spreads are shown as context only (vs Shibor O/N, not vs the LPR)."
    b["market"]["notes"].append("PBoC steers mainly via the 7-day reverse repo and liquidity operations; interbank term spreads also reflect liquidity and bank funding, so they are not an implied policy path.")
    set_macro(b)
    banks.append(b)

    # ---------------- RBI
    b = base("rbi", "Reserve Bank of India", "India", "INR", "IN", "IND")
    bis = safe("BIS IN", bis_policy, "IN")
    rh = safe("RBI homepage", rbi_home)
    cur = None
    if rh and rh[0]["repo"] is not None:
        cur = val(rh[0]["repo"], TODAY.isoformat(), "RBI homepage, Policy Repo Rate (fetched)", rh[1])
    set_policy(b, bis[0] if bis else [], "BIS central bank policy rates", BIS_URL, label="policy repo rate", current=cur)
    set_meet(b)
    if rh:
        r = rh[0]
        r0 = r["repo"]
        b["market"]["overnight"] = val(r["call"], r["market_asof"], "Call money range, RBI homepage (reference only; spreads use repo)", rh[1])
        for tn, k in (("91d", "tb91"), ("182d", "tb182"), ("364d", "tb364")):
            add_tenor(b, tn + " T-bill", r[k], r["market_asof"], "RBI homepage: T-bill cut-off at last auction", rh[1], r0)
    b["market"]["method"] = "proxy"
    b["market"]["next_note"] = "Not computed: no free primary source for MIBOR OIS."
    b["market"]["notes"].append("T-bill cut-off yields at the last auction minus the repo rate. Auctions can pre-date a policy move, and system liquidity strongly moves T-bill yields.")
    set_macro(b)
    banks.append(b)

    # ---------------- BoC
    b = base("boc", "Bank of Canada", "Canada", "CAD", "CA", "CAN")
    vc = safe("BoC Valet", valet, ["V39079", "AVG.INTWO", "BD.CDN.2YR.DQ.YLD", "V80691344", "V80691345", "V80691346"])
    r0 = None
    if vc:
        set_policy(b, vc[0]["V39079"], "Bank of Canada Valet (target for the overnight rate, V39079)", vc[1], label="overnight rate target")
        d, r0 = last_obs(vc[0]["AVG.INTWO"])
        b["market"]["overnight"] = val(r0, d, "CORRA, Bank of Canada", vc[1])
        for tn, k in (("3m", "V80691344"), ("6m", "V80691345"), ("1y", "V80691346"), ("2y", "BD.CDN.2YR.DQ.YLD")):
            d, y = last_obs(vc[0][k])
            add_tenor(b, tn, y, d, "Bank of Canada (T-bill market yields weekly; 2y benchmark daily)", vc[1], r0)
        b["history"]["market"] = {"label": "2y GoC benchmark yield", "points": thin(vc[0]["BD.CDN.2YR.DQ.YLD"])}
    b["market"]["method"] = "proxy"
    set_meet(b)
    b["market"]["next_note"] = "Not computed: CORRA futures (CRA) are not available from a free primary source."
    b["market"]["notes"].append("Government of Canada T-bill/2y yields minus CORRA. T-bill yields are weekly observations.")
    set_macro(b)
    banks.append(b)

    # ---------------- RBA
    b = base("rba", "Reserve Bank of Australia", "Australia", "AUD", "AU", "AUS")
    f1 = safe("RBA F1", rba_table, "f1")
    r0 = None
    if f1:
        titles, data, url = f1
        def col(name):
            return next((i for i, t in enumerate(titles) if t.strip().lower() == name.lower()), None)
        ct, ion = col("Cash Rate Target"), col("Interbank Overnight Cash Rate")
        series = [(d, fnum(r[ct]) if ct < len(r) else None) for d, r in data] if ct is not None else []
        set_policy(b, series, "RBA statistical table F1 (cash rate target, daily)", "https://www.rba.gov.au/statistics/tables/#interest-rates", label="cash rate target")
        if ion is not None:
            d, r0 = last_obs([(d, fnum(r[ion]) if ion < len(r) else None) for d, r in data])
            b["market"]["overnight"] = val(r0, d, "Interbank overnight cash rate, RBA F1", url)
        for tn in ("1", "3", "6"):
            i = next((k for k, t in enumerate(titles) if t.strip().lower() == f"{tn}-month ois"), None)
            if i is not None:
                d, y = last_obs([(d, fnum(r[i]) if i < len(r) else None) for d, r in data])
                if y is not None and d >= (TODAY - dt.timedelta(days=14)).isoformat():
                    add_tenor(b, f"{tn}m OIS", y, d, "RBA F1 (OIS rate; source FENICS)", url, r0)
                else:
                    b["market"]["notes"].append(f"RBA F1 {tn}-month OIS: no recent value (last {d or 'none'}); not used.")
        
    else:
        bis = safe("BIS AU", bis_policy, "AU")
        if bis: set_policy(b, bis[0], "BIS central bank policy rates", BIS_URL, label="cash rate target")
    f2 = safe("RBA F2", rba_table, "f2")
    if f2:
        titles, data, url = f2
        i = next((k for k, t in enumerate(titles) if "2 year" in t.lower()), None)
        if i is not None:
            s = [(d, fnum(r[i]) if i < len(r) else None) for d, r in data]
            d, y = last_obs(s)
            add_tenor(b, "2y", y, d, "RBA F2 (Australian Government 2-year bond)", url, r0)
            b["history"]["market"] = {"label": "2y ACGB yield", "points": thin([x for x in s if x[0] >= HIST_START])}
    set_meet(b)
    ax = safe("ASX RBA tracker", asx_rba)
    if ax:
        j, url = ax
        day = j["days"][0] if j.get("days") else None
        if day:
            p = day["Prob_Change"] / 100.0
            chg = j["Ftre_Cash_Rate_Change"]
            b["market"]["next_bp"] = round(p * chg * 100, 1)
            b["market"]["prob"] = {"p_change": day["Prob_Change"], "p_no_change": day["Prob_No_Change"], "to_rate": j["Ftre_Cash_Rate"],
                                   "change_bp": round(chg * 100), "as_of": day["Stlmnt_Dt"], "source": "ASX RBA Rate Tracker (30-day interbank cash rate futures)", "url": url}
            b["market"]["next_note"] = f"ASX: {day['Prob_Change']}% probability of a move to {j['Ftre_Cash_Rate']:.2f}% at the next meeting (settlement {day['Stlmnt_Dt']}). Expected change = probability x size."
    b["market"]["method"] = "true" if ax else "proxy"
    b["market"]["m12_note"] = "Not computed: no free 12-month OIS/futures strip. 2y bond spread shown as a proxy."
    b["market"]["notes"].append("Next-meeting figure is true market-implied (ASX 30-day interbank cash rate futures, ASX's own published probability). The 2y bond spread is a proxy for the 12-month view.")
    set_macro(b)
    banks.append(b)

    # ---------------- SNB
    b = base("snb", "Swiss National Bank", "Switzerland", "CHF", "CH", "CHE")
    sc = safe("SNB snbgwdzid", snb_cube, "snbgwdzid")
    if sc:
        set_policy(b, sorted(sc[0].get("LZ", [])), "SNB data portal (SNB policy rate)", sc[1], label="SNB policy rate")
        d, r0 = last_obs(sorted(sc[0].get("SARON", [])))
        b["market"]["overnight"] = val(r0, d, "SARON (SIX), via SNB data portal", sc[1])
    else:
        bis = safe("BIS CH", bis_policy, "CH")
        if bis: set_policy(b, bis[0], "BIS central bank policy rates", BIS_URL, label="SNB policy rate")
    set_meet(b)
    b["market"]["method"] = "none"
    b["market"]["next_note"] = "Unknown: no free primary source for SARON futures/OIS."
    b["market"]["m12_note"] = "Unknown: the SNB stopped publishing short Confederation bond yields (cube rendoblid) in Jul/Aug 2025; only the 10y spot is published."
    pc = safe("SNB CPI", snb_cube, "plkopr")
    cpi = None
    if pc and pc[0].get("VVP"):
        d, v = last_obs(sorted(pc[0]["VVP"]))
        cpi = val(round(v, 2), d, "Swiss CPI % y/y (FSO), via SNB data portal", pc[1])
    set_macro(b, cpi=cpi)
    banks.append(b)

    # ---------------- RBNZ
    b = base("rbnz", "Reserve Bank of New Zealand", "New Zealand", "NZD", "NZ", "NZL")
    bis = safe("BIS NZ", bis_policy, "NZ")
    if bis:
        set_policy(b, bis[0], "BIS central bank policy rates (OCR)", BIS_URL, label="Official Cash Rate")
    set_meet(b)
    b["market"]["method"] = "none"
    b["market"]["next_note"] = "Unknown: RBNZ data files refuse automated requests (HTTP 403); not bypassed."
    b["market"]["m12_note"] = "Unknown: no other free primary source for NZ bank-bill/OIS/2y rates."
    set_macro(b)
    banks.append(b)

    # ----- finishing: 12m proxies, lean, BIS cross-check
    for b in banks:
        m = b["market"]
        if m["m12_bp"] is None and m["method"] in ("proxy", "true") and b["id"] != "pboc":
            pick = next((t for t in m["tenors"] if t["tenor"].startswith(("1y", "364d")) and t["spread_bp"] is not None), None)
            if not pick:
                pick = next((t for t in m["tenors"] if t["tenor"].startswith("2y") and t["spread_bp"] is not None), None)
            if pick:
                m["m12_bp"] = pick["spread_bp"]
                m["m12_proxy"] = True
                m["m12_note"] = (m["m12_note"] + " " if m["m12_note"] else "") + f"Proxy: {pick['tenor']} yield minus overnight rate (average over the tenor, includes term premium)."
        lean_bp = m["m12_bp"]
        is_proxy = bool(m.get("m12_proxy")) or m["method"] == "proxy"
        if m["method"] == "none" or lean_bp is None:
            m["lean"], m["lean_kind"], m["lean_basis"] = "Unknown", "none", ""
        elif is_proxy:
            m["lean_kind"] = "proxy"
            m["lean_basis"] = f"Proxy lean (includes term premium); shown only if |spread| >= {PROXY_THRESH_BP} bp"
            m["lean"] = ("Proxy lean: Hikes" if lean_bp >= PROXY_THRESH_BP else
                         "Proxy lean: Cuts" if lean_bp <= -PROXY_THRESH_BP else "No clear signal")
        else:
            m["lean_kind"] = "implied"
            m["lean_basis"] = "12m OIS forward; |move| >= 15 bp"
            m["lean"] = lean_from(lean_bp)
        # staleness flag: market data older than the latest policy change
        lcd = ((b["policy"] or {}).get("last_change") or {}).get("date")
        stale = [t for t in m["tenors"] if lcd and t.get("as_of") and t["as_of"] < lcd]
        if stale and m["method"] != "none":
            m["flag"] = (f"Market yields are dated {fmt_d(stale[0]['as_of'])}, before the latest policy change on {fmt_d(lcd)}. "
                         "The spread vs the new rate is not reliable until yields update.")
        b.pop("oecd", None)
    return banks


# ----------------------------------------------------------------- snapshots & scoring
def snapshot(banks):
    snap = {"date": TODAY.isoformat(), "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "banks": {}}
    for b in banks:
        p, m = b["policy"] or {}, b["market"]
        snap["banks"][b["id"]] = {"policy": p.get("value"), "policy_asof": p.get("as_of"),
                                  "next_meeting": (b["meetings"]["next"] or [None])[0],
                                  "method": m["method"], "next_bp": m["next_bp"], "m12_bp": m["m12_bp"], "lean": m["lean"]}
    path = os.path.join(DATA, "snapshots", f"{TODAY.isoformat()}.json")
    json.dump(snap, open(path, "w"), indent=1)
    return snap


def score(banks):
    snaps = []
    sd = os.path.join(DATA, "snapshots")
    for f in sorted(os.listdir(sd)):
        if f.endswith(".json"):
            snaps.append(json.load(open(os.path.join(sd, f))))
    meetings = json.load(open(os.path.join(CFG, "meetings.json")))
    prev = {}
    pf = os.path.join(DATA, "scores.json")
    if os.path.exists(pf):
        for r in json.load(open(pf)).get("records", []):
            prev[(r["bank"], r["meeting"])] = r
    recs = dict(prev)
    for b in banks:
        hist = [(d, v) for d, v in b["history"]["policy"]]
        if not hist:
            continue
        past = sorted(set([s["banks"].get(b["id"], {}).get("next_meeting") for s in snaps]) - {None})
        for md in past:
            if (b["id"], md) in recs or md >= TODAY.isoformat():
                continue
            mdd = dt.date.fromisoformat(md)
            if dt.date.fromisoformat(hist[-1][0]) < mdd + dt.timedelta(days=2):
                continue  # rate series not yet past the decision
            before = [v for d, v in hist if d < md]
            after = [v for d, v in hist if dt.date.fromisoformat(d) >= mdd + dt.timedelta(days=1)]
            if not before or not after:
                continue
            actual = round((after[0] - before[-1]) * 100)
            pre = [s for s in snaps if s["date"] < md and s["banks"].get(b["id"], {}).get("next_meeting") == md]
            if not pre:
                continue
            s = pre[-1]["banks"][b["id"]]
            implied = s.get("next_bp")
            recs[(b["id"], md)] = {"bank": b["id"], "meeting": md, "snapshot_date": pre[-1]["date"], "method": s.get("method"),
                                   "implied_next_bp": implied, "lean_before": s.get("lean"), "actual_bp": actual,
                                   "error_bp": (round(actual - implied, 1) if implied is not None else None),
                                   "direction_hit": (None if implied is None else (actual > 0) == (implied > 12.5) if actual != 0 else abs(implied) < 12.5)}
    out = {"updated": TODAY.isoformat(), "records": sorted(recs.values(), key=lambda r: (r["meeting"], r["bank"])),
           "first_snapshot": snaps[0]["date"] if snaps else None, "snapshots": len(snaps)}
    json.dump(out, open(pf, "w"), indent=1)
    return out


def main():
    os.makedirs(os.path.join(DATA, "snapshots"), exist_ok=True)
    os.makedirs(os.path.join(DATA, "history"), exist_ok=True)
    banks = build()
    snapshot(banks)
    sc = score(banks)
    for b in banks:
        json.dump({"id": b["id"], "policy": b["history"]["policy"], "market": b["history"]["market"]},
                  open(os.path.join(DATA, "history", f"{b['id']}.json"), "w"), separators=(",", ":"))
        b["history"] = {"file": f"data/history/{b['id']}.json"}
    latest = {"generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "banks": banks,
              "scores_summary": {"records": len(sc["records"]), "snapshots": sc["snapshots"], "first_snapshot": sc["first_snapshot"]},
              "warnings": [l for l in LOG if l.startswith("[warn]")]}
    json.dump(latest, open(os.path.join(DATA, "latest.json"), "w"), indent=1)
    ok = sum(1 for b in banks if b["policy"] and b["policy"]["value"] is not None)
    log(f"done: {ok}/10 policy rates, {len(latest['warnings'])} warnings")
    if ok < 6:
        sys.exit("too many sources failed; not publishing")


if __name__ == "__main__":
    main()
