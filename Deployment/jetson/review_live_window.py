"""Capture one finalized local window, adapt/audit it, optionally run one local review."""
import argparse
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import urllib.error
import uuid
from window_adapter import adapt, ROOT

def write(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False)+"\n")

def publish(value):
    path=ROOT/"evidence/latest_review.json"
    temp=path.with_suffix(".tmp")
    write(temp,value)
    os.replace(temp,path)

def read_dashboard(opener):
    """Follow the LAN launcher's current bind address; retain loopback fallback."""
    hosts=[]
    host_file=ROOT/'runtime/dashboard_host.txt'
    if host_file.exists():
        address=ipaddress.IPv4Address(host_file.read_text().strip())
        if address.is_unspecified or not (address.is_private or address.is_loopback):
            raise ValueError('Expected a local LAN or loopback dashboard address')
        hosts.append(str(address))
    if '127.0.0.1' not in hosts:hosts.append('127.0.0.1')
    last_error=None
    for host in hosts:
        try:
            with opener.open('http://'+host+':8000/api/live',timeout=5) as response:
                return json.load(response)
        except urllib.error.URLError as error:
            last_error=error
    raise RuntimeError('Cannot reach the local dashboard: '+str(last_error))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--infer", action="store_true")
    p.add_argument("--allow-incomplete", action="store_true", help="Explicit missing-evidence research run")
    p.add_argument("--snapshot", type=Path)
    p.add_argument("--freshness-s", type=float, default=3.0)
    p.add_argument("--wait-s", type=float, default=20)
    args=p.parse_args()
    (ROOT/"runtime").mkdir(exist_ok=True)
    lock=(ROOT/"runtime/single_review.lock").open("w")
    try: fcntl.flock(lock, fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError: p.error("Another one-window review is already running")
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline=time.monotonic()+args.wait_s
    while True:
        if args.snapshot:
            data=json.loads(args.snapshot.read_text())
        else:
            data=read_dashboard(opener)
        if data.get("demo"): p.error("Demo data cannot be labelled as a live sensor review")
        if data.get("errors"): p.error("Receiver errors: "+str(data["errors"]))
        ready=[w for w in data.get("review_windows",[]) if w.get("complete")]
        if ready: break
        if args.snapshot or time.monotonic()>=deadline: p.error("No finalized window available")
        time.sleep(.5)
    window=max(ready,key=lambda w:w["window_end_unix_us"])
    record,audit=adapt(window,args.freshness_s)
    out=ROOT/"evidence/window_reviews"/uuid.uuid4().hex
    out.mkdir(parents=True)
    write(out/"producer_window.json",window)
    write(out/"input.json",record)
    write(out/"audit.json",audit)
    provenance=dict(python=sys.executable, captured_at_unix_s=time.time(),
        producer_window_sha256=hashlib.sha256((out/"producer_window.json").read_bytes()).hexdigest(),
        input_sha256=hashlib.sha256((out/"input.json").read_bytes()).hexdigest(),
        inference_requested=args.infer, observation_end=record["window"]["end_time_utc"])
    provenance["source_sha256"]={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest()
        for p in (ROOT/"window_adapter.py",ROOT/"run_review_strict.py",ROOT/"ai_v1/review_window.py")}
    write(out/"provenance.json",provenance)
    status=dict(state="adapted", observation_end=record["window"]["end_time_utc"],
        evidence_directory=str(out), note=None, validation_scope="Targeted software checks; human review required")
    publish(status)
    print("Saved validated input and audit:",out,flush=True)
    if not args.infer: return 0
    if not audit["selected"] and not args.allow_incomplete:
        publish(dict(status,state="held",reason="No fresh scalar readings"))
        print("Review held: no fresh scalar readings; --allow-incomplete is required for an explicit missing-evidence evaluation")
        return 3
    # Separate process; one attempt only; no unbounded live queue.
    publish(dict(status,state="running"))
    try:
        for name in ("version", "tags"):
            with opener.open("http://127.0.0.1:11435/api/"+name,timeout=5) as response:
                provenance["ollama_"+name]=json.load(response)
        write(out/"provenance.json",provenance)
    except OSError as error:
        publish(dict(status,state="failed",reason="Local model service unavailable: "+str(error)))
        return 4
    try:
        with (out/"runner.log").open("w") as log:
            result=subprocess.run([sys.executable,"-B",str(ROOT/"run_review_strict.py"),
                "--input",str(out/"input.json"),"--max-attempts","1","--timeout","180",
                "--output-dir",str(out)],stdout=log,stderr=subprocess.STDOUT,timeout=200,cwd=ROOT)
    except subprocess.TimeoutExpired:
        publish(dict(status,state="failed",reason="Review timeout; no accepted note"))
        return 4
    provenance["runner_exit_code"]=result.returncode
    write(out/"provenance.json",provenance)
    reports=list(out.glob("review_*.json"))
    report=json.loads(reports[-1].read_text()) if reports else {}
    passed=result.returncode==0 and report.get("passed_targeted_checks") is True
    publish(dict(status,state="checked" if passed else "failed",
        note=report.get("parsed_response") if passed else None,
        elapsed_seconds=report.get("elapsed_seconds"),
        reason=None if passed else report.get("problems",report.get("error","Runner failed"))))
    print("Runner exit:",result.returncode,"; evidence:",out,flush=True)
    return result.returncode

if __name__=="__main__":
    raise SystemExit(main())
