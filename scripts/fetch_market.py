"""
抓證交所／櫃買中心的盤後資料，存成網頁讀的 data/*.json。

  python scripts/fetch_market.py            # 今天與前一個交易日，缺的或上櫃還沒到的才抓
  python scripts/fetch_market.py --date 20261201

輸出：
  data/inst/YYYYMMDD.json     三大法人：買賣金額（元）＋個股買賣超（張）
  data/margin/YYYYMMDD.json   融資融券：餘額（張、仟元）＋個股增減（張）
  data/futures/YYYYMMDD.json  期貨三大法人：台指期、小台、微台的交易與未平倉淨口數
  data/disposal.json          目前處置中／即將處置、最近的注意股（上市＋上櫃），每次執行都更新
  data/inst_hist.json         近 60 個交易日的三大法人買賣金額（上市＋上櫃）與加權指數收盤，畫歷史走勢用
  data/calendar.json          未來約 45 天的除權息（上市＋上櫃）與法說會（公開資訊觀測站），每 6 小時最多更新一次
  data/stocks.json            上市櫃股票與 ETF 的代號→名稱（取自最新的法人檔），給 Worker 比對 PTT 留言用
  data/latest.json            {"inst": "YYYYMMDD", "margin": "YYYYMMDD", "futures": "YYYYMMDD"}

只用標準函式庫，GitHub Actions 與本機都能直接跑。證交所抓太兇會擋 IP，
所以每次請求間隔幾秒，已經抓齊的日期完全不碰網路。
"""
import argparse
import json
import re
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "data"
TPE = timezone(timedelta(hours=8))
KEEP_DAYS = 90
GAP = 3.0                     # 每次請求之間的秒數
UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
_last = 0.0


class Blocked(RuntimeError):
    pass


def get_json(base, params, who):
    global _last
    wait = GAP - (time.time() - _last)
    if wait > 0:
        time.sleep(wait)
    url = base + "?" + urllib.parse.urlencode({**params, "response": "json"})
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=40) as r:
            body = r.read()
    except Exception as e:
        raise Blocked(f"{who}連不上：{e}") from e
    finally:
        _last = time.time()
    try:
        return json.loads(body.decode("utf-8"))
    except ValueError as e:
        raise Blocked(f"{who}回應不是資料（可能擋了這個來源）") from e


def twse(path, **p):
    return get_json("https://www.twse.com.tw/rwd/zh/" + path, p, "證交所")


def tpex(path, **p):
    return get_json("https://www.tpex.org.tw/www/zh-tw/" + path, p, "櫃買中心")


def num(v):
    try:
        f = float(str(v).replace(",", "").strip())
    except ValueError:
        return None
    return int(f) if f.is_integer() else f


def lots(v):
    n = num(v)
    return 0 if n is None else round(n / 1000)


def slash(d):
    return f"{d[:4]}/{d[4:6]}/{d[6:]}"


def roc_to_ymd(s):
    try:
        y, m, dd = str(s).split("/")
        return f"{int(y) + 1911}{m}{dd}"
    except ValueError:
        return None


def inst_sum(rows):
    out = {}
    for r in rows or []:
        name = "".join(str(r[0]).split()).replace("　", "")
        v = [num(r[1]), num(r[2]), num(r[3])]
        if name.startswith("外資及陸資(不含"):
            out["foreign"] = v
        elif name == "投信":
            out["trust"] = v
        elif "自行買賣" in name:
            out["dealerSelf"] = v
        elif "避險" in name:
            out["dealerHedge"] = v
        elif name == "合計" or "三大法人" in name:
            out["total"] = v
    return out


def fetch_inst(d, need_twse=True):
    twse_part = None
    if need_twse:
        bfi = twse("fund/BFI82U", type="day", dayDate=d)
        if bfi.get("stat") == "OK" and bfi.get("date") == d:
            t86 = twse("fund/T86", date=d, selectType="ALLBUT0999")
            if t86.get("stat") == "OK" and t86.get("date") == d:
                twse_part = {
                    "sum": inst_sum(bfi.get("data")),
                    # 外陸資(不含外資自營商) idx4、投信 idx10、自營商 idx11、三大法人 idx18；單位：張
                    "rows": [[r[0].strip(), r[1].strip(), lots(r[4]), lots(r[10]), lots(r[11]), lots(r[18])]
                             for r in t86.get("data", [])],
                }
    tpex_part = None
    try:
        s = tpex("insti/summary", type="Daily", date=slash(d))
        st = (s.get("tables") or [{}])[0]
        if s.get("date") == d and st.get("data"):
            t = tpex("insti/dailyTrade", type="Daily", sect="EW", date=slash(d))
            tt = (t.get("tables") or [{}])[0]
            if tt.get("data") and roc_to_ymd(tt.get("date")) == d:
                tpex_part = {
                    "sum": inst_sum([[r[0], r[1], r[2], r[3]] for r in st["data"]]),
                    # 外陸資(不含自營商) idx4、投信 idx13、自營商合計 idx22、三大法人 idx23
                    "rows": [[r[0].strip(), r[1].strip(), lots(r[4]), lots(r[13]), lots(r[22]), lots(r[23])]
                             for r in tt["data"]],
                }
    except Blocked as e:
        print("  上櫃略過：", e)
    return twse_part, tpex_part


def fetch_margin(d, need_twse=True):
    twse_part = None
    if need_twse:
        ms = twse("marginTrading/MI_MARGN", date=d, selectType="MS")
        rows = ((ms.get("tables") or [{}])[0]).get("data") or []
        if ms.get("stat") == "OK" and ms.get("date") == d and rows:
            al = twse("marginTrading/MI_MARGN", date=d, selectType="ALL")
            detail = next((t for t in al.get("tables", []) if (t.get("fields") or [""])[0] == "代號"), None)
            if detail and detail.get("data"):
                def row(label):
                    return next((r for r in rows if str(r[0]).startswith(label)), None)

                def pair(r):
                    return [num(r[4]), num(r[5])] if r else None
                twse_part = {
                    "sum": {"finLots": pair(row("融資(")), "shortLots": pair(row("融券(")), "finAmt": pair(row("融資金額"))},
                    # [代號, 名稱, 資餘額, 資增減, 券餘額, 券增減, 資使用率]；單位：張
                    "rows": [[r[0].strip(), r[1].strip(), num(r[6]), num(r[6]) - num(r[5]),
                              num(r[12]), num(r[12]) - num(r[11]), None] for r in detail["data"]],
                }
    tpex_part = None
    try:
        tp = tpex("margin/balance", date=slash(d))
        t = (tp.get("tables") or [{}])[0]
        if tp.get("date") == d and t.get("data"):
            s = t.get("summary") or []
            lots_row = next((r for r in s if str(r[1]).startswith("合計")), None)
            amt_row = next((r for r in s if str(r[1]).startswith("融資金")), None)
            tpex_part = {
                "sum": {
                    "finLots": [num(lots_row[2]), num(lots_row[6])] if lots_row else None,
                    "shortLots": [num(lots_row[10]), num(lots_row[14])] if lots_row else None,
                    "finAmt": [num(amt_row[2]), num(amt_row[6])] if amt_row else None,
                },
                "rows": [[r[0].strip(), r[1].strip(), num(r[6]), num(r[6]) - num(r[2]),
                          num(r[14]), num(r[14]) - num(r[10]), num(r[8])] for r in t["data"]],
            }
    except Blocked as e:
        print("  上櫃略過：", e)
    return twse_part, tpex_part


# ── 期貨三大法人（期交所） ──
FUT_NAMES = {"臺股期貨": "TX", "小型臺指期貨": "MTX", "微型臺指期貨": "TMF"}
FUT_WHO = {"自營商": "dealer", "投信": "trust", "外資及陸資": "foreign"}


def taifex_csv(start, end):
    global _last
    wait = GAP - (time.time() - _last)
    if wait > 0:
        time.sleep(wait)
    body = urllib.parse.urlencode({"queryStartDate": start, "queryEndDate": end, "commodityId": ""}).encode()
    try:
        req = urllib.request.Request("https://www.taifex.com.tw/cht/3/futContractsDateDown", data=body, headers=UA)
        with urllib.request.urlopen(req, timeout=40) as r:
            raw = r.read()
    except Exception as e:
        raise Blocked(f"期交所連不上：{e}") from e
    finally:
        _last = time.time()
    text = raw.decode("cp950", errors="replace")
    if not text.startswith("日期,"):
        return []
    return [line.split(",") for line in text.strip().splitlines()[1:]]


def ensure_futures(d):
    path = ROOT / "futures" / f"{d}.json"
    if path.exists():
        return True
    start = (datetime.strptime(d, "%Y%m%d") - timedelta(days=10)).strftime("%Y/%m/%d")
    rows = taifex_csv(start, slash(d))
    by_date = {}
    for r in rows:
        if len(r) < 15 or r[1] not in FUT_NAMES or r[2] not in FUT_WHO:
            continue
        day = r[0].replace("/", "")
        by_date.setdefault(day, {}).setdefault(FUT_NAMES[r[1]], {})[FUT_WHO[r[2]]] = {
            "trade": num(r[7]), "oi": num(r[13]), "oiAmt": num(r[14]), "long": num(r[9]), "short": num(r[11]),
        }
    if d not in by_date:
        print(f"  futures {d}：尚無資料")
        return False
    prev = max((x for x in by_date if x < d), default=None)
    items = {}
    for code, who in by_date[d].items():
        for k, v in who.items():
            v["oiPrev"] = (by_date.get(prev, {}).get(code, {}).get(k) or {}).get("oi")
        items[code] = who
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"ok": True, "kind": "futures", "date": d, "prev": prev, "at": int(time.time() * 1000), "items": items}
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"  futures {d}：已寫入（前一日 {prev}）")
    return True


# ── 處置股、注意股 ──
def is_stock(code):
    """一般股票（4 碼）與 ETF（00 開頭）。權證、可轉債不列。"""
    return bool(re.fullmatch(r"\d{4}", code) or re.fullmatch(r"00\d{2,4}[A-Z]?", code))


def roc_range(s):
    """'115/11/25～115/12/01' 或 '115/11/30~115/12/04' → ('20261125', '20261201')"""
    parts = re.split(r"[～~]", str(s))
    if len(parts) != 2:
        return None, None
    return roc_to_ymd(parts[0].strip()), roc_to_ymd(parts[1].strip())


def clean_name(n):
    return re.sub(r"\(.*?\)", "", str(n)).strip()


def update_disposal(today):
    t = today.strftime("%Y%m%d")
    since = (today - timedelta(days=21)).strftime("%Y%m%d")
    out = {"ok": True, "kind": "disposal", "at": int(time.time() * 1000), "date": t, "disposal": [], "notice": []}

    tw = twse("announcement/punish", startDate=since, endDate=t)
    for r in tw.get("data") or []:
        code = str(r[2]).strip()
        a, b = roc_range(r[6])
        if is_stock(code) and b and b >= t:
            out["disposal"].append({"code": code, "name": str(r[3]).strip(), "market": "上市", "announced": roc_to_ymd(r[1]),
                                    "start": a, "end": b, "level": str(r[7]).strip(), "reason": str(r[5]).strip()})
    tp = tpex("bulletin/disposal", startDate=slash(since), endDate=slash(t))
    for r in ((tp.get("tables") or [{}])[0].get("data") or []):
        code = str(r[2]).strip()
        a, b = roc_range(r[5])
        if is_stock(code) and b and b >= t:
            out["disposal"].append({"code": code, "name": clean_name(r[3]), "market": "上櫃", "announced": roc_to_ymd(r[1]),
                                    "start": a, "end": b, "level": str(r[7]).strip(), "reason": str(r[6]).strip()})

    # 注意股：今天的還沒公布就看最近一個交易日
    for d in weekdays_back(today, 3):
        notice = []
        nt = twse("announcement/notice", startDate=d, endDate=d)
        for r in nt.get("data") or []:
            code = str(r[1]).strip()
            if is_stock(code):
                notice.append({"code": code, "name": str(r[2]).strip(), "market": "上市", "count": num(r[3]),
                               "info": re.sub(r"<[^>]+>", "", str(r[4])).strip()[:160]})
        ta = tpex("bulletin/attention", startDate=slash(d), endDate=slash(d))
        for r in ((ta.get("tables") or [{}])[0].get("data") or []):
            code = str(r[1]).strip()
            if is_stock(code):
                notice.append({"code": code, "name": clean_name(r[2]), "market": "上櫃", "count": num(r[3]),
                               "info": re.sub(r"<[^>]+>", "", str(r[4])).strip()[:160]})
        if notice or d < t:
            out["notice"], out["noticeDate"] = notice, d
            break

    out["disposal"].sort(key=lambda x: (x["start"] or "", x["code"]))
    path = ROOT / "disposal.json"
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if {k: old.get(k) for k in ("disposal", "notice", "noticeDate")} == {k: out.get(k) for k in ("disposal", "notice", "noticeDate")}:
        print("  disposal：沒有變化")
        return
    ROOT.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"  disposal：處置 {len(out['disposal'])} 檔，注意 {len(out['notice'])} 檔（{out.get('noticeDate')}）")


# ── 三大法人歷史（近 60 個交易日） ──
HIST_DAYS = 60
HIST_BACKFILL_PER_RUN = 6        # 每次最多回補幾天，避免一次打太多被證交所擋
HIST_GAP = 6.0                   # 回補時請求間隔加長


def twii_closes():
    """Yahoo 加權指數日線 → {YYYYMMDD: 收盤}。失敗就回空的，不影響其他資料。"""
    try:
        req = urllib.request.Request("https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII?interval=1d&range=6mo", headers=UA)
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read().decode("utf-8"))["chart"]["result"][0]
        out = {}
        for ts, c in zip(res["timestamp"], res["indicators"]["quote"][0]["close"]):
            if c is not None:
                out[datetime.fromtimestamp(ts, TPE).strftime("%Y%m%d")] = round(c, 2)
        return out
    except Exception as e:
        print("  加權指數日線抓不到：", e)
        return {}


def update_inst_hist(today):
    global GAP
    path = ROOT / "inst_hist.json"
    h = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    days = h.get("days", {})            # YYYYMMDD → {"twse": sum, "tpex": sum|None}
    closed = set(h.get("closed", []))   # 查過、證交所說沒資料的日子（假日）

    # 先收已經存在的每日檔，不必上網
    for f in sorted((ROOT / "inst").glob("*.json")) if (ROOT / "inst").exists() else []:
        j = json.loads(f.read_text(encoding="utf-8"))
        if j.get("twse"):
            days[f.stem] = {"twse": j["twse"]["sum"], "tpex": (j.get("tpex") or {}).get("sum")}

    # 回補：從昨天往回找，湊滿 60 個交易日
    want = []
    count = sum(1 for x in days if x >= today.strftime("%Y%m%d"))
    for d in weekdays_back(today - timedelta(days=1), 95):
        if count >= HIST_DAYS:
            break
        if d in closed:
            continue
        if d not in days:
            want.append(d)
        count += 1
    old_gap, GAP = GAP, HIST_GAP
    try:
        for d in want[:HIST_BACKFILL_PER_RUN]:
            bfi = twse("fund/BFI82U", type="day", dayDate=d)
            if bfi.get("stat") != "OK" or bfi.get("date") != d:
                closed.add(d)
                continue
            entry = {"twse": inst_sum(bfi.get("data")), "tpex": None}
            try:
                t = tpex("insti/summary", type="Daily", date=slash(d))
                st = (t.get("tables") or [{}])[0]
                if t.get("date") == d and st.get("data"):
                    entry["tpex"] = inst_sum([[r[0], r[1], r[2], r[3]] for r in st["data"]])
            except Blocked as e:
                print("  上櫃歷史略過：", e)
            days[d] = entry
            print(f"  inst_hist 回補 {d}")
    finally:
        GAP = old_gap

    keep = sorted(days)[-HIST_DAYS:]
    idx = twii_closes()
    out = {
        "ok": True, "at": int(time.time() * 1000),
        "days": {d: days[d] for d in keep},
        "closed": sorted(x for x in closed if x >= (keep[0] if keep else "")),
        "twii": {d: idx[d] for d in keep if d in idx},
    }
    remaining = max(0, HIST_DAYS - len(keep))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"  inst_hist：{len(keep)} 天" + (f"（還差約 {remaining} 天，之後的排程會繼續回補）" if remaining else ""))


# ── 行事曆：除權息、法說會 ──
CAL_AHEAD = 45
CAL_REFRESH = 6 * 3600


def roc_cn(s):
    """'115年12月08日' 或 '115/12/08' → '20261208'"""
    m = re.match(r"\s*(\d{2,3})\D+(\d{1,2})\D+(\d{1,2})", str(s))
    return f"{int(m.group(1)) + 1911}{int(m.group(2)):02d}{int(m.group(3)):02d}" if m else None


def mops_conferences(typek, year, month):
    global _last
    wait = GAP - (time.time() - _last)
    if wait > 0:
        time.sleep(wait)
    body = urllib.parse.urlencode({"encodeURIComponent": 1, "step": 1, "firstin": 1, "off": 1,
                                   "TYPEK": typek, "year": str(year), "month": f"{month:02d}"}).encode()
    try:
        # 公開資訊觀測站（舊版）部分主機不接受 Python 預設的 TLS 加密套件，握手會失敗；
        # 只有這裡放寬安全等級。抓的是公開資料，不送任何個人資訊。
        ctx = ssl.create_default_context()
        ctx.set_ciphers("DEFAULT@SECLEVEL=1")
        ctx.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
        req = urllib.request.Request("https://mopsov.twse.com.tw/mops/web/ajax_t100sb02_1", data=body,
                                     headers={"User-Agent": UA["User-Agent"]})
        with urllib.request.urlopen(req, timeout=40, context=ctx) as r:
            html = r.read().decode("utf-8", errors="replace")
    except Exception as e:
        raise Blocked(f"公開資訊觀測站連不上：{e}") from e
    finally:
        _last = time.time()
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", html, re.S):
        cells = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>|&nbsp;", " ", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        if len(cells) >= 6 and re.fullmatch(r"\d{4}", cells[0]):
            out.append({"t": "conf", "d": roc_cn(cells[2]), "code": cells[0], "name": cells[1],
                        "mkt": "上市" if typek == "sii" else "上櫃", "time": cells[3][:10],
                        "place": cells[4][:60], "note": cells[5][:80]})
    return out


def update_calendar(today):
    path = ROOT / "calendar.json"
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        if time.time() * 1000 - old.get("at", 0) < CAL_REFRESH * 1000:
            print("  calendar：6 小時內更新過，略過")
            return
    lo = (today - timedelta(days=2)).strftime("%Y%m%d")
    hi = (today + timedelta(days=CAL_AHEAD)).strftime("%Y%m%d")
    events = []

    tw = twse("exRight/TWT48U")
    for r in tw.get("data") or []:
        cash = num(r[7])
        cash = round(cash, 4) if cash is not None else None
        events.append({"t": "ex", "d": roc_cn(r[0]), "code": str(r[1]).strip(), "name": str(r[2]).strip(), "mkt": "上市",
                       "kind": str(r[3]).strip(), "cash": cash, "stock": num(r[4]) or 0,
                       "note": "" if cash is not None else "金額待公告"})
    tp = tpex("bulletin/exDailyQ", startDate=slash(lo), endDate=slash(hi))
    for r in ((tp.get("tables") or [{}])[0].get("data") or []):
        events.append({"t": "ex", "d": roc_cn(r[0]), "code": str(r[1]).strip(), "name": str(r[2]).strip(), "mkt": "上櫃",
                       "kind": str(r[8]).strip().replace("除", ""), "cash": round(num(r[13]) or 0, 4),
                       "stock": round((num(r[14]) or 0) / 1000, 6), "note": ""})

    months = {(today.year - 1911, today.month)}
    nxt = (today.replace(day=1) + timedelta(days=32))
    months.add((nxt.year - 1911, nxt.month))
    for y, m in sorted(months):
        for typek in ("sii", "otc"):
            try:
                events += mops_conferences(typek, y, m)
            except Blocked as e:
                print("  法說會略過：", e)

    events = [e for e in events if e["d"] and lo <= e["d"] <= hi]
    events.sort(key=lambda e: (e["d"], e["t"], e["code"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"ok": True, "at": int(time.time() * 1000), "from": lo, "to": hi, "events": events},
                               ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"  calendar：除權息 {sum(e['t'] == 'ex' for e in events)} 筆，法說會 {sum(e['t'] == 'conf' for e in events)} 場")


FETCH = {"inst": fetch_inst, "margin": fetch_margin}


def ensure(kind, d):
    """抓齊就回傳 True。上市沒資料（休市或未公布）回傳 False。"""
    path = ROOT / kind / f"{d}.json"
    old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if old and old.get("twse") and old.get("tpex"):
        return True
    tw, tp = FETCH[kind](d, need_twse=not (old and old.get("twse")))
    tw = tw or (old or {}).get("twse")
    tp = tp or (old or {}).get("tpex")
    if not tw:
        print(f"  {kind} {d}：上市尚無資料")
        return False
    if old and old.get("twse") == tw and old.get("tpex") == tp:
        return bool(tp)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"ok": True, "kind": kind, "date": d, "at": int(time.time() * 1000), "twse": tw, "tpex": tp}
    path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"  {kind} {d}：已寫入（上市 {len(tw['rows'])} 檔，上櫃 {len(tp['rows']) if tp else '尚未公布'}）")
    return bool(tp)


def weekdays_back(today, n):
    out, d = [], today
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d -= timedelta(days=1)
    return out


def update_stocks():
    """從最新的法人檔整理代號→名稱，不需要額外連網。"""
    files = sorted((ROOT / "inst").glob("*.json")) if (ROOT / "inst").exists() else []
    if not files:
        return
    j = json.loads(files[-1].read_text(encoding="utf-8"))
    names = {}
    for part in ("twse", "tpex"):
        for r in ((j.get(part) or {}).get("rows") or []):
            if is_stock(r[0]) and r[1]:
                names[r[0]] = r[1]
    path = ROOT / "stocks.json"
    text = json.dumps(dict(sorted(names.items())), ensure_ascii=False, separators=(",", ":"))
    if not path.exists() or path.read_text(encoding="utf-8") != text:
        path.write_text(text, encoding="utf-8")
        print(f"  stocks：{len(names)} 檔")


def update_latest():
    latest = {}
    for kind in [*FETCH, "futures"]:
        files = sorted((ROOT / kind).glob("*.json")) if (ROOT / kind).exists() else []
        if files:
            latest[kind] = files[-1].stem
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / "latest.json").write_text(json.dumps(latest), encoding="utf-8")
    return latest


def prune(today):
    cut = (today - timedelta(days=KEEP_DAYS)).strftime("%Y%m%d")
    for kind in [*FETCH, "futures"]:
        for f in (ROOT / kind).glob("*.json") if (ROOT / kind).exists() else []:
            if f.stem < cut:
                f.unlink()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="YYYYMMDD；不給就處理今天與前一個交易日")
    ap.add_argument("--kind", choices=["inst", "margin", "futures", "disposal", "hist", "calendar", "all"], default="all")
    a = ap.parse_args()
    today = datetime.now(TPE).date()
    dates = [a.date] if a.date else weekdays_back(today, 2)
    kinds = [*FETCH, "futures", "disposal", "hist", "calendar"] if a.kind == "all" else [a.kind]
    failed = False
    for kind in kinds:
        if kind in ("disposal", "hist", "calendar"):
            try:
                {"disposal": update_disposal, "hist": update_inst_hist, "calendar": update_calendar}[kind](today)
            except Blocked as e:
                print(f"  {kind}：{e}")
                failed = True
            continue
        for d in dates:
            try:
                (ensure_futures(d) if kind == "futures" else ensure(kind, d))
            except Blocked as e:
                print(f"  {kind} {d}：{e}")
                failed = True
    prune(today)
    update_stocks()
    print("latest:", update_latest())
    # 被擋要讓排程顯示失敗，才看得出來；單純還沒公布不算失敗
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
