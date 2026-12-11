"""Send queued outreach emails from the private Supabase table email_outbox through Gmail SMTP.

Why: Claude's Gmail connector rewrites every link into a google.com/url redirect. Sending through
Gmail directly (with an App Password) keeps links exactly as written. Sent mail still lands in the
project account's Sent folder, so replies thread normally.

Needs secrets SUPABASE_URL, SUPABASE_SECRET_KEY (service key; the table has no public access) and
GMAIL_APP_PASSWORD. Run by .github/workflows/send-outbox.yml. Prints counts only, never addresses,
because Actions logs on a public repository are public.
"""
import datetime, email, email.header, email.utils, imaplib, json, os, re, smtplib, sys, urllib.error, urllib.parse, urllib.request
from email.message import EmailMessage

ACCOUNT = "ratemyadministrators@gmail.com"
FROM = f"Rate My Administrator <{ACCOUNT}>"
MAX_PER_RUN = 15


def rest(method, path, body=None):
    url = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/" + path
    key = os.environ["SUPABASE_SECRET_KEY"]
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"apikey": key, "Authorization": f"Bearer {key}",
                                          "Content-Type": "application/json", "Prefer": "return=minimal"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def plain(html):
    """Fallback text: keep link targets visible, drop tags."""
    t = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', r"\2 (\1)", html, flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>|</p>|</li>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def broken_links(html):
    """Our own site links must resolve before an email goes out."""
    bad = []
    for url in set(re.findall(r'https://ratemyadministrator\.github\.io[^"\'<>\s]*', html)):
        try:
            urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=20).close()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                bad.append(url)
        except Exception:
            pass
    return bad


def one_line(v):
    """Header values from IMAP can be folded over several lines; headers we send must be one line."""
    return " ".join(str(v or "").split())


def find_original(imap, to_addr):
    """For in_reply_to='lookup': our first email to this address in Sent -> (Message-ID, subject)."""
    imap.select('"[Gmail]/Sent Mail"', readonly=True)
    _, data = imap.search(None, "TO", f'"{to_addr}"')
    for num in (data[0].split() if data and data[0] else []):
        _, msg = imap.fetch(num, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID SUBJECT TO)])")
        h = email.message_from_bytes(msg[0][1])
        subj = str(email.header.make_header(email.header.decode_header(h.get("Subject", ""))))
        if h.get("Message-ID") and "daily report" not in subj.lower():
            return one_line(h["Message-ID"]), one_line(subj)
    return None, None


def main():
    pw = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not pw:
        print("GMAIL_APP_PASSWORD not set; nothing sent.")
        return
    # Only send in reading hours: 8 AM to 6 PM Pacific (emails sent at dawn get buried).
    from zoneinfo import ZoneInfo
    hour = datetime.datetime.now(ZoneInfo("America/Los_Angeles")).hour
    if not (8 <= hour < 18) and os.environ.get("FORCE_SEND") != "1":
        print(f"Outside sending hours ({hour}:00 Pacific); waiting.")
        return
    now = urllib.parse.quote(datetime.datetime.now(datetime.timezone.utc).isoformat())
    rows = rest("GET", f"email_outbox?select=*&sent_at=is.null&attempts=lt.3&send_after=lte.{now}"
                       f"&order=send_after.asc&limit={MAX_PER_RUN}") or []
    if not rows:
        print("Outbox empty.")
        return
    sent = failed = held = 0
    imap = None
    if any(r.get("in_reply_to") == "lookup" for r in rows):
        imap = imaplib.IMAP4_SSL("imap.gmail.com")
        imap.login(ACCOUNT, pw)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as smtp:
        smtp.login(ACCOUNT, pw)
        for r in rows:
            r["subject"], r["in_reply_to"] = one_line(r["subject"]), one_line(r.get("in_reply_to")) or None
            bad = broken_links(r["html"])
            if bad:
                # A college page that isn't built yet: wait a day and check again (up to a week), don't fail the run.
                created = datetime.datetime.fromisoformat(r["created_at"].replace("Z", "+00:00"))
                too_old = datetime.datetime.now(datetime.timezone.utc) - created > datetime.timedelta(days=7)
                later = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=1)).isoformat()
                rest("PATCH", f"email_outbox?id=eq.{r['id']}", {"attempts": 3 if too_old else r["attempts"], "send_after": later,
                                                               "error": ("gave up, link still missing: " if too_old else "waiting for page: ") + ", ".join(bad)[:380]})
                held += 1
                continue
            if r.get("in_reply_to") == "lookup":
                mid0, subj0 = find_original(imap, r["to_email"])
                if not mid0:
                    rest("PATCH", f"email_outbox?id=eq.{r['id']}", {"attempts": 3, "error": "original email not found in Sent"})
                    failed += 1
                    continue
                r["in_reply_to"] = mid0
                if not r["subject"] or r["subject"] in ("Re:", "Re: (original)"):
                    r["subject"] = subj0 if subj0.lower().startswith("re:") else "Re: " + subj0
                rest("PATCH", f"email_outbox?id=eq.{r['id']}", {"in_reply_to": mid0, "subject": r["subject"]})
            msg = EmailMessage()
            msg["From"], msg["To"], msg["Subject"] = FROM, r["to_email"], r["subject"]
            msg["Date"] = email.utils.formatdate(localtime=False)
            mid = email.utils.make_msgid(domain="gmail.com")
            msg["Message-ID"] = mid
            if r.get("in_reply_to"):
                msg["In-Reply-To"] = r["in_reply_to"]
                msg["References"] = r["in_reply_to"]
            msg.set_content(r.get("text_body") or plain(r["html"]))
            msg.add_alternative(r["html"], subtype="html")
            try:
                smtp.send_message(msg)
                rest("PATCH", f"email_outbox?id=eq.{r['id']}",
                     {"sent_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "message_id": mid, "error": None})
                sent += 1
            except Exception as e:
                rest("PATCH", f"email_outbox?id=eq.{r['id']}", {"attempts": r["attempts"] + 1, "error": str(e)[:500]})
                failed += 1
    if imap:
        imap.logout()
    print(f"sent {sent}, failed {failed}, waiting for pages {held}")
    if failed and not sent:
        sys.exit(1)


if __name__ == "__main__":
    main()
