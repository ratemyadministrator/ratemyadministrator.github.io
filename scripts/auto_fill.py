"""Fill in colleges people are actually opening.

Runs before each page-reading run. Looks at the per-college counts (college_daily) for the
last 30 days, and for any college someone opened that still has nobody listed and nothing
queued, queues its homepage twice: once to find leadership/trustee/dean pages, once to find
office pages (directors and managers). read_pages.py then reads them and adds the people.

Also keeps the inst_names lookup (college id -> name) in step with data/directory.json,
since the import needs a name for every college it fills in.
"""
import datetime
import json
import os
import urllib.parse
import urllib.request

MAX_NEW_PER_RUN = int(os.environ.get("AUTO_FILL_MAX") or 15)
SKIP = {"zz-test-college"}


def rest(method, path, body=None, prefer="return=minimal"):
    url = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/" + path
    key = os.environ["SUPABASE_SECRET_KEY"]
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"apikey": key, "Authorization": f"Bearer {key}",
                                          "Content-Type": "application/json", "Prefer": prefer})
    with urllib.request.urlopen(req, timeout=60) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def main():
    inst = {x[0]: x for x in json.load(open("data/directory.json"))["inst"]}

    # 1) college names for the import (upsert, in batches)
    rows = [{"inst_id": k, "inst_name": v[1]} for k, v in inst.items()]
    for i in range(0, len(rows), 500):
        rest("POST", "inst_names?on_conflict=inst_id", rows[i:i + 500], prefer="resolution=merge-duplicates,return=minimal")

    # 2) colleges opened in the last 30 days
    since = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
    opened = {}
    for r in rest("GET", f"college_daily?select=inst_id,opened,rate_taps&day=gte.{since}") or []:
        if r["inst_id"] in inst and r["inst_id"] not in SKIP:
            opened[r["inst_id"]] = opened.get(r["inst_id"], 0) + r["opened"] + 2 * r["rate_taps"]
    if not opened:
        print("No opened colleges to check.")
        return

    ids = list(opened)
    q = ",".join(urllib.parse.quote(i) for i in ids)
    filled = {a["inst_id"] for a in rest("GET", f"admins?select=inst_id&status=eq.active&inst_id=in.({q})") or []}
    ov = ",".join('"' + i + '"' for i in ids)
    for a in rest("GET", f"admins?select=also_inst&status=eq.active&also_inst=ov.{urllib.parse.quote('{' + ov + '}')}") or []:
        filled.update(a.get("also_inst") or [])
    queued = {f["inst_id"] for f in rest("GET", f"fetch_queue?select=inst_id&inst_id=in.({q})") or []}

    todo = [i for i in sorted(ids, key=lambda i: -opened[i]) if i not in filled and i not in queued and inst[i][5]]
    for i in todo[:MAX_NEW_PER_RUN]:
        home = f"https://www.{inst[i][5]}/"
        rest("POST", "fetch_queue", [
            {"url": home, "purpose": "discover", "inst_id": i, "instructions": "depth=1", "priority": 10},
            {"url": home, "purpose": "discover", "inst_id": i, "instructions": "mode=offices depth=1", "priority": 5},
        ])
        print(f"Queued {inst[i][1]} ({inst[i][3]}), opened {opened[i]} times")
    print(f"{len(opened)} opened colleges; {len(filled & set(ids))} already filled; {min(len(todo), MAX_NEW_PER_RUN)} newly queued.")


if __name__ == "__main__":
    main()
