"""网页监控面板（只读）。

给这套网关补一块"能点开看"的东西：浏览器打开就是现场大屏，
点位值、趋势、质量位、报警、缓冲待传都在一页里。

三个刻意的设计：
1. 只读打开数据库（file:...?mode=ro），不抢采集进程的写锁——
   面板是用来"看"的，不该影响采集与上云。
2. 单文件、零依赖（只用标准库 http.server + sqlite3），不引入前端构建。
   46 个点位的趋势用一个 /api/status 一次取回，2 秒刷一次不心疼。
3. 提供 --once：不开服务器，直接把渲染好的 HTML 打出来，
   方便出静态快照（写文档、贴周报）而不用装浏览器。

用法：
    python -m gateway.web --db smart_site.db --port 8080
    python -m gateway.web --db smart_site.db --once > docs/panel.html
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

TITLE = "智慧工地 · 环境与塔机监测"
SUB = "网关看板 · 只读"

# ── 数据层：只读 ────────────────────────────────────────────

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS snapshot (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS history  (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, key TEXT NOT NULL, value REAL NOT NULL);
CREATE TABLE IF NOT EXISTS alarm_log(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS spool    (id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT NOT NULL, payload TEXT NOT NULL,
                                     retain INTEGER DEFAULT 0, created REAL NOT NULL, tries INTEGER DEFAULT 0);
"""


def _ro_uri(path: str | Path) -> str:
    p = Path(path).resolve().as_posix()
    return f"file:{p}?mode=ro"


class Reader:
    """对 Store 写入的库做只读查询，接口与 Store 的读方法对齐。"""

    def __init__(self, db: str | Path):
        self.db = str(db)
        self.uri = _ro_uri(self.db)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.uri, uri=True, timeout=2.0)
        c.row_factory = sqlite3.Row
        return c

    def exists(self) -> bool:
        return Path(self.db).exists()

    def latest(self) -> dict | None:
        if not self.exists():
            return None
        with self._conn() as c:
            row = c.execute("SELECT payload FROM snapshot ORDER BY id DESC LIMIT 1").fetchone()
        return json.loads(row["payload"]) if row else None

    def series(self, points: int = 60) -> dict[str, list[list[float]]]:
        """每个点位最近 N 条，一次查询取回（窗口函数，SQLite ≥ 3.25）。"""
        if not self.exists():
            return {}
        with self._conn() as c:
            rows = c.execute(
                """SELECT key, ts, value FROM (
                       SELECT key, ts, value,
                              ROW_NUMBER() OVER (PARTITION BY key ORDER BY id DESC) rn
                       FROM history) WHERE rn <= ? ORDER BY ts""",
                (points,)).fetchall()
        out: dict[str, list[list[float]]] = {}
        for r in rows:
            out.setdefault(r["key"], []).append([round(r["ts"], 2), r["value"]])
        return out

    def alarms(self, limit: int = 30) -> list[dict]:
        if not self.exists():
            return []
        with self._conn() as c:
            rows = c.execute(
                "SELECT ts, text FROM alarm_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"ts": round(r["ts"], 1), "text": r["text"]} for r in rows]

    def counters(self) -> dict:
        if not self.exists():
            return {"snapshots": 0, "samples": 0, "spool": 0}
        with self._conn() as c:
            return {
                "snapshots": c.execute("SELECT COUNT(*) FROM snapshot").fetchone()[0],
                "samples": c.execute("SELECT COUNT(*) FROM history").fetchone()[0],
                "spool": c.execute("SELECT COUNT(*) FROM spool").fetchone()[0],
            }

    def status(self, points: int = 60) -> dict:
        snap = self.latest()
        now = time.time()
        return {
            "ok": snap is not None,
            "db": Path(self.db).name,
            "ts": now,
            "age": round(now - snap["ts"], 1) if snap else None,
            "snapshot": snap,
            "series": self.series(points),
            "alarms": self.alarms(),
            "counters": self.counters(),
        }


# ── 页面 ────────────────────────────────────────────────────

HTML = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#0d1117;--panel:#151b23;--line:#242c37;--fg:#e6edf3;--dim:#8b949e;
      --ok:#3fb950;--warn:#d29922;--bad:#f85149;--accent:#58a6ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
     font:14px/1.5 "Microsoft YaHei","PingFang SC",system-ui,sans-serif}
header{display:flex;align-items:baseline;gap:12px;padding:16px 20px;
       border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:2}
h1{font-size:17px;margin:0;letter-spacing:.5px}
header .sub{color:var(--dim);font-size:12px}
header .right{margin-left:auto;color:var(--dim);font-size:12px;text-align:right}
.dot{display:inline-block;width:7px;height:7px;border-radius:50%;margin-right:6px;vertical-align:1px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;padding:16px 20px 4px}
.kpi{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px 14px}
.kpi .n{font-size:24px;font-weight:600;letter-spacing:.5px}
.kpi .l{color:var(--dim);font-size:12px;margin-top:2px}
main{display:grid;grid-template-columns:1fr 340px;gap:16px;padding:14px 20px 28px}
@media(max-width:900px){main{grid-template-columns:1fr}.kpis{grid-template-columns:repeat(2,1fr)}}
section{background:var(--panel);border:1px solid var(--line);border-radius:8px;overflow:hidden}
section h2{font-size:13px;margin:0;padding:10px 14px;border-bottom:1px solid var(--line);
           color:var(--dim);font-weight:600;letter-spacing:.5px}
table{width:100%;border-collapse:collapse}
th,td{text-align:left;padding:7px 14px;border-bottom:1px solid #1c232c;font-size:13px;white-space:nowrap}
th{color:var(--dim);font-weight:500;font-size:12px}
tr:last-child td{border-bottom:none}
td.v{font-variant-numeric:tabular-nums;font-weight:600}
td.u{color:var(--dim);font-size:12px}
td.sp{padding:2px 8px}
svg{display:block}
.q{font-size:11px;padding:1px 6px;border-radius:10px;border:1px solid}
.q.good{color:var(--ok);border-color:#1f6f33;background:#0f2a17}
.q.bad{color:var(--bad);border-color:#7b2a26;background:#2b1210}
.area{color:var(--dim);font-size:12px}
aside{display:flex;flex-direction:column;gap:16px}
.list{padding:8px 14px;max-height:280px;overflow:auto}
.list div{padding:6px 0;border-bottom:1px dashed #1c232c;font-size:12.5px}
.list div:last-child{border:none}
.list .t{color:var(--dim);font-size:11px;margin-right:8px;font-variant-numeric:tabular-nums}
.empty{color:var(--dim);font-size:12.5px;padding:8px 14px}
.flash{animation:fl .9s ease-out}
@keyframes fl{from{background:#16281a}to{background:transparent}}
</style></head><body>
<header>
  <h1>__TITLE__</h1><span class="sub">__SUB__</span>
  <div class="right"><span id="state"><span class="dot" style="background:var(--dim)"></span>连接中</span>
    <div id="meta">—</div></div>
</header>
<div class="kpis">
  <div class="kpi"><div class="n" id="k-total">—</div><div class="l">点位数</div></div>
  <div class="kpi"><div class="n" id="k-valid">—</div><div class="l">有效点位 / 采集周期</div></div>
  <div class="kpi"><div class="n" id="k-spool">—</div><div class="l">缓冲待上传（条）</div></div>
  <div class="kpi"><div class="n" id="k-alarm">—</div><div class="l">当前报警</div></div>
</div>
<main>
  <section><h2>点位实时值</h2><table><thead><tr>
    <th>位号</th><th>点位</th><th>分区</th><th>值</th><th>单位</th><th>趋势</th><th>质量</th>
  </tr></thead><tbody id="rows"><tr><td colspan="7" class="empty">等待数据…</td></tr></tbody></table></section>
  <aside>
    <section><h2>报警</h2><div class="list" id="alarms"><div class="empty">暂无</div></div></section>
    <section><h2>联锁 / 输出</h2><div class="list" id="interlocks"><div class="empty">暂无</div></div></section>
    <section><h2>网关</h2><div class="list" id="gw"><div class="empty">暂无</div></div></section>
  </aside>
</main>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fmt = v => v == null ? "—" : (Math.abs(v) >= 100 ? v.toFixed(0) : (Math.abs(v) >= 10 ? v.toFixed(1) : v.toFixed(2)));

function spark(data, w, h, bad){
  if (!data || data.length < 2) return '<svg width="'+w+'" height="'+h+'"></svg>';
  const vs = data.map(d => d[1]);
  const lo = Math.min(...vs), hi = Math.max(...vs), span = (hi - lo) || 1;
  const pts = vs.map((v,i) => [(i/(vs.length-1))*(w-2)+1, h-3 - (v-lo)/span*(h-6)]);
  const d = pts.map((p,i) => (i?"L":"M")+p[0].toFixed(1)+" "+p[1].toFixed(1)).join(" ");
  const c = bad ? "var(--bad)" : "var(--accent)";
  return '<svg width="'+w+'" height="'+h+'"><path d="'+d+'" fill="none" stroke="'+c+'" stroke-width="1.4" stroke-linejoin="round"/>'+
         '<circle cx="'+pts[pts.length-1][0].toFixed(1)+'" cy="'+pts[pts.length-1][1].toFixed(1)+'" r="2" fill="'+c+'"/></svg>';
}

let first = true, bootUsed = false;
const BOOT = window.__BOOT__ || null;
async function tick(){
  try {
    let s;
    if (BOOT && !bootUsed) { s = BOOT; bootUsed = true; }
    else { const r = await fetch("api/status", {cache:"no-store"}); s = await r.json(); }
    if (!s.ok) { $("state").innerHTML = '<span class="dot" style="background:var(--warn)"></span>库为空，等采集写入'; return; }
    const snap = s.snapshot, pts = snap.points || {};
    const keys = Object.keys(pts);
    $("state").innerHTML = '<span class="dot" style="background:var(--ok)"></span>在线';
    $("meta").innerHTML = "数据延迟 " + s.age + " s · " + s.counters.samples + " 条历史 · " + s.db;
    const valid = keys.filter(k => pts[k].valid).length;
    $("k-total").textContent = keys.length;
    $("k-valid").textContent = valid + " / " + keys.length;
    $("k-spool").textContent = s.counters.spool;
    $("k-alarm").textContent = (snap.alarms || []).length;

    $("rows").innerHTML = keys.map(k => {
      const p = pts[k], hist = s.series[k] || [];
      const q = p.valid ? '<span class="q good">good</span>' : '<span class="q bad">bad</span>';
      return "<tr><td>" + esc(p.slave) + "</td><td>" + esc(p.name) + "</td>" +
             '<td class="area">' + esc(p.area) + "</td>" +
             '<td class="v">' + fmt(p.filtered) + '</td><td class="u">' + esc(p.unit_str) + "</td>" +
             '<td class="sp">' + spark(hist, 84, 20, !p.valid) + "</td><td>" + q + "</td></tr>";
    }).join("") || '<tr><td colspan="7" class="empty">暂无点位</td></tr>';
    if (first) { $("rows").classList.add("flash"); first = false; }

    const al = s.alarms || [];
    $("alarms").innerHTML = al.length
      ? al.map(a => '<div><span class="t">' + new Date(a.ts*1000).toLocaleTimeString("zh-CN") + "</span>" + esc(a.text) + "</div>").join("")
      : '<div class="empty">无</div>';

    const il = (snap.interlocks || []).map(x => "<div>⛔ " + esc(x) + "</div>");
    const outs = Object.entries(snap.outputs || {}).map(([k,v]) => "<div>" + (v? "● ":"○ ") + esc(k) + "</div>");
    $("interlocks").innerHTML = (il.concat(outs).join("") || '<div class="empty">无</div>');

    const st = snap.stats || {};
    $("gw").innerHTML = Object.keys(st).length
      ? Object.entries(st).map(([k,v]) => "<div><span class=\"t\">" + esc(k) + "</span>" + esc(typeof v === "number" ? +v.toFixed(2) : v) + "</div>").join("")
      : '<div class="empty">无</div>';
  } catch (e) {
    $("state").innerHTML = '<span class="dot" style="background:var(--bad)"></span>连接失败';
  }
}
tick(); if (!BOOT) setInterval(tick, 2000);
</script></body></html>
"""


def render(db: str, points: int = 60) -> str:
    """不开服务器时的静态快照：数据直接内联进页面。"""
    data = Reader(db).status(points)
    boot = f"<script>window.__BOOT__={json.dumps(data, ensure_ascii=False)};</script>"
    html = HTML.replace("__TITLE__", TITLE).replace("__SUB__", SUB)
    return html.replace("</head>", boot + "</head>")


# ── HTTP ────────────────────────────────────────────────────

_DB = ["smart_site.db"]


class Handler(BaseHTTPRequestHandler):
    server_version = "smart-site-panel/1.0"

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def log_message(self, fmt: str, *args) -> None:      # 面板的日志保持一行一条
        sys.stderr.write("[panel] %s %s\n" % (self.address_string(), fmt % args))

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        u = urlparse(self.path)
        q = parse_qs(u.query)
        rd = Reader(_DB[0])
        if u.path in ("/", "/index.html"):
            html = HTML.replace("__TITLE__", TITLE).replace("__SUB__", SUB)
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        elif u.path == "/api/status":
            self._json(rd.status(int(q.get("points", ["60"])[0])))
        elif u.path == "/api/health":
            c = rd.counters()
            snap = rd.latest()
            self._json({"ok": bool(snap), "db": Path(_DB[0]).name,
                        "age": round(time.time() - snap["ts"], 1) if snap else None, **c})
        elif u.path == "/api/snapshot":
            self._json(rd.latest() or {"ok": False, "error": "库为空：先跑一次采集"})
        elif u.path == "/api/series":
            self._json({"series": rd.series(int(q.get("points", ["60"])[0]))})
        elif u.path == "/api/alarms":
            self._json({"alarms": rd.alarms(int(q.get("limit", ["30"])[0]))})
        else:
            self._json({"ok": False, "error": "not found"}, 404)


def serve(db: str, host: str = "127.0.0.1", port: int = 8080) -> None:
    _DB[0] = db
    if not Path(db).exists():
        sys.stderr.write(f"[panel] 警告：{db} 不存在，页面会显示“等待数据”\n")
    srv = ThreadingHTTPServer((host, port), Handler)
    sys.stderr.write(f"[panel] http://{host}:{port}  ← 浏览器打开；Ctrl-C 停止\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gateway.web", description="智慧工地网关网页看板（只读）")
    ap.add_argument("--db", default="smart_site.db", help="Store 写出的数据库文件")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--once", action="store_true", help="不开服务器，直接输出渲染好的 HTML")
    a = ap.parse_args(argv)
    _DB[0] = a.db
    if a.once:
        sys.stdout.buffer.write(render(a.db).encode("utf-8"))
        return 0
    serve(a.db, a.host, a.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())