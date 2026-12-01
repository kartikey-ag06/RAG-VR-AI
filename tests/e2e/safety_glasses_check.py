# Manual check of the Ray-Ban Display step mode (600 x 600, keyboard = D-pad, fake WebMCP for voice).
# Needs a local server on :8770 and /tmp/gkeys.json {"g": trainee key, "v": trainee key, "trainer": trainer key},
# each trainee assigned the forklift and conveyor rooms. Run: python tests/e2e/safety_glasses_check.py
import asyncio, json
from playwright.async_api import async_playwright
K = json.load(open("/tmp/gkeys.json")); B = "http://127.0.0.1:8770"
ROOM = json.load(open(str(__import__("pathlib").Path(__file__).resolve().parents[2] / "backend") + "/packs/safety_simulator/rooms/forklift-pre-use-check/room.json"))
LABELS = sorted(o["label"] for o in ROOM["scene"]["objects"] if o.get("interactive", True))
TARGETS = [{o["id"]: o["label"] for o in ROOM["scene"]["objects"]}[s["target"]] for s in ROOM["steps"]]
async def focused(pg): return await pg.evaluate("document.activeElement && document.activeElement.textContent")
async def press_to(pg, text):                       # D-pad: ArrowDown until the wanted button has focus, then Enter
    for _ in range(30):
        if (await focused(pg) or "").startswith(text): await pg.keyboard.press("Enter"); await pg.wait_for_timeout(450); return True
        await pg.keyboard.press("ArrowDown"); await pg.wait_for_timeout(30)
    return False
async def main():
    async with async_playwright() as p:
        b = await p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox","--no-proxy-server"])
        pg = await b.new_page(viewport={"width": 600, "height": 600}); errs = []
        pg.on("pageerror", lambda e: errs.append(str(e))); pg.on("console", lambda m: m.type == "error" and errs.append(m.text))
        await pg.goto(B + "/safety-simulator/glasses#key=" + K["g"]); await pg.wait_for_timeout(1200)
        print("address bar after sign-in:", pg.url.replace(B, ""))
        print("rooms:", await pg.locator(".item").all_text_contents()); await pg.screenshot(path="/tmp/g1_rooms.png")
        await press_to(pg, "Forklift"); await press_to(pg, "Start")
        print("instruction:", await pg.text_content(".instruction")); await pg.screenshot(path="/tmp/g2_step.png")
        print("object list == room objects (alphabetical):", await pg.locator(".item").all_text_contents() == LABELS)
        await press_to(pg, "Horn button")             # wrong for step 1
        print("verdict:", await pg.text_content(".verdict"), "|", await pg.text_content(".msg")); await pg.screenshot(path="/tmp/g3_wrong.png")
        await pg.keyboard.press("Enter"); await pg.wait_for_timeout(300)   # "Try again"
        for t in TARGETS:
            await press_to(pg, t)
            v = await pg.text_content(".verdict")
            if "Passed" in v or "Not passed" in v: break
            await pg.keyboard.press("Enter"); await pg.wait_for_timeout(250)   # Next step
        print("result:", await pg.text_content(".verdict"), [x for x in await pg.locator(".facts span").all_text_contents()])
        await pg.screenshot(path="/tmp/g4_result.png")
        await pg.keyboard.press("Escape"); await pg.wait_for_timeout(400)
        print("back to rooms:", await pg.locator(".item small").all_text_contents())
        # reload: key remembered, no #key in URL
        await pg.goto(B + "/safety-simulator/glasses"); await pg.wait_for_timeout(900)
        print("after reload still signed in:", await pg.locator(".item").count() == 2, "| status:", await pg.text_content("#status"))
        # sign out forgets the key
        await press_to(pg, "Sign out"); await pg.goto(B + "/safety-simulator/glasses"); await pg.wait_for_timeout(600)
        print("after sign out:", await pg.text_content(".msg"))
        # bad key
        await pg.goto(B + "/safety-simulator/glasses#key=vrk_wrong"); await pg.wait_for_timeout(800)
        print("bad key:", await pg.text_content("[role=alert]"))
        # trainer key refused
        await pg.goto(B + "/safety-simulator/glasses#key=" + K["trainer"]); await pg.wait_for_timeout(800)
        print("trainer key:", await pg.text_content("[role=alert]"))
        print("errors:", [e for e in errs if "401" not in e and "403" not in e])
        # ---- voice: fake document.modelContext like Meta's runtime
        v = await b.new_page(viewport={"width": 600, "height": 600})
        await v.add_init_script("document.modelContext={tools:{},registerTool(t){this.tools[t.name]=t;}};")
        await v.goto(B + "/safety-simulator/glasses#key=" + K["v"]); await v.wait_for_timeout(1000)
        call = lambda name, args={}: v.evaluate(f"document.modelContext.tools['{name}'].execute({json.dumps(args)}).then(JSON.parse)")
        print("voice tools:", await v.evaluate("Object.keys(document.modelContext.tools)"))
        print("get_screen:", (await call("vrsim_get_screen"))["rooms"])
        print("open:", (await call("vrsim_open_room", {"title": "conveyor"}))["room"])
        print("choose before start:", (await call("vrsim_choose_object", {"object": "emergency stop"}))["message"])
        await call("vrsim_start")
        print("ambiguous:", (await call("vrsim_choose_object", {"object": "button"})))
        r = await call("vrsim_choose_object", {"object": "work order"}); print("partial name:", r["message"], r["objects"]); r = await call("vrsim_choose_object", {"object": "Work order WO-1042"}); print("work order ->", r["correct"], r["score"])
        r = await call("vrsim_choose_object", {"object": "conveyor guard"}); print("guard ->", r["correct"], r["score"], r["feedback"][:50])
        s = await call("vrsim_get_screen"); print("screen leaks target?", any(k in json.dumps(s) for k in ('"target"', "on_wrong")), "| step", s["step"])
        await b.close()
asyncio.run(main())
