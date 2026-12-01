import asyncio, json, re
from playwright.async_api import async_playwright
K=json.load(open("/tmp/qkeys.json")); B="http://127.0.0.1:8770"
ARGS=["--no-sandbox","--no-proxy-server","--use-fake-ui-for-media-stream","--use-fake-device-for-media-stream","--use-file-for-fake-video-capture=/tmp/cam.y4m"]
async def main():
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path="/usr/bin/google-chrome",args=ARGS)
        ctx=await b.new_context(viewport={"width":390,"height":844},device_scale_factor=2,is_mobile=True,has_touch=True,
                                geolocation={"latitude":12.9117,"longitude":77.6390,"accuracy":20},permissions=["geolocation","camera"])
        pg=await ctx.new_page(); errs=[]; pg.on("pageerror",lambda e:errs.append(str(e))); pg.on("console",lambda m: m.type=="error" and errs.append(m.text))
        await pg.goto(B+"/qsr-opening#key="+K["fatima"]); await pg.wait_for_timeout(1500)
        print("url after link:", pg.url.replace(B,""), "| identity:", await pg.text_content("#identity"))
        await pg.screenshot(path="/tmp/q_m1_start.png")
        await pg.get_by_role("button",name="Start the walkthrough").click(); await pg.wait_for_timeout(2500)
        await pg.screenshot(path="/tmp/q_m2_station.png")
        async def station(): return await pg.text_content(".ticketsheet h2")
        async def shoot(): await pg.get_by_role("button",name="Take photo").click(); await pg.wait_for_timeout(1300)
        log=[]
        for _ in range(12):
            if await pg.locator("text=All stations checked").count(): break
            name=await station(); exp=await pg.locator(".ticketsheet h2 ~ p.small").first.text_content()
            if await pg.locator(".temp input").count():
                await pg.fill(".temp input","7"); await shoot()
                log.append((name, "cue: "+(await pg.text_content(".cue p"))[:40])); await pg.screenshot(path="/tmp/q_m3_cue.png")
                await pg.get_by_role("button",name="I fixed it, retake").click(); await pg.wait_for_timeout(300)
                await pg.fill(".temp input","3.5"); await shoot(); log.append((name, (await pg.text_content(".ok"))))
            elif await pg.locator(".dots").count():
                colour=re.search(r"is (\w+)$",exp).group(1); await pg.get_by_role("button",name=colour,exact=True).click(); await shoot()
                log.append((name, await pg.text_content(".ok")))
            else:
                if name=="Handwash station":
                    await pg.get_by_role("button",name="Yes, it meets the standard").click()
                    await ctx.set_offline(True); await shoot(); await pg.wait_for_timeout(800)
                    log.append((name, "offline -> " + (await pg.text_content(".queued-note"))))
                    await pg.screenshot(path="/tmp/q_m4_offline.png")
                    await ctx.set_offline(False); await pg.wait_for_timeout(3500)
                    log.append((name, "back online -> waiting note gone: " + str(await pg.locator(".queued-note").count()==0)))
                else:
                    await pg.get_by_role("button",name="Yes, it meets the standard").click(); await shoot(); log.append((name, await pg.text_content(".ok")))
        for l in log: print(" ", l)
        print("chips:", await pg.eval_on_selector_all(".steps button","els=>els.map(e=>e.className)"))
        await pg.screenshot(path="/tmp/q_m5_review.png")
        await pg.get_by_role("button",name="Send to HQ").click(); await pg.wait_for_timeout(1200)
        print("done:", await pg.text_content(".st"))
        await pg.screenshot(path="/tmp/q_m6_done.png")
        print("errors:", [e for e in errs if "ERR_INTERNET_DISCONNECTED" not in e and "Failed to fetch" not in e])
        await b.close()
asyncio.run(main())
