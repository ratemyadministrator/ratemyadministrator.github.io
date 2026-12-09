"""End-to-end check of the live site in real browsers (Chromium and iPhone Safari/WebKit).

Walks the review form like a visitor: pick a college, pick an administrator, rate, write, submit.
The final save request to the reviews table is intercepted and answered locally, so NO review
is ever written. Prints what happened at each step plus any page errors, and saves the captured
request body to site_check_payload.json so it can be validated against the database separately.
"""
import json, sys
from playwright.sync_api import sync_playwright

SITE = "https://ratemyadministrator.github.io/"
INST = "c-ca-southwestern-college"
results = {}


def run(p, name, launcher, device):
    out = {"steps": [], "errors": [], "payload": None}
    b = launcher.launch()
    ctx = b.new_context(**device)
    pg = ctx.new_page()
    pg.on("pageerror", lambda e: out["errors"].append("pageerror: " + str(e)[:200]))
    pg.on("console", lambda m: out["errors"].append("console: " + m.text[:200]) if m.type == "error" else None)

    def intercept(route):
        req = route.request
        if req.method == "POST":
            out["payload"] = req.post_data_json
            route.fulfill(status=201, headers={"content-type": "application/vnd.pgrst.object+json"},
                          body=json.dumps({"id": "00000000-0000-0000-0000-000000000000"}))
        else:
            route.continue_()
    pg.route("**/rest/v1/reviews*", intercept)
    step = lambda s: out["steps"].append(s)
    try:
        pg.goto(SITE, wait_until="load", timeout=60000); pg.wait_for_timeout(2500)
        step("loaded home")
        if pg.locator("#skip-intro").is_visible():
            pg.click("#skip-intro"); step("skipped intro video")
        pg.wait_for_timeout(1500)
        step("home is institutions: " + str(pg.locator("#v-institutions").is_visible()))
        step("stats: " + pg.locator(".statline").first.inner_text().replace("\n", " "))
        pg.fill("#in-q", "Southwestern College"); pg.wait_for_timeout(700)
        pg.locator(f'[data-inst="{INST}"]').first.click(); step("opened college page")
        pg.wait_for_selector('[data-act="rate-here"]', timeout=20000)
        pg.click('[data-act="rate-here"]'); step("tapped Rate or add an administrator")
        pg.wait_for_selector("[data-pick-admin]", timeout=20000)
        n = pg.locator("[data-pick-admin]").count(); step(f"admin list loaded ({n})")
        pg.locator("[data-pick-admin]").first.click(); step("picked admin")
        pg.wait_for_selector('.star[data-n="3"]', timeout=10000)
        metrics = pg.eval_on_selector_all('.star[data-n="3"]', "els => els.map(e => e.dataset.m)")
        for m in metrics:
            pg.click(f'.star[data-m="{m}"][data-n="3"]')
        step(f"rated {len(metrics)} areas")
        pg.locator(".verdict").first.click(); step("verdict chosen")
        pg.fill("#rv-text", "Site check: this is an automated test of the review form. It is never saved.")
        pg.click("#rv-submit"); pg.wait_for_timeout(3000)
        errtxt = pg.locator("#rv-err").inner_text().strip()
        step("form error: " + (errtxt or "none"))
        step("submit request captured" if out["payload"] else "NO submit request was made")
        step("ended on view: " + pg.evaluate("location.hash"))
        pg.screenshot(path=f"site_check_{name}.png", full_page=False)
    except Exception as e:
        out["errors"].append("test stopped: " + str(e)[:300])
        try: pg.screenshot(path=f"site_check_{name}_fail.png")
        except Exception: pass
    b.close()
    return out


with sync_playwright() as p:
    results["desktop_chrome"] = run(p, "chrome", p.chromium, {"viewport": {"width": 1280, "height": 900}})
    results["iphone_safari"] = run(p, "iphone", p.webkit, dict(p.devices["iPhone 13"]))
    results["android_chrome"] = run(p, "android", p.chromium, dict(p.devices["Pixel 7"]))

for k, v in results.items():
    print(f"== {k}")
    for s in v["steps"]: print("  -", s)
    for e in v["errors"]: print("  !", e)
payload = next((v["payload"] for v in results.values() if v["payload"]), None)
json.dump(payload, open("site_check_payload.json", "w"), indent=1)
print("PAYLOAD", json.dumps(payload))
