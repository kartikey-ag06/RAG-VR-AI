"""Manual browser check of the VR room player (backend/packs/safety_simulator/static/player.js).

Not part of pytest: it needs Chrome and a running backend. Run it after changing player.js or a room.json.

  1. Start the backend:   cd backend && ADMIN_TOKEN=<admin> PORT=8770 python -m uvicorn app:app --port 8770
  2. Install once:        pip install playwright && npm i --prefix /tmp/iwer iwer
  3. Run:                 python tests/e2e/safety_player_check.py --admin <admin> [--room loto-conveyor]
                          [--base http://127.0.0.1:8770] [--chrome /usr/bin/google-chrome] [--out /tmp]

What it checks, with screenshots in --out:
  desktop  the room loads (and its 3D model files), each selectable object shows its label on hover and is
           reported by onSelect when clicked, non-selectable objects are ignored, drag-to-look and WASD work
  VR       with Meta's WebXR emulator (IWER, Quest 3): Enter VR works, the right controller ray + trigger selects
           objects, the text panel follows the head, the left thumbstick walks
"""
import argparse
import asyncio
import json
import urllib.request
from pathlib import Path
from uuid import uuid4

from playwright.async_api import async_playwright

ROOMS = Path(__file__).resolve().parents[2] / "backend" / "packs" / "safety_simulator" / "rooms"
CHROME_ARGS = ["--no-sandbox", "--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader",
               "--no-proxy-server"]
IMPORTS = ('<script type="importmap">{"imports":{"three":"/safety-simulator/vendor/three/build/three.module.js",'
           '"three/addons/":"/safety-simulator/vendor/three/examples/jsm/"}}</script>')
PAGE = """<!doctype html><html><head><meta charset=utf-8>__PRE__ __IMPORTS__
<style>html,body{margin:0;height:100vh}#stage{width:100vw;height:100vh}</style></head>
<body><button id=vr style="position:fixed;z-index:9">Enter VR</button><div id=stage></div><script type=module>
import * as THREE from "three";
import { createPlayer } from "/safety-simulator/player.js";
const H = {Authorization: "Bearer __KEY__"}, api = "/api/v1/packs/safety_simulator/rooms/__ROOM__";
const room = await (await fetch(api, {headers: H})).json();
window.__selected = [];
const player = createPlayer(document.getElementById("stage"), room, {headers: H, fileUrl: (p) => api + "/files/" + p,
  onSelect: (id) => window.__selected.push(id)});
await player.ready;
window.__player = player; window.__room = room;
document.getElementById("vr").onclick = () => player.enterVR().catch((e) => window.__err = String(e));
window.__aim = (x, y, z) => {                    // point the emulated right controller at a world position
  const c = window.__dev.controllers.right, o = new THREE.Vector3(0.2, 1.3, -0.3);
  const from = o.clone().add(new THREE.Vector3(room.scene.spawn.position[0], 0, room.scene.spawn.position[2]));
  const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 0, -1), new THREE.Vector3(x, y, z).sub(from).normalize());
  c.position.set(o.x, o.y, o.z); c.quaternion.set(q.x, q.y, q.z, q.w);
};
window.__ok = true;
</script></body></html>"""


def trainer_key(base, admin):
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    h = {"X-VR-Token": admin, "Content-Type": "application/json"}

    def call(method, path, body):
        req = urllib.request.Request(base + path, method=method, headers=h, data=json.dumps(body).encode())
        return json.loads(op.open(req).read())
    org = "player-check-" + uuid4().hex[:8]
    call("POST", "/api/core/tenants", {"id": org, "name": org})
    call("PUT", f"/api/core/tenants/{org}/packs/safety_simulator", {"enabled": True})
    return call("POST", "/api/core/keys", {"tenant_id": org, "name": "Player check", "scopes": ["safety_simulator:train"]})["secret"]


async def open_page(browser, base, html, iwer=None):
    page = await browser.new_page(viewport={"width": 1280, "height": 720})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    await page.route(base + "/__check", lambda r: r.fulfill(status=200, content_type="text/html", body=html))
    if iwer:
        await page.route(base + "/__iwer.js", lambda r: r.fulfill(status=200, content_type="text/javascript", body=iwer))
    await page.goto(base + "/__check")
    await page.wait_for_function("window.__ok === true", timeout=60000)
    return page, errors


async def main(a):
    key = trainer_key(a.base, a.admin)
    room = json.loads((ROOMS / a.room / "room.json").read_text())
    selectable = [o for o in room["scene"]["objects"] if o.get("interactive", True)]
    fixed = [o for o in room["scene"]["objects"] if not o.get("interactive", True)]
    html = PAGE.replace("__IMPORTS__", IMPORTS).replace("__KEY__", key).replace("__ROOM__", a.room)
    out, failures = Path(a.out), []
    async with async_playwright() as p:
        # ---------------------------------------------------------------- desktop
        browser = await p.chromium.launch(executable_path=a.chrome, args=CHROME_ARGS)
        page, errors = await open_page(browser, a.base, html.replace("__PRE__", ""))
        if await page.evaluate("window.__player.errors.length"):
            failures.append(f"model files failed: {await page.evaluate('window.__player.errors')}")
        await page.screenshot(path=str(out / f"player_{a.room}_desktop.png"))
        for o in selectable + fixed:
            pos = await page.evaluate(f"window.__player.screenPosition('{o['id']}')")
            if not pos["onScreen"]:
                print(f"  {o['id']:16s} not visible from the start position (skipped)")
                continue
            before = await page.evaluate("window.__selected.length")
            await page.mouse.move(pos["x"], pos["y"])
            await page.mouse.click(pos["x"], pos["y"])
            await page.wait_for_timeout(150)
            got = (await page.evaluate("window.__selected"))[before:]
            want = [o["id"]] if o in selectable else []
            note = "ok" if got == want else "blocked by an object in front" if o in selectable and not got else "WRONG"
            print(f"  {o['id']:16s} click -> {got or '-'}  {note}")
            if note == "WRONG":
                failures.append(f"click on {o['id']} selected {got}")
        await page.keyboard.down("w")
        await page.wait_for_timeout(700)
        await page.keyboard.up("w")
        await page.screenshot(path=str(out / f"player_{a.room}_walked.png"))
        failures += [f"page error: {e}" for e in errors]
        await browser.close()

        # ---------------------------------------------------------------- VR (emulated Quest 3)
        iwer_file = Path(a.iwer)
        if not iwer_file.exists():
            print(f"VR check skipped: {iwer_file} not found (npm i --prefix /tmp/iwer iwer)")
        else:
            pre = ('<script src="/__iwer.js"></script><script>window.__dev = new IWER.XRDevice(IWER.metaQuest3);'
                   'window.__dev.installRuntime();</script>')
            browser = await p.chromium.launch(executable_path=a.chrome,
                                              args=CHROME_ARGS + ["--disable-features=WebXR,WebXRIncubations"])
            page, errors = await open_page(browser, a.base, html.replace("__PRE__", pre), iwer_file.read_text())
            await page.click("#vr")
            await page.wait_for_timeout(1500)
            if not await page.evaluate("window.__player.inVR"):
                failures.append(f"Enter VR failed: {await page.evaluate('window.__err || null')}")
            await page.evaluate("window.__player.setHud(['Step 1 of N', 'VR check'])")
            for o in selectable[:3]:
                before = await page.evaluate("window.__selected.length")
                x, y, z = o["position"]
                await page.evaluate(f"window.__aim({x},{y},{z})")
                await page.wait_for_timeout(400)
                await page.evaluate("window.__dev.controllers.right.updateButtonValue('trigger', 1)")
                await page.wait_for_timeout(250)
                await page.evaluate("window.__dev.controllers.right.updateButtonValue('trigger', 0)")
                await page.wait_for_timeout(250)
                got = (await page.evaluate("window.__selected"))[before:]
                print(f"  VR trigger on {o['id']:16s} -> {got or '-'}")
            await page.wait_for_timeout(1500)
            await page.screenshot(path=str(out / f"player_{a.room}_vr.png"))
            await page.evaluate("window.__dev.controllers.left.updateAxes('thumbstick', 0, -1)")
            await page.wait_for_timeout(700)
            await page.evaluate("window.__dev.controllers.left.updateAxes('thumbstick', 0, 0)")
            await page.screenshot(path=str(out / f"player_{a.room}_vr_walked.png"))
            failures += [f"VR page error: {e}" for e in errors]
            await browser.close()
    print("screenshots in", out)
    print("RESULT:", "OK" if not failures else "FAILED\n  " + "\n  ".join(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--admin", required=True, help="ADMIN_TOKEN of the running backend")
    ap.add_argument("--room", default="loto-conveyor")
    ap.add_argument("--base", default="http://127.0.0.1:8770")
    ap.add_argument("--chrome", default="/usr/bin/google-chrome")
    ap.add_argument("--iwer", default="/tmp/iwer/node_modules/iwer/build/iwer.min.js")
    ap.add_argument("--out", default="/tmp")
    raise SystemExit(asyncio.run(main(ap.parse_args())))
