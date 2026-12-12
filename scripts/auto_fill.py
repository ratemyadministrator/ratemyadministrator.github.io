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


def handle_fill_requests(inst):
    """Colleges people asked for with the 'Request this college' button: queue BOTH passes (leadership,
    trustees and deans; then offices for directors and managers), and close the request once every
    queued page has been read and the import has run. Gives up after 3 days so nothing stays open forever."""
    open_reqs = rest("GET", "fill_requests?select=id,inst_id,created_at&done_at=is.null") or []
    ids = sorted({r["inst_id"] for r in open_reqs if r.get("inst_id")})
    for i in ids:
        q = urllib.parse.quote(i)
        rows = rest("GET", f"fetch_queue?select=id,purpose,instructions,fetched_at,status,attempts&inst_id=eq.{q}") or []
        has_lead = any(r["purpose"] == "discover" and "mode=offices" not in (r.get("instructions") or "") for r in rows)
        has_off = any(r["purpose"] == "discover" and "mode=offices" in (r.get("instructions") or "") for r in rows)
        domain = inst.get(i, [None] * 6)[5] if i in inst else None
        if domain and not (has_lead and has_off):
            home = f"https://www.{domain}/"
            new = []
            if not has_lead:
                new.append({"url": home, "purpose": "discover", "inst_id": i, "instructions": "depth=1", "priority": 10})
            if not has_off:
                new.append({"url": home, "purpose": "discover", "inst_id": i, "instructions": "mode=offices depth=1", "priority": 10})
            rest("POST", "fetch_queue", new)
            print(f"Fill request {i}: queued {len(new)} discovery pass(es)")
            continue
        pending = [r for r in rows if r.get("fetched_at") is None or (r.get("status") == "extract_error" and (r.get("attempts") or 0) < 4)]
        oldest = min(r["created_at"] for r in open_reqs if r["inst_id"] == i)
        age_days = (datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(oldest.replace("Z", "+00:00"))).days
        if (rows and not pending and (has_lead or not domain)) or age_days >= 3:
            rest("PATCH", f"fill_requests?inst_id=eq.{q}&done_at=is.null",
                 {"done_at": datetime.datetime.now(datetime.timezone.utc).isoformat()})
            print(f"Fill request {i}: done ({len(rows)} pages read{', gave up waiting' if pending else ''})")
        else:
            print(f"Fill request {i}: waiting, {len(pending)} pages still to read")


def main():
    inst = {x[0]: x for x in json.load(open("data/directory.json"))["inst"]}

    # 1) college names for the import (upsert, in batches)
    rows = [{"inst_id": k, "inst_name": v[1]} for k, v in inst.items()]
    for i in range(0, len(rows), 500):
        rest("POST", "inst_names?on_conflict=inst_id", rows[i:i + 500], prefer="resolution=merge-duplicates,return=minimal")

    try:
        handle_fill_requests(inst)
    except Exception as e:
        print(f"::warning::fill requests step failed: {e}")

    # 2) "Request this college" submissions come first; mark them done once the college has people listed
    reqs = rest("GET", "fill_requests?select=id,inst_id&done_at=is.null") or []
    for rq in reqs:
        i = rq["inst_id"]
        n = len(rest("GET", f"admins?select=id&status=eq.active&inst_id=eq.{urllib.parse.quote(i)}&limit=10") or [])
        if n >= 10:
            rest("PATCH", f"fill_requests?id=eq.{rq['id']}", {"done_at": datetime.datetime.now(datetime.timezone.utc).isoformat()})
            print(f"Request done: {i} ({n}+ people)")
        elif i in inst and inst[i][5] and not rest("GET", f"fetch_queue?select=id&inst_id=eq.{urllib.parse.quote(i)}&limit=1"):
            home = f"https://www.{inst[i][5]}/"
            rest("POST", "fetch_queue", [
                {"url": home, "purpose": "discover", "inst_id": i, "instructions": "depth=1", "priority": 20},
                {"url": home, "purpose": "discover", "inst_id": i, "instructions": "mode=offices depth=1", "priority": 15}])
            print(f"Queued requested college {inst[i][1]}")

    # 3) colleges opened in the last 30 days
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


def national_trickle(inst):
    """National launch: keep feeding unfilled public colleges (state universities first, then community
    colleges) into the leadership search, a batch at a time, whenever the low-priority backlog runs low."""
    batch = int(os.environ.get("NATIONAL_BATCH") or 40)
    backlog = rest("GET", "fetch_queue?select=id&fetched_at=is.null&priority=lte.1&limit=151") or []
    if len(backlog) > 150:
        print(f"National fill: backlog {len(backlog)}+, not adding more this run.")
        return
    filled, offset = set(), 0
    while True:
        page = rest("GET", f"admins?select=inst_id&status=eq.active&order=inst_id&offset={offset}&limit=1000") or []
        filled.update(a["inst_id"] for a in page)
        if len(page) < 1000:
            break
        offset += 1000
    queued, offset = set(), 0
    while True:
        page = rest("GET", f"fetch_queue?select=inst_id&purpose=eq.discover&order=id&offset={offset}&limit=1000") or []
        queued.update(f["inst_id"] for f in page)
        if len(page) < 1000:
            break
        offset += 1000
    order = {"state": 0, "community": 1}
    todo = sorted((x for x in inst.values() if x[6] in order and x[5] and x[0] not in filled and x[0] not in queued),
                  key=lambda x: (order[x[6]], x[3], x[1]))
    rows = [{"url": f"https://www.{x[5]}/", "purpose": "discover", "inst_id": x[0], "instructions": "depth=1", "priority": 1}
            for x in todo[:batch]]
    if rows:
        rest("POST", "fetch_queue", rows)
    print(f"National fill: {len(todo)} public colleges still to do; queued {len(rows)} this run.")


if __name__ == "__main__":
    main()
    try:
        national_trickle({x[0]: x for x in json.load(open("data/directory.json"))["inst"]})
    except Exception as e:
        print("::warning::national fill step failed:", e)
