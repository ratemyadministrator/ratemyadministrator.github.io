"""Send queued outreach emails from the private Supabase table email_outbox through Gmail SMTP.

Why: Claude's Gmail connector rewrites every link into a google.com/url redirect. Sending through
Gmail directly (with an App Password) keeps links exactly as written. Sent mail still lands in the
project account's Sent folder, so replies thread normally.

Needs secrets SUPABASE_URL, SUPABASE_SECRET_KEY (service key; the table has no public access) and
GMAIL_APP_PASSWORD. Run by .github/workflows/send-outbox.yml. Prints counts only, never addresses,
because Actions logs on a public repository are public.
"""
import datetime, email.utils, json, os, re, smtplib, sys, urllib.parse, urllib.request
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


def main():
    pw = os.environ.get("GMAIL_APP_PASSWORD", "").replace(" ", "")
    if not pw:
        print("GMAIL_APP_PASSWORD not set; nothing sent.")
        return
    now = urllib.parse.quote(datetime.datetime.now(datetime.timezone.utc).isoformat())
    rows = rest("GET", f"email_outbox?select=*&sent_at=is.null&attempts=lt.3&send_after=lte.{now}"
                       f"&order=send_after.asc&limit={MAX_PER_RUN}") or []
    if not rows:
        print("Outbox empty.")
        return
    sent = failed = 0
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as smtp:
        smtp.login(ACCOUNT, pw)
        for r in rows:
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
    print(f"sent {sent}, failed {failed}")
    if failed and not sent:
        sys.exit(1)


if __name__ == "__main__":
    main()
