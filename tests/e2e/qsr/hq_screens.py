import asyncio, json, sys
from playwright.async_api import async_playwright
K=json.load(open("/tmp/qkeys.json")); B="http://127.0.0.1:8770"; W=int(sys.argv[1])
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path="/usr/bin/google-chrome",args=["--no-sandbox","--no-proxy-server"])
        pg=await b.new_page(viewport={"width":W,"height":900}); errs=[]; pg.on("pageerror",lambda e:errs.append(str(e)))
        await pg.goto(B+"/qsr-opening"); await pg.fill("#key",K["ops"]); await pg.uncheck("#remember"); await pg.click("#sign-in button"); await pg.wait_for_timeout(1200)
        await pg.screenshot(path=f"/tmp/q_{W}_board.png",full_page=True)
        await pg.locator(".ticket",has_text="Koramangala").get_by_role("button",name="Open scorecard").click(); await pg.wait_for_timeout(1500)
        await pg.screenshot(path=f"/tmp/q_{W}_scorecard.png",full_page=True)
        row=pg.locator(".srow",has_text="Chiller")
        await row.locator("textarea").fill("Engineer booked for 2 PM; dairy moved to the backup chiller.")
        await row.get_by_role("button",name="Save review").click(); await pg.wait_for_timeout(1000)
        print("after review:", await pg.text_content("#message"), "|", await pg.locator(".srow",has_text="Chiller").locator(".st").text_content())
        await pg.get_by_role("button",name="Back to the board").click(); await pg.wait_for_timeout(1000)
        print("board now:", [ (await t.locator(".name").text_content(), await t.locator(".st").text_content()) for t in await pg.locator(".ticket").all()])
        h=await b.new_page(viewport={"width":W,"height":900}); h.on("pageerror",lambda e:errs.append(str(e)))
        await h.goto(B+"/qsr-opening"); await h.fill("#key",K["hq"]); await h.uncheck("#remember"); await h.click("#sign-in button"); await h.wait_for_timeout(1000)
        await h.get_by_role("button",name="Standards").click(); await h.wait_for_timeout(800); await h.screenshot(path=f"/tmp/q_{W}_standards.png",full_page=True)
        await h.get_by_role("button",name="Stores").click(); await h.wait_for_timeout(800); await h.screenshot(path=f"/tmp/q_{W}_stores.png",full_page=True)
        await h.get_by_role("button",name="Brand manual").click(); await h.wait_for_timeout(800); await h.screenshot(path=f"/tmp/q_{W}_manual.png",full_page=True)
        print("errors:", errs); await b.close()
asyncio.run(main())
