"""Loopback dashboard. SSH probes run only while a viewer requests readings."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import os
import re
import sys
import tempfile
import subprocess
import threading
import time

from collect import collect, now
from inspector import MODEL, summarize

ROOT = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get("TASK_MONITOR_HOME", Path.home()/".config"/"codex-task-monitor")).expanduser()
CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
(CONFIG/"tasks.d").mkdir(exist_ok=True, mode=0o700)
CACHE = CONFIG / "last-readings.json"
PORT = int(os.environ.get("TASK_MONITOR_PORT", "8765"))
platform_file = CONFIG / "platforms.json"
PLATFORMS = json.loads(platform_file.read_text()) if platform_file.exists() else {
    "local": {"name": "本机", "type": "local"}
}
for key, item in PLATFORMS.items():
    if not re.fullmatch(r"[A-Za-z0-9_-]+", key) or key == "all":
        raise ValueError("Invalid platform ID")
    if item.get("type") not in {"local","ssh","slurm"} or not isinstance(item.get("name"), str):
        raise ValueError("Each platform needs a name and type: local, ssh or slurm")
    if item["type"] != "local" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", item.get("host","")):
        raise ValueError("Set host to an alias from your SSH config")
LOCK = threading.RLock()
CHANGED = threading.Condition(LOCK)
pool = ThreadPoolExecutor(max_workers=3)
busy = set()
recent = {}
try:
    snapshots = {k:v for k,v in json.loads(CACHE.read_text()).items() if k in PLATFORMS}
except (OSError, ValueError):
    snapshots = {}


def probe(platform, specs, tracked):
    host = PLATFORMS[platform]
    config = dict(mode=host["type"], specs=specs, tracked=tracked)
    if host["type"]=="local":
        return collect(config)
    code = (ROOT/"collect.py").read_text() + "\nprint(json.dumps(collect(" + repr(config) + ")))\n"
    args = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=7",
            "-o", "StrictHostKeyChecking=yes", host["host"], "bash -lc 'python3 -'"]
    result = subprocess.run(args,input=code,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=32)
    if result.returncode:
        reason = result.stderr.lower()
        if "permission denied" in reason: raise RuntimeError("SSH 身份验证失败")
        if "timed out" in reason or "unreachable" in reason: raise RuntimeError("服务器网络连接超时")
        if "resolve hostname" in reason: raise RuntimeError("服务器地址解析失败")
        raise RuntimeError("SSH 或远端采集命令失败")
    return json.loads(result.stdout.strip().splitlines()[-1])


def update(platform):
    with LOCK:
        previous = snapshots.get(platform,{})
    prior = {r["id"]:r for r in previous.get("rows",[])}
    try:
        specs = []
        for file in sorted((CONFIG/"tasks.d").glob("*.json")):
            record = json.loads(file.read_text())
            if record["platform"]==platform:
                specs.append(dict(record,id=file.stem))
        tracked = {r["job"]:r["name"] for r in prior.values() if r.get("job") and
                   r["state"] not in ("done","failed")}
        rows = probe(platform,specs,tracked)
        checked=now()
        ids={r["id"] for r in rows}
        for i,row in enumerate(rows):
            if row.get("problem") and row["id"] in prior:
                rows[i] = dict(prior[row["id"]],problem=row["problem"], stale=True)
            else:
                row.update(checked=checked,stale=bool(row.get("problem")))
        # Keep completed Slurm jobs observed by this monitor for one week.
        for rid,r in prior.items():
            if rid in ids or not r.get("job") or r["state"] not in ("done","failed"): continue
            age = time.time()-datetime.fromisoformat(r["checked"]).timestamp()
            if age<7*86400: rows.append(r)
        snapshot=dict(rows=rows,checked=checked,attempt=checked,error=None)
    except Exception as e:
        reason = str(e) if isinstance(e,RuntimeError) else ("采集超时" if isinstance(e,subprocess.TimeoutExpired) else "读取失败，请检查连接和任务登记")
        snapshot=dict(previous,attempt=now(),error=reason)
    with LOCK:
        snapshots[platform]=snapshot
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=CONFIG, delete=False) as tmp:
                json.dump(snapshots, tmp, ensure_ascii=False)
            os.replace(tmp.name, CACHE)
        finally:
            busy.discard(platform)
            CHANGED.notify_all()


def view(refresh):
    with LOCK:
        for platform in PLATFORMS:
            interval = 5 if refresh else 60
            if platform not in busy and time.monotonic()-recent.get(platform,-1000)>=interval:
                busy.add(platform)
                recent[platform]=time.monotonic()
                pool.submit(update,platform)
        return json.dumps(dict(names={k:v["name"] for k,v in PLATFORMS.items()}, platforms=snapshots, busy=sorted(busy)),ensure_ascii=False).encode()


def percent(row):
    if row.get("total",0)>0 and isinstance(row.get("done"),(int,float)):
        return round(row["done"]*100/row["total"],1)
    if row.get("state")=="done": return 100
    return None


def inspect_job(platform, ident):
    with CHANGED:
        if platform not in PLATFORMS: raise ValueError()
        def lookup():
            return next((r for r in snapshots.get(platform,{}).get("rows",[]) if r["id"]==ident),None)
        if not lookup(): raise ValueError()
        if platform not in busy:
            busy.add(platform)
            recent[platform]=time.monotonic()
            pool.submit(update,platform)
        if not CHANGED.wait_for(lambda:platform not in busy, timeout=38):
            raise RuntimeError("核实服务器进度超时")
        snap=snapshots[platform]
        if snap.get("error"): raise RuntimeError(snap["error"])
        row=lookup()
        if not row or row.get("stale"): raise RuntimeError("这项任务暂时缺少可核实的新读数")
        data={k:row[k] for k in ("name","state","stage","evidence","scope","raw") if k in row}
        data["percent"]=percent(row)
        stamp=row["checked"]
    return dict(summary=summarize(data),model=MODEL or "Codex",checked=stamp)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def do_POST(self):
        origin="http://"+self.headers.get("Host","")
        if (self.headers.get("Host") not in (f"127.0.0.1:{PORT}",f"localhost:{PORT}")
            or self.headers.get("Origin")!=origin or self.headers.get("Content-Type")!="application/json"):
            self.send_error(403)
            return
        if self.path!="/api/inspect":
            self.send_error(404)
            return
        try:
            n=int(self.headers.get("Content-Length","0"))
            if not 0<n<=4096: raise ValueError()
            data=json.loads(self.rfile.read(n))
            result=inspect_job(data["platform"],data["id"])
            code=200
        except (ValueError,TypeError,KeyError):
            result,code={"error":"任务记录无效或已结束"},400
        except (RuntimeError,OSError) as e:
            result,code={"error":str(e) if isinstance(e,RuntimeError) else "模型暂不可用"},503
        body=json.dumps(result,ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type","application/json")
        self.send_header("Cache-Control","no-store")
        self.send_header("Content-Length",str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.headers.get("Host") not in (f"127.0.0.1:{PORT}",f"localhost:{PORT}") or self.headers.get("Sec-Fetch-Site")=="cross-site":
            self.send_error(403)
            return
        if self.path=="/": data,kind=(ROOT/"index.html").read_bytes(),"text/html; charset=utf-8"
        elif self.path in ("/api/state","/api/state?refresh=1"): data,kind=view("?" in self.path),"application/json"
        elif self.path=="/health": data,kind=b"task-monitor-v1","text/plain"
        elif self.path=="/favicon.ico": self.send_response(204);self.end_headers();return
        else: self.send_error(404);return
        self.send_response(200)
        for k,v in {"Content-Type":kind,"Content-Length":str(len(data)),"Cache-Control":"no-store",
                    "X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"}.items():
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)


if __name__=="__main__":
    os.umask(0o077)
    owned = "--child" in sys.argv
    with ThreadingHTTPServer(("127.0.0.1", 0 if owned else PORT), Handler) as http:
        PORT = http.server_port
        if owned:
            def parent_disconnected():
                sys.stdin.buffer.read()
                http.shutdown()
            threading.Thread(target=parent_disconnected, daemon=True).start()
        print(f"http://127.0.0.1:{PORT}", flush=True)
        http.serve_forever()
