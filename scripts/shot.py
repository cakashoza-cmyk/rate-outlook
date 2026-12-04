import sys, asyncio
from playwright.async_api import async_playwright
url=sys.argv[1]; out=sys.argv[2]
async def main():
    async with async_playwright() as p:
        br=await p.chromium.launch(executable_path="/usr/bin/google-chrome")
        errs=[]
        for name,vp,mob in (("desktop",{"width":1366,"height":900},False),("mobile",{"width":390,"height":844},True)):
            pg=await br.new_page(viewport=vp, is_mobile=mob, device_scale_factor=2 if mob else 1)
            pg.on("console", lambda m: errs.append(m.text) if m.type=="error" else None)
            pg.on("pageerror", lambda e: errs.append(str(e)))
            await pg.goto(url, wait_until="networkidle"); await pg.wait_for_timeout(1500)
            await pg.screenshot(path=f"{out}/{name}.png", full_page=True)
            await pg.goto(url+"#bank=boe", wait_until="networkidle"); await pg.wait_for_timeout(2000)
            await pg.locator("#detail").screenshot(path=f"{out}/{name}-boe.png")
            n=await pg.locator("#tbl tbody tr").count(); print(name,"rows",n, "meta:", await pg.locator("#meta").inner_text())
        print("errors:",errs)
        await br.close()
asyncio.run(main())
