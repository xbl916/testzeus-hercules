import asyncio, os, tempfile
from pathlib import Path
from playwright.async_api import async_playwright
from testzeus_hercules.engine.live import LiveView
from team.ego import execute


async def main():
    folder = Path(tempfile.mkdtemp())
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(executable_path=os.getenv("CHROME_BIN"))
        ctx = await browser.new_context(
            record_video_dir=str(folder), viewport=dict(width=800, height=480)
        )
        page = await ctx.new_page()
        await page.goto("data:text/html,probe")
        await page.set_content(
            """<style>@keyframes pulse{to{color:blue}}button{animation:pulse .8s infinite}input,button{width:200px;height:60px}</style><input><button onclick="document.body.style.background='lime';this.textContent='OK'">Save</button>"""
        )
        frames = []

        view = LiveView(lambda b, *_: frames.append(b))
        view.request(True)
        await view.attach(page)

        await asyncio.sleep(0.5)
        assert "Save" in await execute(page, "snapshot")
        from testzeus_hercules.act.browser import fill, click

        os.environ["TEAM_ENGINE"] = "ego"
        result = await fill(page.locator("input"), "ego")
        assert result.ok, result
        assert await page.input_value("input") == "ego"
        await view.dispatch(dict(kind="click", x=0.23, y=0.06))
        await view.dispatch(dict(kind="key", key="ArrowRight"))
        await view.dispatch(dict(kind="type", text="人工"))
        assert "人工" in await page.input_value("input")
        result = await click(page.locator("button"))
        assert result.ok, result
        await page.wait_for_selector("text=OK", timeout=2000)
        await asyncio.sleep(0.7)
        await page.screenshot(path=folder / "after.png")
        print("frames", len(frames), len(set(frames)))
        assert len(set(frames)) >= 2 and frames[-1][:2] == b"\xff\xd8"
        (folder / "live.jpg").write_bytes(frames[-1])
        await view.close()
        await ctx.close()
        video = await page.video.path()
        assert video.stat().st_size > 1000
        print("PASS", len(frames), "frames", video, video.stat().st_size)
        await browser.close()


if __name__ == "__main__":
    asyncio.run(main())
