"""Runs on the selected host. Standard library only; reads files and Slurm."""
import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def command(args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=15).stdout


def load_status(spec):
    path = Path(spec["path"]).expanduser()
    with path.open() as f:
        data = json.loads(f.read(2_000_001))
    state = str(data.get("state", data.get("status", "unknown"))).lower()
    state = {"complete":"done", "completed":"done", "success":"done", "error":"failed",
             "downloading":"running", "pending":"queued"}.get(state, state)
    result = dict(state=state if state in {"running","done","queued","failed"} else "unknown",
                  source=str(path), reported=data.get("updated_beijing") or data.get("updated") or
                  data.get("time") or datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc).isoformat(),
                  stage=data.get("stage") or data.get("species") or "", evidence="程序状态文件")
    done = data.get("verified_files", data.get("completed"))
    total = data.get("total_files", data.get("total"))
    received, size = data.get("received_bytes"), data.get("total_bytes")
    if isinstance(received, int) and isinstance(size, int):
        result.update(bytes=received, size=size)
        if done is None:
            done, total = received, size
            result["unit"] = "字节"
    if isinstance(done,(int,float)) and isinstance(total,(int,float)) and 0 <= done <= total and total > 0:
        result.update(done=done,total=total)
    if isinstance(data.get("errors"),list):
        result["failures"] = len(data["errors"])
    if result["state"] == "running" and spec.get("pid_file"):
        try:
            pid = int((path.parent / spec["pid_file"]).read_text().strip())
            if pid <= 0:
                raise ValueError()
            os.kill(pid,0)
            if sys.platform.startswith("linux") and Path("/proc",str(pid),"cwd").resolve() != path.parent.resolve():
                raise ValueError()
            result["pid"] = pid
            result["evidence"] += " · 工作进程在线"
        except (OSError,ValueError):
            result.update(state="unknown", evidence="状态文件仍在运行态，工作进程未核实")
    return result


def slurm_state(raw):
    s = raw.split()[0].rstrip("+") if raw.strip() else ""
    if s in {"RUNNING","COMPLETING","STAGE_OUT","RESIZING"}: return "running"
    if s in {"PENDING","CONFIGURING","REQUEUED","SUSPENDED","REQUEUE_HOLD"}: return "queued"
    if s == "COMPLETED": return "done"
    if s in {"FAILED","CANCELLED","OUT_OF_MEMORY","NODE_FAIL","TIMEOUT","PREEMPTED","BOOT_FAIL","DEADLINE","REVOKED"}: return "failed"
    return "unknown"


def queue_rows(specs, tracked):
    metadata = {str(s["job"]):s for s in specs if "job" in s}
    rows = {}
    for line in command(["squeue","-r","-h","-u",os.environ["USER"],"-o","%i|%j|%T|%M|%R"]).splitlines():
        jid,name,raw,elapsed,reason = line.split("|",4)
        rows[jid] = dict(job=jid,name=name,state=slurm_state(raw),elapsed=elapsed,stage=reason,raw=raw,evidence="Slurm · squeue")
    missing = [j for j in set(tracked).union(metadata) - rows.keys() if re.fullmatch(r"[0-9]+(?:_[0-9]+)?", j)]
    if missing:
        lines = command(["sacct","-nXP","-j",",".join(missing),"-o","JobID,JobName%100,State%40,Elapsed,ExitCode"])
        for line in lines.splitlines():
            jid,name,raw,elapsed,code = line.split("|")[:5]
            if jid in missing:
                rows[jid] = dict(job=jid,name=name,state=slurm_state(raw),raw=raw,elapsed=elapsed,stage="退出码 "+code,evidence="Slurm · sacct")
    for jid in set(tracked).union(metadata) - rows.keys():
        rows[jid] = dict(job=jid,name=tracked.get(jid,jid),state="unknown",stage="未查到该作业的记账记录",evidence="Slurm")
    for jid,row in rows.items():
        spec = metadata.get(jid,{})
        row.update(spec, id="job-"+jid, source="Slurm #"+jid)
        if spec.get("log") and row["state"]=="running":
            try:
                with open(spec["log"],"rb") as f:
                    f.seek(max(0, os.fstat(f.fileno()).st_size-65536))
                    log = re.sub(r"\x1b\[[0-9;]*m","",f.read().decode(errors="replace"))
                hits = re.findall(r"new species clade\s+(\d+) of (\d+)",log,re.I)
                if hits:
                    i,n = map(int,hits[-1])
                    row.update(stage="新物种 clade 聚类",scope="聚类阶段位置",done=i,total=n,evidence="Slurm · OrthoFinder 日志")
            except OSError:
                row["evidence"] += " · 日志暂不可读"
        if spec.get("path") and row["state"] == "running":
            try:
                progress = load_status(spec)
                if "done" in progress:
                    for key in ("done", "total", "reported", "stage"):
                        if progress.get(key) is not None:
                            row[key] = progress[key]
                    row.pop("scope", None)
                    row.update(source=spec["path"], evidence="Slurm · 程序状态文件")
            except (OSError, ValueError, TypeError, AttributeError):
                row["evidence"] += " · 进度文件暂不可读"
    return list(rows.values())


def collect(config):
    rows = []
    if config["mode"]=="slurm":
        rows.extend(queue_rows(config["specs"],config["tracked"]))
    for spec in config["specs"]:
        if "job" in spec: continue
        try:
            rows.append({**spec, **load_status(spec)})
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            rows.append(dict(spec,state="unknown",problem="无法读取或解析状态文件"))
    if config["mode"] in {"local","ssh"}:
        rows.extend(discover_processes(rows))
    return rows


def discover_processes(rows):
    # Report top-level, recognizable compute tools, without exposing CLI arguments.
    import getpass
    tools = {"diamond","iqtree","iqtree2","iqtree3","orthofinder","samtools","bedtools",
             "minimap2","bwa","bowtie2","snakemake","nextflow","blastp","fasttree","rsync",
             "aria2c","rscript","cellranger","cellranger-atac","cellranger-arc"}
    raw = command(["ps","-U",getpass.getuser(),"-o","pid=,ppid=,etime=,comm="])
    tree, records = {}, {}
    for line in raw.splitlines():
        parts=line.strip().split(None,3)
        if len(parts)!=4: continue
        pid,parent,elapsed,exe=parts
        tree[int(pid)] = int(parent)
        if Path(exe).name.lower() in tools:
            records[int(pid)] = (Path(exe).name, elapsed)
    roots = {r["pid"] for r in rows if "pid" in r} | set(records)
    result=[]
    for pid,(name,elapsed) in records.items():
        ancestor=tree.get(pid)
        seen=set()
        while ancestor and ancestor not in roots and ancestor not in seen:
            seen.add(ancestor)
            ancestor=tree.get(ancestor)
        if ancestor in roots: continue
        result.append(dict(id="process-"+str(pid),name=name,pid=pid,state="running",elapsed=elapsed,
                           evidence="进程表 · 自动发现",source=f"PID {pid}",stage="运行中，程序未报告完成量"))
    return result
