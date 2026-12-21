"""Build and email the Rate My Administrator daily report with no AI involved.

Sources:
- Supabase (service key): reviews, admins, reports, fill requests, outbox, daily_visits,
  fetch_queue, and run_notes (what the daily Claude run did and anything that needs Andy).
- The repo's social/ files: Bluesky followers, posts and per-post/per-reply engagement.
- The project Gmail inbox over IMAP: new human replies (sender name and subject only).

Sends one HTML email to the project inbox through Gmail SMTP. Prints counts only, never
addresses or message content, because Actions logs on a public repository are public.
Needs SUPABASE_URL, SUPABASE_SECRET_KEY, GMAIL_APP_PASSWORD.
"""
import datetime as dt, email, email.header, email.utils, html, imaplib, json, os, smtplib, urllib.parse, urllib.request
from email.message import EmailMessage
from zoneinfo import ZoneInfo

ACCOUNT = "ratemyadministrators@gmail.com"
PT = ZoneInfo("America/Los_Angeles")
NOW = dt.datetime.now(dt.timezone.utc)
DAY_AGO, WEEK_AGO = NOW - dt.timedelta(days=1), NOW - dt.timedelta(days=7)
SKIP_SENDERS = ("noreply", "no-reply", "notifications", "mailer-daemon", "bsky", "google.com", "github.com", ACCOUNT)


def q(ts):
    return urllib.parse.quote(ts.isoformat())


def rest(path, count=False):
    url = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/" + path
    key = os.environ["SUPABASE_SECRET_KEY"]
    h = {"apikey": key, "Authorization": f"Bearer {key}"}
    if count:
        h.update({"Prefer": "count=exact", "Range": "0-0"})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r:
        if count:
            return int(r.headers.get("Content-Range", "*/0").split("/")[-1] or 0)
        return json.loads(r.read() or b"[]")


def safe(fn, default):
    try:
        return fn()
    except Exception as e:
        print(f"warning: {type(e).__name__}")
        return default


def load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    except Exception:
        return None


def pt(ts):
    return ts.astimezone(PT).strftime("%-I:%M %p") if ts else ""


E = html.escape
CELL = "border:1px solid #ddd;padding:6px;text-align:left;vertical-align:top"


def table(head, rows):
    if not rows:
        return "<p style='color:#666'>None.</p>"
    h = "".join(f"<th style='{CELL};background:#f3f3f3'>{E(c)}</th>" for c in head)
    b = "".join("<tr>" + "".join(f"<td style='{CELL}'>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table style='border-collapse:collapse;font-size:14px;margin:6px 0 14px'><tr>{h}</tr>{b}</table>"


def link(text, url):
    return f"<a href='{E(url)}'>{E(text)}</a>" if url else E(text)


def bullets(items):
    return "<ul style='margin:4px 0 14px'>" + "".join(f"<li>{i}</li>" for i in items) + "</ul>" if items else "<p style='color:#666'>None.</p>"


def decode(v):
    try:
        return str(email.header.make_header(email.header.decode_header(v or "")))
    except Exception:
        return v or ""


def inbox_replies(pw):
    """New messages from people (not notifications) in the last day: sender name and subject."""
    out = []
    m = imaplib.IMAP4_SSL("imap.gmail.com")
    m.login(ACCOUNT, pw)
    m.select("INBOX", readonly=True)
    since = (NOW - dt.timedelta(days=1)).strftime("%d-%b-%Y")
    _, data = m.search(None, f'(SINCE "{since}")')
    for num in (data[0].split() if data and data[0] else [])[-50:]:
        _, msg = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
        h = email.message_from_bytes(msg[0][1])
        name, addr = email.utils.parseaddr(decode(h.get("From")))
        when = safe(lambda: email.utils.parsedate_to_datetime(h.get("Date")).astimezone(dt.timezone.utc), None)
        if not addr or any(s in addr.lower() for s in SKIP_SENDERS) or (when and when < DAY_AGO):
            continue
        out.append((name or addr.split("@")[-1], addr.split("@")[-1], decode(h.get("Subject"))))
    m.logout()
    return out


def main():
    pw = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    today_pt = NOW.astimezone(PT).date()
    yday_pt = today_pt - dt.timedelta(days=1)

    # --- Supabase numbers
    n = lambda p: safe(lambda: rest(p, count=True), None)
    reviews_total = n("reviews?select=id")
    reviews_visible = n("reviews?select=id&hidden=is.false")
    reviews_24h = n(f"reviews?select=id&created_at=gte.{q(DAY_AGO)}")
    reviews_7d = n(f"reviews?select=id&created_at=gte.{q(WEEK_AGO)}")
    reported = n("reviews?select=id&report_count=gt.0&hidden=is.false")
    qv_total = n("quick_votes?select=id")
    qv_24h = n(f"quick_votes?select=id&created_at=gte.{q(DAY_AGO)}")
    admins = n("admins?select=id&status=eq.active")
    fills_open = n("fill_requests?select=id&done_at=is.null")
    sent_24h = safe(lambda: rest(f"email_outbox?select=subject,to_email,sent_at,in_reply_to&sent_at=gte.{q(DAY_AGO)}&order=sent_at"), [])
    queued = n("email_outbox?select=id&sent_at=is.null&attempts=lt.3")
    errors = safe(lambda: rest("email_outbox?select=subject,error,attempts&sent_at=is.null&error=not.is.null"), [])
    visits = {r["day"]: r["loads"] for r in safe(lambda: rest(f"daily_visits?select=day,loads&day=gte.{today_pt - dt.timedelta(days=7)}"), [])}
    fetch_pending = n("fetch_queue?select=id&fetched_at=is.null")
    fetch_done = n(f"fetch_queue?select=id&fetched_at=gte.{q(DAY_AGO)}")
    funnel_rows = safe(lambda: rest(f"funnel_daily?select=day,step,n&day=gte.{today_pt - dt.timedelta(days=7)}"), [])
    college_rows = safe(lambda: rest(f"college_daily?select=day,inst_id,opened,rate_taps&day=gte.{today_pt - dt.timedelta(days=7)}"), [])
    review_insts = safe(lambda: rest(f"reviews?select=inst_id,created_at&created_at=gte.{q(WEEK_AGO)}"), [])
    notes = safe(lambda: rest(f"run_notes?select=section,note,created_at&created_at=gte.{q(NOW - dt.timedelta(hours=26))}&order=id"), [])

    # --- Bluesky, from the repo
    stats = load("social/stats.json", {}).get("history", [])
    last = stats[-1] if stats else {}
    prev = next((s for s in reversed(stats) if (parse_ts(s.get("at", "") + "Z") or NOW) <= DAY_AGO), stats[0] if stats else {})
    followers, follower_change = last.get("followers"), (last.get("followers") or 0) - (prev.get("followers") or 0)
    new_followers = sorted({h for s in stats if (parse_ts(s.get("at", "") + "Z") or DAY_AGO) > DAY_AGO for h in s.get("new_followers", [])})
    eng = load("social/engagement.json", {}).get("items", {})
    posted = load("social/posted.json", [])
    posts_yday = [p for p in posted if parse_ts(p.get("posted_at", "")) and parse_ts(p["posted_at"]).astimezone(PT).date() == yday_pt]
    recent = [v for v in eng.values() if (parse_ts(v.get("at", "")) or WEEK_AGO) > DAY_AGO]
    week = [v for v in eng.values() if (parse_ts(v.get("at", "")) or WEEK_AGO) > WEEK_AGO]

    # --- Inbox
    replies = safe(lambda: inbox_replies(pw), None) if pw else None

    # --- Build
    attention = [E(x["note"]) for x in notes if x["section"] == "attention"]
    if errors:
        attention.append(f"{len(errors)} outreach email(s) failed to send (see Outreach).")
    parts = []
    if attention:
        parts.append("<h3 style='color:#b00020'>Needs your attention</h3>" + bullets(attention))

    fmt = lambda v: "n/a" if v is None else str(v)
    glance = [
        ("Reviews", f"{fmt(reviews_total)} total ({fmt(reviews_visible)} visible) · {fmt(reviews_24h)} new today · {fmt(reviews_7d)} this week"),
        ("One-tap votes", f"{fmt(qv_total)} total · {fmt(qv_24h)} new today"),
        ("Reported reviews", fmt(reported)),
        ("Site visits", f"{visits.get(str(yday_pt), 0)} yesterday · {visits.get(str(today_pt), 0)} so far today · {sum(visits.values())} in 7 days"),
        ("Directory listings", fmt(admins) + (f" · {fills_open} fill requests open" if fills_open else "")),
        ("Bluesky followers", f"{fmt(followers)} ({follower_change:+d} today)" if followers is not None else "n/a"),
        ("Posts yesterday", f"{len(posts_yday)} (target 2)"),
        ("Emails sent (24h)", f"{len(sent_24h)} · {fmt(queued)} queued"),
        ("Replies received", "n/a (inbox not reachable)" if replies is None else str(len(replies))),
    ]
    parts.append("<h3>At a glance</h3>" + table(["", ""], [(f"<b>{E(a)}</b>", E(b)) for a, b in glance]))

    # Review funnel (how far visitors get in the review form)
    order = [("open_submit", "Opened the review form"), ("pick_college", "Picked a college"), ("pick_admin", "Picked a person"),
             ("first_rating", "Gave a first rating"), ("start_text", "Started writing"), ("submit_click", "Tapped Submit"),
             ("blocked_pick", "Stopped: no college/person"), ("blocked_scores", "Stopped: ratings not finished"), ("blocked_three", "Stopped: fewer than 3 star ratings"), ("blocked_verdict", "Stopped: renewal question skipped"), ("blocked_text", "Stopped: review text too short"), ("quick_vote", "One-tap renewal vote"), ("submit_ok", "Review saved"), ("submit_error", "Save failed (error)"), ("view_person", "Read someone's page"),
             ("open_institutions", "Browsed colleges")]
    fy = {r["step"]: r["n"] for r in funnel_rows if r["day"] == str(yday_pt)}
    fw = {}
    for r in funnel_rows:
        fw[r["step"]] = fw.get(r["step"], 0) + r["n"]
    if funnel_rows:
        parts.append("<h3>Review funnel (visitors, not bots)</h3>" + table(["Step", "Yesterday", "Last 7 days"],
                     [(E(lbl), fy.get(k, 0), fw.get(k, 0)) for k, lbl in order]))

    # Which colleges people opened (counts only)
    if college_rows:
        try:
            names = {x[0]: f"{x[1]} ({x[3]})" for x in json.load(open("data/directory.json"))["inst"]}
        except Exception:
            names = {}
        agg = {}
        for r in college_rows:
            a = agg.setdefault(r["inst_id"], [0, 0, 0, 0, 0])
            if r["day"] == str(yday_pt):
                a[0] += r["opened"]; a[1] += r["rate_taps"]
            a[2] += r["opened"]; a[3] += r["rate_taps"]
        for r in review_insts:
            if r.get("inst_id") in agg:
                agg[r["inst_id"]][4] += 1
        top = sorted(agg.items(), key=lambda kv: (-kv[1][0], -kv[1][2]))[:15]
        parts.append("<h3>Colleges people opened (top 15)</h3>" + table(
            ["College", "Opened yesterday", "Tapped Rate yesterday", "Opened 7 days", "Tapped Rate 7 days", "Reviews 7 days"],
            [(E(names.get(k, k)), *v) for k, v in top]))

    # Bluesky
    bs = "<h3>Bluesky</h3><b>Our posts (last day)</b>"
    bs += table(["Time", "Kind", "Post", "Likes", "Reposts", "Replies"],
                [(pt(parse_ts(v["at"])), E(v.get("kind", v["type"])), link(v["text"][:80].replace("\n", " ") + "…", v.get("url")),
                  v.get("like", 0), v.get("repost", 0), v.get("reply", 0)) for v in recent if v["type"] in ("post", "quote")])
    bs += "<b>Our comments on other people's posts (last day)</b>"
    bs += table(["To", "Our comment", "Likes", "Replies"],
                [(E(", ".join(v.get("replied_to") or []) or "?"), link(v["text"][:160].replace("\n", " "), v.get("url")),
                  v.get("like", 0), v.get("reply", 0)) for v in recent if v["type"] == "reply"])
    if week:
        best = max(week, key=lambda v: v.get("like", 0) + 2 * v.get("repost", 0) + 2 * v.get("reply", 0))
        bs += bullets([f"Best this week: {link(best['text'][:80].replace(chr(10), ' ') + '…', best.get('url'))} "
                       f"({best.get('like', 0)} likes, {best.get('repost', 0)} reposts, {best.get('reply', 0)} replies)"]
                      + ([f"New followers: {E(', '.join(new_followers))}"] if new_followers else []))
    parts.append(bs)

    # Outreach
    out = [f"{'Follow-up' if r.get('in_reply_to') else 'New'}: {E(r['subject'])} ({E(r['to_email'].split('@')[-1])})" for r in sent_24h]
    out += [f"Reply from {E(nm)} ({E(dom)}): {E(sub)}" for nm, dom, sub in (replies or [])]
    out += [f"<span style='color:#b00020'>Send error</span>: {E(r['subject'])} — {E((r['error'] or '')[:120])}" for r in errors]
    out += [E(x["note"]) for x in notes if x["section"] == "outreach"]
    parts.append("<h3>Outreach</h3>" + bullets(out))

    labor = [E(x["note"]) for x in notes if x["section"] == "labor"]
    parts.append("<h3>Labor actions</h3>" + (bullets(labor) if labor else "<p>None reported.</p>"))

    site = [E(x["note"]) for x in notes if x["section"] in ("site", "directory", "moderation", "inbox")]
    if fetch_done or fetch_pending:
        site.append(f"Page reader: {fmt(fetch_done)} pages read today, {fmt(fetch_pending)} waiting")
    parts.append("<h3>Site and directory</h3>" + bullets(site))

    plan = [E(x["note"]) for x in notes if x["section"] == "plan"]
    other = [E(f"{x['section']}: {x['note']}") for x in notes
             if x["section"] not in ("attention", "outreach", "labor", "site", "directory", "moderation", "inbox", "plan")]
    parts.append("<h3>Today's plan</h3>" + bullets(plan + other))
    if not notes:
        parts.append("<p style='color:#b00020'>No notes from the daily Claude run in the last day; it may not have run.</p>")

    date_s = today_pt.strftime("%a %b %-d, %Y")
    body = (f"<div style='font-family:Arial,sans-serif;max-width:760px;color:#222'>"
            f"<h2 style='margin:0 0 8px'>RMA daily report · {date_s}</h2>{''.join(parts)}"
            f"<p style='color:#888;font-size:12px'>Built automatically by the GitHub report job.</p></div>")
    subject = ("ACTION NEEDED: " if attention else "") + f"RMA daily report - {today_pt.isoformat()}"

    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = f"Rate My Administrator <{ACCOUNT}>", ACCOUNT, subject
    msg["Date"] = email.utils.formatdate()
    msg.set_content("\n".join(f"{a}: {b}" for a, b in glance) + "\n\nOpen in HTML for the full report.")
    msg.add_alternative(body, subtype="html")
    if os.environ.get("DRY_RUN"):
        open("report_preview.html", "w").write(body)
        print("dry run: wrote report_preview.html")
        return
    if not pw:
        print("GMAIL_APP_PASSWORD not set; report not sent.")
        return
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(ACCOUNT, pw)
        s.send_message(msg)
    print(f"report sent ({len(notes)} notes, attention={bool(attention)})")


if __name__ == "__main__":
    main()
