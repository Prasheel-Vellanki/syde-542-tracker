"""Watch a UWaterloo Schedule of Classes section for seats actually open to you."""
import json, os, re, smtplib, ssl, sys, urllib.error, urllib.request
from email.message import EmailMessage
from pathlib import Path
from bs4 import BeautifulSoup

URL = ("https://classes.uwaterloo.ca/cgi-bin/cgiwrap/infocour/salook.pl"
       "?level=under&sess=1271&subject=SYDE&cournum=542")
SECTION = "LEC 001"
STATE = Path("state.json")


def to_int(s):
    m = re.search(r"\d+", s or "")
    return int(m.group()) if m else 0


def parse(html):
    soup = BeautifulSoup(html, "html.parser")
    sec, reserves, in_sec = None, [], False
    for tr in soup.find_all("tr"):
        if tr.find("table"):          # skip wrapper rows around nested tables
            continue
        tds = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        if len(tds) >= 10 and re.match(r"[A-Z]{3} \d{3}", tds[1]):
            in_sec = tds[1] == SECTION
            if in_sec:
                sec = {"cap": to_int(tds[6]), "tot": to_int(tds[7]),
                       "wait_cap": to_int(tds[8]), "wait_tot": to_int(tds[9])}
        elif in_sec and tds and tds[0].startswith("Reserve:"):
            reserves.append({"name": tds[0][len("Reserve:"):].strip(),
                             "cap": to_int(tds[1]), "tot": to_int(tds[2])})
    return sec, reserves


def open_seats(sec, reserves):
    unfilled_reserved = sum(max(r["cap"] - r["tot"], 0) for r in reserves)
    return (sec["cap"] - sec["tot"]) - unfilled_reserved


def fetch(url):
    """Fetch the public schedule page. Try normal SSL verification first; if the
    server's certificate chain is incomplete (common on this host), retry without
    verification. Safe here: public read-only data, no credentials sent."""
    def get(context=None):
        with urllib.request.urlopen(url, timeout=30, context=context) as r:
            return r.read().decode("utf-8", "replace")
    try:
        return get()
    except urllib.error.URLError as e:
        if not isinstance(e.reason, ssl.SSLCertVerificationError):
            raise
        print("WARNING: certificate verification failed; retrying unverified "
              "(public read-only page, no credentials involved).")
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return get(ctx)


def describe(state):
    s, rs = state["sec"], state["reserves"]
    lines = [f"{SECTION}: {s['tot']}/{s['cap']} enrolled, "
             f"waitlist {s['wait_tot']}/{s['wait_cap']}, "
             f"{state['open']} open to non-reserve students."]
    lines += [f"  {r['name']}: {r['tot']}/{r['cap']}" for r in rs] or ["  (no reserve rows)"]
    return "\n".join(lines)


def notify(title, msg):
    print(f"NOTIFY: {title}\n{msg}")
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASSWORD")
    if not (user and password):
        print("SMTP_USER / SMTP_PASSWORD not set; skipping email.")
        return
    email = EmailMessage()
    email["Subject"] = title
    email["From"] = user
    email["To"] = os.environ.get("EMAIL_TO") or user
    email.set_content(msg + f"\n\nQuest: https://quest.pecs.uwaterloo.ca/\nPage: {URL}")
    host = os.environ.get("SMTP_HOST", "smtp.gmail.com")
    with smtplib.SMTP_SSL(host, 465, timeout=30) as s:
        s.login(user, password)
        s.send_message(email)


def main():
    if len(sys.argv) > 1:                      # local testing with saved HTML
        html = Path(sys.argv[1]).read_text()
    else:
        html = fetch(URL)

    sec, reserves = parse(html)
    if sec is None:
        print(f"Could not find {SECTION}; page format may have changed.")
        sys.exit(1)                            # makes the Actions run show as failed

    now = {"open": open_seats(sec, reserves), "sec": sec, "reserves": reserves}
    old = json.loads(STATE.read_text()) if STATE.exists() else None
    summary = describe(now)
    print(summary)

    if old is None:
        notify("SYDE 542 monitor started", summary)
    elif now["sec"] != old["sec"] or now["reserves"] != old["reserves"]:
        # Any change at all: enrollment, caps, waitlist, or reserve rows
        # added/removed/edited. Go check Quest manually.
        title = ("SYDE 542: seat may be open!" if now["open"] > 0
                 else "SYDE 542: enrollment changed, check Quest")
        notify(title, f"NOW:\n{summary}\n\nBEFORE:\n{describe(old)}")

    STATE.write_text(json.dumps(now, indent=2))


if __name__ == "__main__":
    main()