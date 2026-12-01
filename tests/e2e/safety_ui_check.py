"""Manual browser check of the simulator SCREENS (/safety-simulator): trainer and trainee, desktop and VR.

Not part of pytest: needs Chrome and a running backend (see safety_player_check.py for setup).

  python tests/e2e/safety_ui_check.py --admin <ADMIN_TOKEN> [--base http://127.0.0.1:8770] [--out /tmp]
        [--iwer /tmp/iwer/node_modules/iwer/build/iwer.min.js]

It creates its own organisation, a trainer and two trainees, then:
  desktop  trainer previews a room in 3D and assigns it -> trainee: select before Start is refused, Start,
           one wrong pick (-penalty + feedback), a hint, all steps -> Passed -> trainer reviews and exports JSON
  VR       (Meta IWER, Quest 3) second trainee: Enter VR starts the attempt, every step with the controller
           trigger, the result stays in the headset until VR is left, then the scorecard opens
"""
import argparse
import asyncio
import json
import urllib.request
from pathlib import Path
from uuid import uuid4

from playwright.async_api import async_playwright

ROOM_ID = "loto-conveyor"
ROOM = json.loads((Path(__file__).resolve().parents[2] / "backend/packs/safety_simulator/rooms" / ROOM_ID / "room.json").read_text())
LABEL = {o["id"]: o["label"] for o in ROOM["scene"]["objects"]}
POS = {o["id"]: o["position"] for o in ROOM["scene"]["objects"]}
WRONG = next(o["id"] for o in ROOM["scene"]["objects"] if o.get("interactive", True) and o["id"] != ROOM["steps"][0]["target"])
ARGS = ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--no-proxy-server"]
AIM = """async ([x, y, z, sx, sz]) => { const THREE = await import('three');
  const c = window.__dev.controllers.right, o = new THREE.Vector3(0.2, 1.3, -0.3), from = o.clone().add(new THREE.Vector3(sx, 0, sz));
  const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0,0,-1), new THREE.Vector3(x,y,z).sub(from).normalize());
  c.position.set(o.x, o.y, o.z); c.quaternion.set(q.x, q.y, q.z, q.w); }"""


def setup(base, admin):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    h = {"X-VR-Token": admin, "Content-Type": "application/json"}

    def call(method, path, body):
        return json.loads(op.open(urllib.request.Request(base + path, method=method, headers=h,
                                                         data=json.dumps(body).encode())).read())
    org = "ui-check-" + uuid4().hex[:8]
    call("POST", "/api/core/tenants", {"id": org, "name": org})
    call("PUT", f"/api/core/tenants/{org}/packs/safety_simulator", {"enabled": True})
    keys = {}
    for role, name, scope in (("trainer", "Trainer Tina", "train"), ("desk", "Asha Desktop", "practice"),
                              ("vr", "Ravi Headset", "practice")):
        keys[role] = call("POST", "/api/core/keys", {"tenant_id": org, "name": name,
                                                      "scopes": ["safety_simulator:" + scope]})["secret"]
    return keys


async def signin(browser, base, key, iwer=None):
    page = await browser.new_page(viewport={"width": 1280, "height": 900})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    if iwer:
        async def inject(route):
            r = await route.fetch()
            html = (await r.text()).replace("<head>", "<head><script src='/__iwer.js'></script><script>"
                                            "window.__dev=new IWER.XRDevice(IWER.metaQuest3);window.__dev.installRuntime();</script>", 1)
            await route.fulfill(response=r, body=html)
        await page.route(base + "/safety-simulator", inject)
        await page.route(base + "/__iwer.js", lambda r: r.fulfill(status=200, content_type="text/javascript", body=iwer))
    await page.goto(base + "/safety-simulator")
    await page.fill("#key", key)
    await page.click("#sign-in button")
    await page.wait_for_selector("#work section")
    return page, errors


def check(ok, text, failures):
    print(("  ok    " if ok else "  FAIL  ") + text)
    if not ok:
        failures.append(text)


async def assign(t, trainee):
    await t.get_by_role("tab", name="Rooms").click()
    await t.wait_for_selector("text=Training rooms")
    await t.locator("article", has_text=ROOM["title"]).get_by_role("button", name="Assign").click()
    await t.select_option("select", label=trainee)
    await t.get_by_role("button", name="Assign room").click()
    await t.wait_for_selector("text=Assignments")


async def main(a):
    keys, out, failures = setup(a.base, a.admin), Path(a.out), []
    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=a.chrome, args=ARGS)
        print("desktop")
        t, terr = await signin(browser, a.base, keys["trainer"])
        await t.locator("article", has_text=ROOM["title"]).get_by_role("button", name="Preview in 3D").click()
        await t.wait_for_selector(".stage canvas")
        check(await t.locator("ol.procedure li").count() == len(ROOM["steps"]), "trainer preview lists every step", failures)
        await assign(t, "Asha Desktop")
        await t.screenshot(path=str(out / "ui_trainer.png"), full_page=True)
        s, serr = await signin(browser, a.base, keys["desk"])
        await s.get_by_role("button", name="Open room").click()
        await s.wait_for_selector(".stage canvas")
        await s.get_by_text("Choose an object from a list instead").click()
        pick = lambda oid: s.get_by_role("button", name=LABEL[oid], exact=True).click()  # noqa: E731
        await pick(WRONG)
        await s.wait_for_timeout(300)
        check("Start" in (await s.text_content(".said")), "selecting before Start is refused", failures)
        await s.get_by_role("button", name="Start", exact=True).click()
        await s.wait_for_timeout(400)
        await pick(WRONG)
        await s.wait_for_timeout(500)
        score = int(await s.locator(".meters strong").nth(0).text_content())
        check(score == ROOM["scoring"]["start"] - ROOM["scoring"]["penalty"], f"wrong pick costs the penalty (score {score})", failures)
        for st in ROOM["steps"]:
            if st.get("hint") and await s.get_by_role("button", name="Show a hint").count():
                await s.get_by_role("button", name="Show a hint").click()
                await s.wait_for_timeout(300)
                check(st["hint"] in (await s.text_content(".said")), f"hint of step '{st['id']}' shown", failures)
            await pick(st["target"])
            await s.wait_for_timeout(500)
        await s.wait_for_selector("text=Every choice, in order", timeout=10000)
        check(await s.locator(".verdict").text_content() == "Passed", "trainee finishes and sees Passed", failures)
        await s.screenshot(path=str(out / "ui_trainee_result.png"), full_page=True)
        await t.get_by_role("tab", name="Assignments").click()
        await t.wait_for_selector("text=Open scorecard")
        check(await t.locator(".count").text_content() == "1", "trainer sees 1 scorecard to review", failures)
        await t.get_by_role("button", name="Open scorecard").first.click()
        await t.select_option("select", "ready_for_supervised_practice")
        await t.fill("textarea", "UI check")
        await t.get_by_role("button", name="Save review").click()
        await t.wait_for_selector("text=Trainer review")
        async with t.expect_download() as d:
            await t.get_by_role("button", name="Export scorecard (JSON)").click()
        card = json.loads(Path(await (await d.value).path()).read_text())
        check(card["review"]["note"] == "UI check" and card["passed"] is True, "trainer review saved and exported", failures)
        failures += [f"page error: {e}" for e in terr + serr]

        iwer = Path(a.iwer)
        if not iwer.exists():
            print(f"VR check skipped: {iwer} not found")
        else:
            print("VR (emulated Quest 3)")
            await assign(t, "Ravi Headset")
            vr_browser = await p.chromium.launch(executable_path=a.chrome, args=ARGS + ["--disable-features=WebXR,WebXRIncubations"])
            v, verr = await signin(vr_browser, a.base, keys["vr"], iwer.read_text())
            await v.get_by_role("button", name="Open room").click()
            await v.wait_for_selector(".stage canvas")
            await v.get_by_role("button", name="Enter VR").click()
            await v.wait_for_timeout(1500)
            check((await v.text_content(".now p")) == ROOM["steps"][0]["instruction"], "entering VR starts the attempt", failures)
            sx, sz = ROOM["scene"]["spawn"]["position"][0], ROOM["scene"]["spawn"]["position"][2]
            for n, st in enumerate(ROOM["steps"], 1):
                await v.evaluate(AIM, [*POS[st["target"]], sx, sz])
                await v.wait_for_timeout(400)
                await v.evaluate("window.__dev.controllers.right.updateButtonValue('trigger', 1)")
                await v.wait_for_timeout(250)
                await v.evaluate("window.__dev.controllers.right.updateButtonValue('trigger', 0)")
                await v.wait_for_timeout(600)
            await v.wait_for_timeout(1200)
            check(await v.locator("text=Every choice, in order").count() == 0, "result stays in the headset", failures)
            await v.screenshot(path=str(out / "ui_vr_result.png"))
            await v.evaluate("[...document.querySelectorAll('.stage-bar button')].find(b => b.textContent === 'Enter VR').click()")
            await v.wait_for_selector("text=Every choice, in order", timeout=8000)
            check(await v.locator(".verdict").text_content() == "Passed", "leaving VR opens the scorecard: Passed", failures)
            failures += [f"VR page error: {e}" for e in verr]
            await vr_browser.close()
        await browser.close()
    print("screenshots in", out)
    print("RESULT:", "OK" if not failures else "FAILED\n  " + "\n  ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--admin", required=True)
    ap.add_argument("--base", default="http://127.0.0.1:8770")
    ap.add_argument("--chrome", default="/usr/bin/google-chrome")
    ap.add_argument("--iwer", default="/tmp/iwer/node_modules/iwer/build/iwer.min.js")
    ap.add_argument("--out", default="/tmp")
    raise SystemExit(asyncio.run(main(ap.parse_args())))
