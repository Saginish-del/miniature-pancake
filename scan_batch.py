#!/usr/bin/env python3
"""Batch concurrent scanner for t.me/s/<username> channels."""
import sys, json, concurrent.futures
from pathlib import Path
from fetch_channel import check_channel

CACHE_PATH = Path(__file__).resolve().parent / "_cache.json"

def load_cache() -> dict:
    if CACHE_PATH.exists():
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    return {}

def save_cache(cache: dict):
    CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")

def scan_handles(handles: list[str], workers: int = 8) -> dict:
    cache = load_cache()
    todo = []
    seen_lower = {k.lower() for k in cache}
    for h in handles:
        h = h.strip().lstrip("@")
        if h and h.lower() not in seen_lower:
            seen_lower.add(h.lower())
            todo.append(h)

    print(f"Checking {len(todo)} new handles (cache has {len(cache)})...", flush=True)
    new_results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(check_channel, h): h for h in todo}
        for fut in concurrent.futures.as_completed(futs):
            h = futs[fut]
            try:
                res = fut.result()
            except Exception as e:
                res = {"username": h, "status": "error", "error": str(e)}
            cache[h] = res
            new_results[h] = res

    save_cache(cache)
    return new_results

def summarize(res: dict) -> str:
    st = res.get("status")
    u = res.get("username")
    if st == "ok":
        last = (res.get("last_date") or "")[:10]
        subs = res.get("subscribers") or "?"
        title = (res.get("title") or "")[:45]
        return f"[OK] @{u} | {title} | subs={subs} | last={last} | m={len(res.get('mentions', []))}"
    return f"[{st}] @{u} | kind={res.get('kind')} | {res.get('title','')[:35]} | {res.get('extra','')[:30]}"

if __name__ == "__main__":
    handles = sys.argv[1:]
    res_map = scan_handles(handles)
    # Sort: ok recent first, then ok older, then no_s_feed
    ok_recent, ok_old, other = [], [], []
    for r in res_map.values():
        if r.get("status") == "ok" and (r.get("last_date") or "") >= "2026-11-20":
            ok_recent.append(r)
        elif r.get("status") == "ok":
            ok_old.append(r)
        else:
            other.append(r)
    print(f"\n=== ALIVE (>=2026-11-20): {len(ok_recent)} ===")
    for r in sorted(ok_recent, key=lambda x: x.get("last_date",""), reverse=True):
        print(summarize(r))
    print(f"\n=== OLD/STALE OK: {len(ok_old)} ===")
    for r in sorted(ok_old, key=lambda x: x.get("last_date",""), reverse=True):
        print(summarize(r))
    print(f"\n=== NO_S_FEED / ERROR: {len(other)} ===")
    for r in sorted(other, key=lambda x: (x.get("kind") or "", x.get("username",""))):
        if r.get("title") or r.get("kind") == "chat_or_group":
            print(summarize(r))
