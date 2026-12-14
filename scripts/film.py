"""Films the deployed app being used, for the launch video and the README screenshots.

Real requests against the live site. Frames come from Chrome's screencast with their timestamps, so the
output plays at the speed things really happened. Usage: python scripts/film.py <url> <outdir>
"""
import asyncio, base64, json, os, sys, time, urllib.request
from playwright.async_api import async_playwright

URL, OUT = sys.argv[1].rstrip("/"), sys.argv[2]
W, H = 1600, 900
os.makedirs(f"{OUT}/frames", exist_ok=True)
frames, marks, T0 = [], [], [0.0]
CURSOR = """
(() => { const c = document.createElement('div'); c.id='__cur';
 c.style.cssText='position:fixed;left:0;top:0;width:22px;height:22px;z-index:99999;pointer-events:none;transform:translate(-100px,-100px);transition:scale .12s';
 c.innerHTML='<svg width="22" height="22" viewBox="0 0 22 22"><path d="M3 2 L3 18 L7.5 14 L10.5 20.5 L13 19.3 L10 13 L16 13 Z" fill="#111" stroke="#fff" stroke-width="1.4" stroke-linejoin="round"/></svg>';
 const add=()=>document.body&&document.body.appendChild(c); document.body?add():addEventListener('DOMContentLoaded',add);
 addEventListener('mousemove',e=>{c.style.transform=`translate(${e.clientX-3}px,${e.clientY-2}px)`},true);
 addEventListener('mousedown',()=>{c.style.scale='.8'},true); addEventListener('mouseup',()=>{c.style.scale='1'},true); })();
"""


def mark(name):
    marks.append({"name": name, "t": round(time.time() - T0[0], 3)}); print("mark", marks[-1], flush=True)


async def main():
    for i in range(80):  # wake the free instance and wait for the new deploy
        try:
            h = json.load(urllib.request.urlopen(f"{URL}/health", timeout=30))
            page_html = urllib.request.urlopen(f"{URL}/", timeout=30).read().decode()
            if h.get("ready") and "Trace a name" in page_html:
                print("live:", h, flush=True); break
            print("waiting:", h.get("stage"), "new page:", "Trace a name" in page_html, flush=True)
        except Exception as e:
            print("waiting:", type(e).__name__, flush=True)
        time.sleep(15)
    else:
        sys.exit("site never became ready with the new page")
    async with async_playwright() as p:
        b = await p.chromium.launch(args=["--no-sandbox", "--force-color-profile=srgb"])
        ctx = await b.new_context(viewport={"width": W, "height": H}, device_scale_factor=1)
        await ctx.add_init_script(CURSOR)
        pg = await ctx.new_page()
        await pg.goto(URL + "/"); await pg.wait_for_function("document.getElementById('st-ask').textContent.startsWith('Ready')", timeout=120000)
        await pg.evaluate("document.fonts.ready"); await pg.wait_for_timeout(1500)
        cdp = await ctx.new_cdp_session(pg)

        async def on_frame(ev):
            n = len(frames); frames.append(time.time() - T0[0])
            open(f"{OUT}/frames/{n:05d}.jpg", "wb").write(base64.b64decode(ev["data"]))
            try: await cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
            except Exception: pass
        cdp.on("Page.screencastFrame", lambda ev: asyncio.ensure_future(on_frame(ev)))

        pos = [800.0, 450.0]
        async def move(x, y, ms=600):
            t = time.time()
            while True:  # paced by the clock, so a slow machine drops steps instead of slowing down
                u = min(1.0, (time.time() - t) * 1000 / ms); e = u * u * (3 - 2 * u)
                await pg.mouse.move(pos[0] + (x - pos[0]) * e, pos[1] + (y - pos[1]) * e)
                if u >= 1: break
                await pg.wait_for_timeout(12)
            pos[0], pos[1] = x, y
        async def to(sel, ms=600, dx=0.5, dy=0.5):
            bx = await pg.locator(sel).first.bounding_box()
            await move(bx["x"] + bx["width"] * dx, bx["y"] + bx["height"] * dy, ms)
        async def click(sel, **k):
            await to(sel, **k); await pg.wait_for_timeout(120); await pg.mouse.down(); await pg.wait_for_timeout(70); await pg.mouse.up()
        async def scroll_to(y, ms=1400):
            await pg.evaluate("""([y, ms]) => new Promise(done => { const y0 = scrollY, t0 = performance.now();
                (function step(now) { const u = Math.min(1, (now - t0) / ms), e = u * u * (3 - 2 * u); scrollTo({top: y0 + (y - y0) * e, behavior: "instant"}); u < 1 ? requestAnimationFrame(step) : done(); })(t0); })""", [y, ms])
        async def top_of(sel): return await pg.evaluate(f"document.querySelector({json.dumps(sel)}).getBoundingClientRect().top + scrollY")
        async def shot(name): await pg.screenshot(path=f"{OUT}/{name}.jpg", type="jpeg", quality=90)

        await pg.mouse.move(*pos)
        T0[0] = time.time()
        await cdp.send("Page.startScreencast", {"format": "jpeg", "quality": 92, "everyNthFrame": 1})
        mark("hero"); await move(1150, 300, 1500); await move(1050, 380, 1200); await pg.wait_for_timeout(800)

        # 1. cross-examine
        mark("ask_type"); await click("#q")
        await pg.keyboard.type("Who is the individual associated with the cryptocurrency exchange FTX who, according to TechCrunch and The Verge, faced a fraud trial?", delay=22)
        await pg.wait_for_timeout(500); mark("ask_click"); await click("#go-ask")
        await pg.wait_for_selector(".verdict", timeout=120000); mark("ask_answer")
        await pg.wait_for_timeout(3800); await shot("ask")
        mark("ask_hover"); await to("[data-pin=p0]", 700); await pg.wait_for_timeout(1500); await to("[data-pin=p1]", 700); await pg.wait_for_timeout(1500)
        mark("ask_sources"); await scroll_to(await top_of(".clips") - 150, 1500); await pg.wait_for_timeout(700)
        await click("[data-pin=s0] summary", dy=0.75); await pg.wait_for_timeout(600); await scroll_to(await top_of("[data-pin=s0]") - 120, 700)
        mark("ask_passage"); await pg.wait_for_timeout(3200); await shot("passage")

        # 2. trace a name
        mark("trace_start"); await scroll_to(await top_of(".desk") - 60, 1300); await click(".tab[data-p=trace]"); await click("#who")
        await pg.keyboard.type("Sam Bankman-Fried", delay=45); await pg.wait_for_timeout(300); mark("trace_click"); await click("#go-trace")
        await pg.wait_for_selector(".tl", timeout=120000); mark("trace_answer"); await pg.wait_for_timeout(3500); await shot("trace")
        mark("trace_scroll"); await scroll_to(await top_of(".tl") - 140, 1500); await pg.wait_for_timeout(600)
        await scroll_to(await top_of(".tl") + 620, 3600); await pg.wait_for_timeout(1200)

        # 3. connect two names
        mark("link_start"); await scroll_to(await top_of(".desk") - 60, 1300); await click(".tab[data-p=link]"); await click("#la")
        await pg.keyboard.type("Sam Altman", delay=45); await click("#lb"); await pg.keyboard.type("Microsoft", delay=45); await pg.wait_for_timeout(300)
        mark("link_click"); await click("#go-link"); await pg.wait_for_selector(".pair", timeout=120000); mark("link_answer")
        await pg.wait_for_timeout(3500); await shot("connect")
        mark("link_hover"); await to("[data-pin=wa]", 700); await pg.wait_for_timeout(1400); await to("[data-pin=m1]", 800); await pg.wait_for_timeout(1400); await to("[data-pin=wb]", 800); await pg.wait_for_timeout(1600)
        mark("end"); await cdp.send("Page.stopScreencast"); await pg.wait_for_timeout(500)

        # what the page actually showed, for the record
        print("answer shown:", await pg.evaluate("document.querySelector('.who .nm') && [...document.querySelectorAll('.who .nm')].map(e=>e.textContent)"), flush=True)
        # phone screenshot
        ph = await b.new_page(viewport={"width": 390, "height": 844}); await ph.goto(URL + "/")
        await ph.wait_for_function("document.getElementById('st-ask').textContent.startsWith('Ready')", timeout=60000); await ph.wait_for_timeout(1200)
        await ph.screenshot(path=f"{OUT}/phone.jpg", type="jpeg", quality=88); await b.close()
    json.dump({"frames": frames, "marks": marks, "w": W, "h": H}, open(f"{OUT}/timeline.json", "w"))
    with open(f"{OUT}/concat.txt", "w") as f:  # real timing -> constant frame rate
        for i, t in enumerate(frames):
            d = (frames[i + 1] if i + 1 < len(frames) else t + 0.5) - t
            f.write(f"file 'frames/{i:05d}.jpg'\nduration {max(d, 0.001):.4f}\n")
        f.write(f"file 'frames/{len(frames) - 1:05d}.jpg'\n")
    print(len(frames), "frames over", round(frames[-1], 1), "s", flush=True)

asyncio.run(main())
