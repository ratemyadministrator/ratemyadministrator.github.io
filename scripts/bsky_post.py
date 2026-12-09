"""Publish the next queued post in social/queue.json to Bluesky.

Run by .github/workflows/bluesky.yml. It needs the secrets BSKY_HANDLE and BSKY_APP_PASSWORD.
Also follows up to 5 handles a run from social/follow.json (results in social/followed.json).
Reposts up to 2 a run from social/repost.json and saves fresh candidates from followed
accounts to social/candidates.json for the daily operator to choose from.
Collects replies/mentions into social/mentions.json and posts answers queued in
social/replies.json (up to 5 a run).
Queue format: a list of {"id": "...", "text": "...", "kind": "...", "not_before": "YYYY-MM-DD" (optional),
"priority": true (optional, skips variety rules), "links": [{"text", "url"}] (optional: makes those
words in the text a link, so long URLs don't count toward the 300 characters),
"image": "social/images/<file>.png" (optional: a card shown with the post), "alt": "..." (required with an image),
"aspect": [width, height] (optional, 1200x675 for images),
"quote": {"uri", "cid"} (optional: makes the post a quote post of that post)}. Kinds: editorial, solidarity, news, win, spotlight,
know-your-rights, site, question. Up to two posts a day, rotating kinds; solidarity at most once per 3 days.
A social/repost.json item with "text" is published as a quote post with that one-line take instead of a
plain repost (never during the evening no-post run).
URLs in the text become clickable links. Each run publishes at most one post. Published posts
move to social/posted.json along with their Bluesky link.
"""
import datetime, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

API = "https://bsky.social/xrpc/"
QUEUE, POSTED = "social/queue.json", "social/posted.json"
FOLLOW, FOLLOWED = "social/follow.json", "social/followed.json"
DELETE = "social/delete.json"  # our own post URLs the owner asked to remove
NO_FOLLOW = "social/no_follow.json"  # handles never to follow or engage with (spam, bots, hostile, Merced-area)
LOCAL_BLOCK = re.compile(r"\bmerced", re.I)  # posts mentioning this are never offered for reposts or comments
FOLLOWS_PER_RUN = 25
CANDIDATES, REPOST, REPOSTED = "social/candidates.json", "social/repost.json", "social/reposted.json"
REPOSTS_PER_RUN = 2
MENTIONS, REPLIES, REPLIED = "social/mentions.json", "social/replies.json", "social/replied.json"
REPLIES_PER_RUN = 5
STATS = "social/stats.json"
STARTER = "social/starterpack.json"


def call(method, body, token=None):
    req = urllib.request.Request(API + method, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def link_facets(text):
    facets, raw = [], text.encode()
    for m in re.finditer(rb"https?://[^\s)]+[^\s).,!?]", raw):
        facets.append({"index": {"byteStart": m.start(), "byteEnd": m.end()},
                       "features": [{"$type": "app.bsky.richtext.facet#link", "uri": m.group().decode()}]})
    # Hashtags (e.g. #HigherEd) become tag facets so they are clickable and searchable.
    for m in re.finditer(rb"(?:^|(?<=\s))#([A-Za-z][A-Za-z0-9_]{0,63})", raw):
        facets.append({"index": {"byteStart": m.start(), "byteEnd": m.end()},
                       "features": [{"$type": "app.bsky.richtext.facet#tag", "tag": m.group(1).decode()}]})
    return facets


def get(method, params, token):
    req = urllib.request.Request(API + method + "?" + urllib.parse.urlencode(params, doseq=True),
                                 headers={"Authorization": "Bearer " + token})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def upload_video(s, path):
    """Upload an MP4 for a native Bluesky video post. Uses Bluesky's video service (which
    processes the video and makes the thumbnail); falls back to a plain blob upload."""
    data = open(path, "rb").read()
    pds = next((x["serviceEndpoint"] for x in (s.get("didDoc") or {}).get("service", []) if x.get("id") == "#atproto_pds"), "https://bsky.social")
    try:
        aud = "did:web:" + urllib.parse.urlparse(pds).hostname
        tok = get("com.atproto.server.getServiceAuth", {"aud": aud, "lxm": "com.atproto.repo.uploadBlob",
                  "exp": int(datetime.datetime.now().timestamp()) + 1800}, s["accessJwt"])["token"]
        q = urllib.parse.urlencode({"did": s["did"], "name": os.path.basename(path)})
        req = urllib.request.Request("https://video.bsky.app/xrpc/app.bsky.video.uploadVideo?" + q, data=data,
                                     headers={"Content-Type": "video/mp4", "Authorization": "Bearer " + tok})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                job = json.load(r)
        except urllib.error.HTTPError as e:  # 409 = this exact file was uploaded before; the body still has the job
            if e.code != 409:
                raise
            job = json.load(e)
        job_id = job.get("jobId") or job.get("jobStatus", {}).get("jobId")
        for _ in range(120):
            st = json.load(urllib.request.urlopen("https://video.bsky.app/xrpc/app.bsky.video.getJobStatus?jobId=" + job_id, timeout=30))["jobStatus"]
            if st.get("blob"):
                return st["blob"]
            if st.get("state") == "JOB_STATE_FAILED":
                raise RuntimeError(st.get("error") or "video processing failed")
            time.sleep(3)
        raise RuntimeError("video processing timed out")
    except Exception as e:
        print("Video service upload failed, using plain blob upload:", e)
        req = urllib.request.Request(API + "com.atproto.repo.uploadBlob", data=data,
                                     headers={"Content-Type": "video/mp4", "Authorization": "Bearer " + s["accessJwt"]})
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.load(r)["blob"]


IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}
IMAGE_MAX_BYTES = 1_000_000


def quote_embed(ref):
    return {"$type": "app.bsky.embed.record", "record": {"uri": ref["uri"], "cid": ref["cid"]}}


def image_problem(post):
    """Why this queued post's image or quote can't be published, or None. Posts without either are fine."""
    quote = post.get("quote")
    if quote is not None and not (isinstance(quote, dict) and quote.get("uri") and quote.get("cid")):
        return "a quote needs the quoted post's uri and cid"
    path = post.get("image")
    if not path:
        return None
    if os.path.splitext(path)[1].lower() not in IMAGE_TYPES:
        return "image must be a PNG or JPEG"
    if not os.path.isfile(path):
        return f"image file not found: {path}"
    if os.path.getsize(path) > IMAGE_MAX_BYTES:
        return "image is larger than 1 MB"
    if not post.get("alt", "").strip():
        return "an image needs alt text"
    return None


def upload_image(s, path):
    req = urllib.request.Request(API + "com.atproto.repo.uploadBlob", data=open(path, "rb").read(),
                                 headers={"Content-Type": IMAGE_TYPES[os.path.splitext(path)[1].lower()],
                                          "Authorization": "Bearer " + s["accessJwt"]})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)["blob"]


def replace_old(s, url):
    """Delete an earlier post of ours that a new post replaces, only if nobody has engaged with it."""
    rkey = url.rstrip("/").rsplit("/", 1)[1]
    uri = f"at://{s['did']}/app.bsky.feed.post/{rkey}"
    try:
        old = get("app.bsky.feed.getPosts", {"uris": uri}, s["accessJwt"])["posts"]
    except Exception as e:
        print("Couldn't check the old post; leaving it up:", e); return False
    if not old:
        print("Old post not found (already gone)."); return True
    o = old[0]; n = sum(o.get(k, 0) for k in ("likeCount", "repostCount", "replyCount", "quoteCount"))
    if n:
        print(f"Old post has {n} likes/reposts/replies/quotes; leaving it up."); return False
    call("com.atproto.repo.deleteRecord", {"repo": s["did"], "collection": "app.bsky.feed.post", "rkey": rkey}, s["accessJwt"])
    print("Deleted the old post it replaces:", url); return True


def delete_requested(s):
    """Delete our own posts listed in social/delete.json (owner-approved, even if they have likes), mark them in posted.json, clear the list."""
    urls = load(DELETE)
    if not urls:
        return
    history = load(POSTED); now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    left = []
    for url in urls:
        rkey = url.rstrip("/").rsplit("/", 1)[1]
        try:
            call("com.atproto.repo.deleteRecord", {"repo": s["did"], "collection": "app.bsky.feed.post", "rkey": rkey}, s["accessJwt"])
            print("Deleted:", url)
            for h in history:
                if h.get("url") == url:
                    h["deleted_at"] = now
        except Exception as e:
            print(f"::warning::Couldn't delete {url}: {e}"); left.append(url)
    json.dump(history, open(POSTED, "w"), indent=2, ensure_ascii=False)
    json.dump(left, open(DELETE, "w"), indent=2)


def follow_some(s):
    """Follow up to FOLLOWS_PER_RUN handles from social/follow.json (a list of handles)."""
    todo = json.load(open(FOLLOW)) if os.path.exists(FOLLOW) else []
    done = json.load(open(FOLLOWED)) if os.path.exists(FOLLOWED) else []
    todo = [h for h in todo if h not in load(NO_FOLLOW)]
    for handle in todo[:FOLLOWS_PER_RUN]:
        entry = {"handle": handle, "at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
        try:
            did = get("com.atproto.identity.resolveHandle", {"handle": handle}, s["accessJwt"])["did"]
            call("com.atproto.repo.createRecord", {"repo": s["did"], "collection": "app.bsky.graph.follow",
                 "record": {"$type": "app.bsky.graph.follow", "subject": did, "createdAt": entry["at"]}}, s["accessJwt"])
            entry["result"] = "followed"
        except Exception as e:  # handle gone or renamed: record and move on
            entry["result"] = f"skipped: {e}"
        print(handle, entry["result"])
        done.append(entry)
        todo.remove(handle)
    json.dump(todo, open(FOLLOW, "w"), indent=2)
    json.dump(done, open(FOLLOWED, "w"), indent=2)


def unfollow_blocked(s):
    """Unfollow any account we followed that has since been added to social/no_follow.json."""
    blocked, done = set(load(NO_FOLLOW)), load(FOLLOWED)
    changed = False
    for entry in done:
        if entry.get("result") != "followed" or entry["handle"] not in blocked:
            continue
        try:
            uri = get("app.bsky.actor.getProfile", {"actor": entry["handle"]}, s["accessJwt"]).get("viewer", {}).get("following")
            if uri:
                call("com.atproto.repo.deleteRecord", {"repo": s["did"], "collection": "app.bsky.graph.follow",
                     "rkey": uri.rsplit("/", 1)[1]}, s["accessJwt"])
            entry["result"], changed = "unfollowed", True
            print("unfollowed", entry["handle"])
        except Exception as e:  # try again next run
            print("unfollow failed", entry["handle"], e)
    if changed:
        json.dump(done, open(FOLLOWED, "w"), indent=2)


def starter_pack(s):
    """Create or top up the starter pack described in social/starterpack.json ({"name", "description",
    "handles": [...], "intro": {"id", "text", "not_before"}}). Progress (list_uri, items, uri, url) is
    saved after every step, so a failed run resumes without creating duplicates. To refresh the pack,
    add handles (or remove one together with its "items" entry after deleting it in the app).
    The first time the pack exists, the intro post is added to the queue with the pack as its card."""
    if not os.path.exists(STARTER):
        return
    cfg = json.load(open(STARTER))
    save = lambda: json.dump(cfg, open(STARTER, "w"), indent=2)
    now = lambda: datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
    create = lambda collection, record: call("com.atproto.repo.createRecord", {
        "repo": s["did"], "collection": collection,
        "record": {"$type": collection, **record, "createdAt": now()}}, s["accessJwt"])
    try:
        if not cfg.get("list_uri"):
            cfg["list_uri"] = create("app.bsky.graph.list", {
                "purpose": "app.bsky.graph.defs#referencelist", "name": cfg["name"]})["uri"]
            save()
        items = cfg.setdefault("items", {})
        for handle in cfg["handles"]:
            if handle in items:
                continue
            try:
                did = get("com.atproto.identity.resolveHandle", {"handle": handle}, s["accessJwt"])["did"]
            except urllib.error.HTTPError as e:  # handle gone or renamed: leave it out
                print(f"::warning::Starter pack: skipping {handle}: {e}")
                continue
            items[handle] = create("app.bsky.graph.listitem", {"subject": did, "list": cfg["list_uri"]})["uri"]
            save()
        if not cfg.get("uri"):
            if len(items) < 8:  # Bluesky starter packs need a minimum number of accounts to be useful
                print(f"::warning::Starter pack waits: only {len(items)} accounts added.")
                return
            r = create("app.bsky.graph.starterpack", {
                "name": cfg["name"], "description": cfg["description"], "list": cfg["list_uri"]})
            cfg["uri"], cfg["cid"] = r["uri"], r["cid"]
            cfg["url"] = f"https://bsky.app/starter-pack/{s['handle']}/{r['uri'].rsplit('/', 1)[1]}"
            save()
            print("Starter pack:", cfg["url"])
        intro = cfg.get("intro")
        if intro and not cfg.get("intro_queued"):
            queue = load(QUEUE)
            if not any(p.get("id") == intro["id"] for p in queue + load(POSTED)):
                queue.append({**intro, "kind": "site", "quote": {"uri": cfg["uri"], "cid": cfg["cid"]}})
                json.dump(queue, open(QUEUE, "w"), indent=2)
            cfg["intro_queued"] = True
            save()
    except Exception as e:  # never block replies or posting; the next run resumes
        print(f"::warning::Starter pack not finished: {e}")


def load(path):
    return json.load(open(path)) if os.path.exists(path) else []


def gather_candidates(s):
    """Save recent original posts (no replies or reposts, last 4 days) from followed accounts,
    so the daily operator can choose which ones to share."""
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=4)).isoformat()
    shared = {r["uri"] for r in load(REPOSTED)}
    out, blocked = [], set(load(NO_FOLLOW))
    for f in load(FOLLOWED):
        if f.get("result") != "followed" or f["handle"] in blocked:
            continue
        try:
            feed = get("app.bsky.feed.getAuthorFeed",
                       {"actor": f["handle"], "limit": 15, "filter": "posts_no_replies"}, s["accessJwt"])["feed"]
        except Exception as e:
            print("feed failed", f["handle"], e)
            continue
        for item in feed:
            post = item["post"]
            if item.get("reason") or post["uri"] in shared:
                continue  # skip their reposts and anything already shared
            if LOCAL_BLOCK.search(post["record"].get("text", "")):
                continue
            created = post["record"].get("createdAt", "")
            if created < since:
                continue
            out.append({"uri": post["uri"], "cid": post["cid"], "author": post["author"]["handle"],
                        "created": created, "text": post["record"].get("text", "")[:500],
                        "likes": post.get("likeCount", 0), "reposts": post.get("repostCount", 0),
                        "replies": post.get("replyCount", 0),
                        "url": f"https://bsky.app/profile/{post['author']['handle']}/post/{post['uri'].rsplit('/', 1)[1]}"})
    out.sort(key=lambda c: c["created"], reverse=True)
    json.dump(out, open(CANDIDATES, "w"), indent=2)
    print(len(out), "repost candidates saved")
    gather_conversations(s, out)


CONVERSATIONS = "social/conversations.json"
SEARCH_TERMS = ["adjunct faculty", "faculty union", "shared governance", "faculty senate", "college administrators",
                "college classified staff", "unpaid committee work", "#AcademicSky faculty", "#HigherEd faculty",
                "#Adjunct", "#FacultyUnion", "college dean", "university provost",
                "administrative bloat", "administrator pay", "academic freedom", "professor fired"]
MIN_COMMENTS = 2  # only join conversations that already have at least this many comments (Andy, 2026-11-28)


def gather_conversations(s, candidates):
    """Posts from the last 48 hours that already have a real conversation (MIN_COMMENTS+ replies), from
    accounts we follow and from Bluesky search, with their existing top-level comments, so the operator
    can join a discussion instead of being the only commenter. Writes social/conversations.json."""
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=48)).isoformat()
    already = {r.get("root_uri") for r in load(REPLIED)} | {r.get("to_uri") for r in load(REPLIED)}
    pool = {c["uri"]: {"source": "followed", **c} for c in candidates if c.get("replies", 0) >= MIN_COMMENTS}
    for term in SEARCH_TERMS:
        try:
            res = get("app.bsky.feed.searchPosts", {"q": term, "limit": 25, "sort": "top", "since": since}, s["accessJwt"])["posts"]
        except Exception as e:
            print("search failed", term, e)
            continue
        for post in res:
            rec = post.get("record", {})
            if rec.get("reply") or post.get("replyCount", 0) < MIN_COMMENTS or post["author"]["did"] == s["did"]:
                continue
            if post["uri"] not in pool:
                pool[post["uri"]] = {"source": f"search: {term}", "uri": post["uri"], "cid": post["cid"],
                                     "author": post["author"]["handle"], "created": rec.get("createdAt", ""),
                                     "text": rec.get("text", "")[:500], "likes": post.get("likeCount", 0),
                                     "replies": post.get("replyCount", 0),
                                     "url": f"https://bsky.app/profile/{post['author']['handle']}/post/{post['uri'].rsplit('/', 1)[1]}"}
    out = []
    for uri, c in sorted(pool.items(), key=lambda kv: (kv[1].get("replies", 0), kv[1].get("likes", 0)), reverse=True)[:25]:
        blocked = set(load(NO_FOLLOW))
        if uri in already or c.get("created", "") < since or c.get("author") in blocked or LOCAL_BLOCK.search(c.get("text", "")):
            continue
        try:
            thread = get("app.bsky.feed.getPostThread", {"uri": uri, "depth": 1, "parentHeight": 0}, s["accessJwt"])["thread"]
        except Exception as e:
            print("thread failed", uri, e)
            continue
        comments = []
        for r in thread.get("replies", []) or []:
            p = r.get("post")
            if not p or p["author"]["did"] == s["did"] or p["author"]["handle"] in blocked:
                continue
            comments.append({"author": p["author"]["handle"], "text": p["record"].get("text", "")[:400],
                             "likes": p.get("likeCount", 0), "uri": p["uri"], "cid": p["cid"]})
        comments.sort(key=lambda x: x["likes"], reverse=True)
        if len(comments) >= MIN_COMMENTS:
            out.append({**c, "comments": comments[:8]})
    json.dump(out, open(CONVERSATIONS, "w"), indent=2)
    print(len(out), "conversations saved")


def repost_some(s):
    """Share up to REPOSTS_PER_RUN items from social/repost.json (each {"uri", "cid"}, as in candidates.json).
    An item with "text" becomes a quote post with that take; it waits during the evening no-post run."""
    todo, done = load(REPOST), load(REPOSTED)
    shared = {r["uri"] for r in done}
    no_post = os.environ.get("NO_POST", "").lower() == "true"
    ready = [i for i in todo if not (no_post and i.get("text", "").strip())]
    for item in ready[:REPOSTS_PER_RUN]:
        todo.remove(item)
        if item["uri"] in shared:
            continue
        shared.add(item["uri"])
        now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        take, mine = item.get("text", "").strip(), {}
        try:
            if len(take) > 300:
                raise ValueError(f"quote text is {len(take)} characters; Bluesky allows 300")
            if take:
                record = {"$type": "app.bsky.feed.post", "text": take, "langs": ["en"], "createdAt": now,
                          "embed": quote_embed(item)}
                facets = link_facets(take)
                if facets:
                    record["facets"] = facets
                r = call("com.atproto.repo.createRecord", {"repo": s["did"], "collection": "app.bsky.feed.post",
                         "record": record}, s["accessJwt"])
                mine = {"post_uri": r["uri"],
                        "post_url": f"https://bsky.app/profile/{s['handle']}/post/{r['uri'].rsplit('/', 1)[1]}"}
                result = "quoted"
            else:
                call("com.atproto.repo.createRecord", {"repo": s["did"], "collection": "app.bsky.feed.repost",
                     "record": {"$type": "app.bsky.feed.repost", "subject": {"uri": item["uri"], "cid": item["cid"]},
                                "createdAt": now}}, s["accessJwt"])
                result = "reposted"
        except Exception as e:
            result = f"failed: {e}"
        print(item["uri"], result)
        done.append({**item, **mine, "at": now, "result": result})
    json.dump(todo, open(REPOST, "w"), indent=2)
    json.dump(done, open(REPOSTED, "w"), indent=2)


def gather_mentions(s):
    """Append new replies, mentions and quote-posts of our account to social/mentions.json
    (newest last, last 300 kept) for the daily operator to answer."""
    seen = load(MENTIONS)
    known = {m["uri"] for m in seen}
    try:
        notes = get("app.bsky.notification.listNotifications", {"limit": 50}, s["accessJwt"])["notifications"]
    except Exception as e:
        print("notifications failed", e)
        return
    new = []
    for n in notes:
        if n["reason"] not in ("reply", "mention", "quote") or n["uri"] in known or n["author"]["handle"] in load(NO_FOLLOW):
            continue
        rec = n.get("record", {})
        root = (rec.get("reply") or {}).get("root") or {"uri": n["uri"], "cid": n["cid"]}
        new.append({"uri": n["uri"], "cid": n["cid"], "reason": n["reason"], "author": n["author"]["handle"],
                    "text": rec.get("text", "")[:1000], "at": n.get("indexedAt", ""),
                    "root_uri": root["uri"], "root_cid": root["cid"], "answered": False,
                    "url": f"https://bsky.app/profile/{n['author']['handle']}/post/{n['uri'].rsplit('/', 1)[1]}"})
    new.sort(key=lambda m: m["at"])
    json.dump((seen + new)[-300:], open(MENTIONS, "w"), indent=2)
    print(len(new), "new replies/mentions")


def send_replies(s):
    """Post up to REPLIES_PER_RUN replies from social/replies.json:
    {"to_uri", "to_cid", "root_uri", "root_cid", "text"} (copy uri/cid/root_* from mentions.json)."""
    todo, done = load(REPLIES), load(REPLIED)
    for item in todo[:REPLIES_PER_RUN]:
        todo.remove(item)
        text = item["text"].strip()
        now = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        if len(text) > 300:
            done.append({**item, "at": now, "result": f"skipped: {len(text)} characters"})
            continue
        record = {"$type": "app.bsky.feed.post", "text": text, "langs": ["en"], "createdAt": now,
                  "reply": {"root": {"uri": item["root_uri"], "cid": item["root_cid"]},
                            "parent": {"uri": item["to_uri"], "cid": item["to_cid"]}}}
        facets = link_facets(text)
        if facets:
            record["facets"] = facets
        mine = {}
        try:
            r = call("com.atproto.repo.createRecord", {"repo": s["did"], "collection": "app.bsky.feed.post", "record": record}, s["accessJwt"])
            result = "replied"
            mine = {"uri": r["uri"], "url": f"https://bsky.app/profile/{s['handle']}/post/{r['uri'].rsplit('/', 1)[1]}"}
        except Exception as e:
            result = f"failed: {e}"
        print("reply", item["to_uri"], result)
        done.append({**item, **mine, "at": now, "result": result})
    mentions = load(MENTIONS)
    answered = {d["to_uri"] for d in done if d.get("result") == "replied"}
    for m in mentions:
        if m["uri"] in answered:
            m["answered"] = True
    json.dump(mentions, open(MENTIONS, "w"), indent=2)
    json.dump(todo, open(REPLIES, "w"), indent=2)
    json.dump(done, open(REPLIED, "w"), indent=2)


ENGAGEMENT = "social/engagement.json"


def record_engagement(s):
    """Likes, reposts, replies and quotes on our posts and replies from the last 14 days, for the
    daily report: social/engagement.json maps each of our post URIs to its counts and context.
    Also works out, for replies posted before URIs were saved, which post of ours is the reply."""
    since = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=14)).isoformat()
    posted, replied = load(POSTED), load(REPLIED)
    items = {}
    for p in posted:
        if p.get("posted_at", "") > since and p.get("url") and not p.get("deleted_at"):
            rkey = p["url"].rstrip("/").rsplit("/", 1)[1]
            items[f"at://{s['did']}/app.bsky.feed.post/{rkey}"] = {"type": "post", "id": p.get("id"), "kind": p.get("kind"),
                                                                  "text": p["text"][:200], "at": p["posted_at"], "url": p["url"]}
    missing = [r for r in replied if r.get("result") == "replied" and not r.get("uri") and r.get("at", "") > since]
    if missing:  # find our older replies by matching text in our own feed
        try:
            feed = get("app.bsky.feed.getAuthorFeed", {"actor": s["did"], "limit": 100, "filter": "posts_with_replies"}, s["accessJwt"])["feed"]
            for r in missing:
                for f in feed:
                    if f["post"]["record"].get("text", "").strip() == r["text"].strip():
                        r["uri"] = f["post"]["uri"]
                        r["url"] = f"https://bsky.app/profile/{s['handle']}/post/{r['uri'].rsplit('/', 1)[1]}"
                        break
            json.dump(replied, open(REPLIED, "w"), indent=2)
        except Exception as e:
            print("couldn't match older replies:", e)
    for r in replied:
        if r.get("uri") and r.get("at", "") > since:
            items[r["uri"]] = {"type": "reply", "to_uri": r.get("to_uri"), "text": r["text"][:200], "at": r["at"], "url": r.get("url")}
    for r in load(REPOSTED):
        if r.get("post_uri") and r.get("at", "") > since:
            items[r["post_uri"]] = {"type": "quote", "to_uri": r["uri"], "text": r["text"][:200], "at": r["at"],
                                    "url": r.get("post_url")}
    uris = list(items)
    for i in range(0, len(uris), 25):
        try:
            for post in get("app.bsky.feed.getPosts", {"uris": uris[i:i + 25]}, s["accessJwt"])["posts"]:
                it = items.get(post["uri"])
                if it is not None:
                    it.update({k: post.get(k + "Count", 0) for k in ("like", "repost", "reply", "quote")})
        except Exception as e:
            print("engagement lookup failed:", e)
    # who we replied to, by handle, for the report
    to = [it["to_uri"] for it in items.values() if it.get("to_uri")]
    for i in range(0, len(to), 25):
        try:
            handles = {p["uri"]: p["author"]["handle"] for p in get("app.bsky.feed.getPosts", {"uris": to[i:i + 25]}, s["accessJwt"])["posts"]}
            for it in items.values():
                if it.get("to_uri") in handles:
                    it["replied_to"] = handles[it["to_uri"]]
        except Exception as e:
            print("handle lookup failed:", e)
    out = {"updated": datetime.datetime.now(datetime.timezone.utc).isoformat()[:16], "items": items}
    json.dump(out, open(ENGAGEMENT, "w"), indent=2)
    print(len(items), "posts/replies with engagement recorded")


def record_stats(s):
    """Keep running totals for the daily report: followers, and new follows, reposts, likes and
    quotes of our posts since the previous run. Stores only counts and handles of new followers
    (public information), never message content."""
    stats = json.load(open(STATS)) if os.path.exists(STATS) else {"history": [], "seen": []}
    try:
        prof = get("app.bsky.actor.getProfile", {"actor": s["did"]}, s["accessJwt"])
        notes = get("app.bsky.notification.listNotifications", {"limit": 100}, s["accessJwt"])["notifications"]
    except Exception as e:
        print("stats failed", e)
        return
    seen = set(stats.get("seen", []))
    counts = {"follow": 0, "repost": 0, "like": 0, "quote": 0, "reply": 0, "mention": 0}
    new_followers, engagers, follow_back = [], [], set()
    for n in notes:
        if n["uri"] in seen or n["reason"] not in counts:
            continue
        counts[n["reason"]] += 1
        if n["reason"] == "follow":
            new_followers.append(n["author"]["handle"])
        elif n["reason"] in ("like", "repost"):
            engagers.append(f'{n["reason"]}: {n["author"]["handle"]}')
        follow_back.add(n["author"]["handle"])
        seen.add(n["uri"])
    stats["history"].append({"at": datetime.datetime.now(datetime.timezone.utc).isoformat()[:16],
                             "followers": prof.get("followersCount", 0), "following": prof.get("followsCount", 0),
                             "posts": prof.get("postsCount", 0), "new": counts, "new_followers": new_followers,
                             "liked_or_shared_by": engagers})
    # Follow back everyone who engages with us (Andy, 2026-11-29), except handles in social/no_follow.json
    skip = set(load(NO_FOLLOW)) | {f["handle"] for f in load(FOLLOWED) if f.get("result") == "followed"} | {s["handle"]}
    todo = load(FOLLOW)
    added = [h for h in sorted(follow_back) if h not in skip and h not in todo]
    if added:
        json.dump(todo + added, open(FOLLOW, "w"), indent=2)
        print("follow back queued:", added)
    study_big_followers(s, new_followers)
    stats["history"] = stats["history"][-120:]
    stats["seen"] = list(seen)[-1000:]
    json.dump(stats, open(STATS, "w"), indent=2)
    print("followers", prof.get("followersCount", 0), "new", counts)


BIG = "social/big_followers.json"
BIG_MIN = 2000  # followers needed to count as a big account worth studying


def study_big_followers(s, new_handles):
    """For new followers with large audiences, save what they post and repost (public data), so the
    daily run can write posts they are likely to share. Re-checks known big followers weekly."""
    big = load(BIG) if os.path.exists(BIG) else {}
    if isinstance(big, list):
        big = {}
    week_ago = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=7)).isoformat()
    todo = list(dict.fromkeys(list(new_handles) + [h for h, v in big.items() if v.get("checked", "") < week_ago]))[:6]
    for h in todo:
        try:
            prof = get("app.bsky.actor.getProfile", {"actor": h}, s["accessJwt"])
            if prof.get("followersCount", 0) < BIG_MIN:
                continue
            feed = get("app.bsky.feed.getAuthorFeed", {"actor": h, "limit": 60, "filter": "posts_no_replies"}, s["accessJwt"])["feed"]
            items = []
            for f in feed:
                post, rec = f["post"], f["post"].get("record", {})
                rp = f.get("reason", {}).get("$type", "").endswith("reasonRepost")
                items.append({"type": "repost" if rp else "post", "author": post["author"]["handle"],
                              "text": rec.get("text", "")[:300], "likes": post.get("likeCount", 0),
                              "reposts": post.get("repostCount", 0), "at": rec.get("createdAt", "")[:10],
                              "has_link": bool(post.get("embed", {}).get("external")), "has_image": "images" in post.get("embed", {}).get("$type", "")})
            big[h] = {"name": prof.get("displayName", ""), "followers": prof.get("followersCount", 0),
                      "bio": (prof.get("description") or "")[:300], "checked": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                      "recent": items}
            print(f"studied big follower ({prof.get('followersCount', 0)} followers)")
        except Exception as e:
            print("big follower study failed", type(e).__name__)
    if big:
        json.dump(big, open(BIG, "w"), indent=1)


GAP_HOURS = 1.5  # GitHub often starts scheduled runs 30-100 minutes late; a short gap keeps both daily slots posting
KIND_CAPS = {"solidarity": 7, "site": 2}  # at most one post of this kind per N days (unless "priority": true)


def search_posts(s, queries):
    """One-off research: search Bluesky posts for each query and save matches (public data) to
    social/search_results.json for the operator to read. Never posts or follows."""
    out, seen = [], set()
    for q in queries:
        for sort in ("latest", "top"):
            try:
                res = get("app.bsky.feed.searchPosts", {"q": q, "limit": 50, "sort": sort}, s["accessJwt"])
            except Exception as e:
                print("search failed", type(e).__name__)
                continue
            for p in res.get("posts", []):
                if p["uri"] in seen:
                    continue
                seen.add(p["uri"])
                rid = p["uri"].rsplit("/", 1)[-1]
                out.append({"query": q, "author": p["author"]["handle"], "name": p["author"].get("displayName", ""),
                            "text": p.get("record", {}).get("text", "")[:500], "at": p.get("record", {}).get("createdAt", "")[:10],
                            "likes": p.get("likeCount", 0), "replies": p.get("replyCount", 0), "reposts": p.get("repostCount", 0),
                            "url": f"https://bsky.app/profile/{p['author']['handle']}/post/{rid}"})
    json.dump(out, open("social/search_results.json", "w"), indent=1, ensure_ascii=False)
    print(f"search: {len(out)} posts for {len(queries)} queries")


def pick_order(due, history, now):
    """Order due posts for variety: drop kinds over their cap, then prefer a kind other than the
    last one posted. Priority posts jump ahead. Within that, keep queue order (oldest not_before first)."""
    live = [h for h in history if not h.get("deleted_at")]
    last_kind = live[-1].get("kind") if live else None
    ok = []
    for p in due:
        days = KIND_CAPS.get(p.get("kind"))
        if days and not p.get("priority"):
            since = (now - datetime.timedelta(days=days)).isoformat()
            if any(h.get("kind") == p.get("kind") and h.get("posted_at", "") > since for h in live):
                continue
        ok.append(p)
    # Priority posts go first (article teasers, dated posts, breaking news); otherwise the backlog would delay them for days.
    ok.sort(key=lambda p: (not p.get("priority"), bool(last_kind) and p.get("kind") == last_kind, p.get("not_before", "")))
    return ok


def main():
    handle, pw = os.environ.get("BSKY_HANDLE"), os.environ.get("BSKY_APP_PASSWORD")
    if not handle or not pw:
        print("Bluesky secrets not set; nothing to do.")
        return
    s = call("com.atproto.server.createSession", {"identifier": handle, "password": pw})
    if os.environ.get("SEARCH", "").strip():
        search_posts(s, [q.strip() for q in os.environ["SEARCH"].split("|") if q.strip()])
        return
    if os.environ.get("STATS_ONLY", "").lower() == "true":  # fresh numbers for the daily report; no posting or following
        record_stats(s)
        record_engagement(s)
        return
    delete_requested(s)
    follow_some(s)
    unfollow_blocked(s)
    starter_pack(s)
    repost_some(s)
    gather_mentions(s)
    record_stats(s)
    send_replies(s)
    record_engagement(s)
    gather_candidates(s)
    if os.environ.get("NO_POST", "").lower() == "true":  # evening run: engagement and stats only
        print("Evening run: no post.")
        return
    queue = json.load(open(QUEUE)) if os.path.exists(QUEUE) else []
    today = datetime.date.today().isoformat()
    post_id = os.environ.get("POST_ID", "").strip()
    if post_id:  # manual run: publish this queued post now, skipping the date and once-a-day checks
        due = [p for p in queue if p.get("id") == post_id]
        if not due:
            sys.exit(f"No queued post with id {post_id}.")
    else:
        due = [p for p in queue if p.get("not_before", "") <= today]
        if not due:
            print("No post due today.")
            return
        now = datetime.datetime.now(datetime.timezone.utc)
        history = load(POSTED)
        recent = (now - datetime.timedelta(hours=GAP_HOURS)).isoformat()
        if any(p.get("posted_at", "") > recent for p in history):
            print(f"Posted within the last {GAP_HOURS} hours; next post waits.")
            return
        for p in due:
            if image_problem(p):  # leave it queued and post something else, so one bad item never blocks the feed
                print(f"::warning::Skipping {p.get('id')}: {image_problem(p)}")
        due = pick_order([p for p in due if not image_problem(p)], history, now)
        if not due:
            print("Nothing postable right now (capped kinds or image problems); waiting.")
            return
    post = due[0]
    if image_problem(post):  # only reachable with a manual post_id
        print(f"::warning::Not posting {post['id']}: {image_problem(post)}")
        return
    text = post["text"].strip()
    if len(text) > 300:
        sys.exit(f"Post {post['id']} is {len(text)} characters; Bluesky allows 300.")
    record = {"$type": "app.bsky.feed.post", "text": text, "langs": ["en"],
              "createdAt": datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")}
    facets = link_facets(text)
    raw = text.encode()
    for ln in post.get("links", []):  # {"text": words in the post, "url": where they link}: keeps long URLs out of the 300 characters
        i = raw.find(ln["text"].encode())
        if i >= 0:
            facets.append({"index": {"byteStart": i, "byteEnd": i + len(ln["text"].encode())},
                           "features": [{"$type": "app.bsky.richtext.facet#link", "uri": ln["url"]}]})
    if facets:
        record["facets"] = facets
    if post.get("video"):  # native video: plays in the feed with a thumbnail; the link in the text goes to the live page
        w, h = post.get("aspect", [1920, 1080])
        record["embed"] = {"$type": "app.bsky.embed.video", "video": upload_video(s, post["video"]),
                           "alt": post.get("alt", "")[:1000], "aspectRatio": {"width": w, "height": h}}
    elif post.get("image"):
        w, h = post.get("aspect", [1200, 675])
        try:
            blob = upload_image(s, post["image"])
        except Exception as e:  # keep it queued; exiting cleanly lets the workflow save follows, reposts and replies
            print(f"::warning::Image upload failed for {post['id']}, will retry next run: {e}")
            return
        record["embed"] = {"$type": "app.bsky.embed.images", "images": [
            {"image": blob, "alt": post["alt"][:2000], "aspectRatio": {"width": w, "height": h}}]}
    if post.get("quote"):  # quote post; a card or video, if any, is shown with the quoted post
        quoted = quote_embed(post["quote"])
        record["embed"] = ({"$type": "app.bsky.embed.recordWithMedia", "record": quoted, "media": record["embed"]}
                           if "embed" in record else quoted)
    r = call("com.atproto.repo.createRecord",
             {"repo": s["did"], "collection": "app.bsky.feed.post", "record": record}, s["accessJwt"])
    rkey = r["uri"].rsplit("/", 1)[1]
    url = f"https://bsky.app/profile/{s['handle']}/post/{rkey}"
    queue.remove(post)
    posted = json.load(open(POSTED)) if os.path.exists(POSTED) else []
    if post.get("replaces"):  # new post goes up first, then the unengaged old one comes down
        if replace_old(s, post["replaces"]):
            for p in posted:
                if p.get("url") == post["replaces"]:
                    p["deleted_at"] = record["createdAt"]; p["replaced_by"] = url
    posted.append({**post, "posted_at": record["createdAt"], "url": url})
    json.dump(queue, open(QUEUE, "w"), indent=2)
    json.dump(posted, open(POSTED, "w"), indent=2)
    print("Posted:", url)


if __name__ == "__main__":
    main()
