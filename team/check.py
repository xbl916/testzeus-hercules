"""Integration test with real Hercules daemons and disposable data."""

import asyncio, os, tempfile, secrets
from aiohttp.test_utils import TestServer
from aiohttp import ClientSession, CookieJar, web
from pathlib import Path
from playwright.async_api import async_playwright


async def main():
    with tempfile.TemporaryDirectory() as root:
        pw = secrets.token_hex(16)
        os.environ.update(
            TEAM_DATA=root,
            ADMIN_PASSWORD=pw,
            TEAM_MODELS=str(Path(__file__).with_name("models.example.json")),
        )
        os.environ.pop("PUBLIC_ORIGIN", None)
        from team.server import app, history

        server = app()

        async def fixture(req):
            return web.json_response({"ok": True})

        server.router.add_get("/fixture", fixture)
        active = peak = 0

        async def mock(req):
            nonlocal active, peak
            data = await req.json()
            assert req.headers["Authorization"] == "Bearer probe-key"
            assert data["model"] == "test-vision"
            assert any(
                part.get("image_url", {}).get("url", "").startswith("data:image/")
                for part in data["messages"][0]["content"]
            )
            active += 1
            peak = max(active, peak)
            await asyncio.sleep(0.15)
            active -= 1
            return web.json_response(dict(choices=[dict(message=dict(content="ok"))]))

        server.router.add_post("/v1/chat/completions", mock)
        async with TestServer(server) as ts:
            url = str(ts.make_url("/")).rstrip("/")
            from testzeus_hercules.llm.client import ChatClient, user_message
            from testzeus_hercules.llm.providers import Endpoint

            os.environ.update(TEAM_SLOTS=root + "/slots", MODEL_PARALLEL="1")

            async def run_model(provider):
                ep = Endpoint(
                    provider, url + "/v1", "probe-key", True, headers={"Origin": url}
                )
                async with ChatClient(ep, model="test-vision") as chat:
                    reply = await chat.chat([user_message("test", [b"\xff\xd8\xff"])])
                    assert reply.content == "ok"

            await asyncio.gather(run_model("vllm"), run_model("openai-compatible"))
            assert peak == 1
            print("PASS mock multimodal API x2, concurrency", peak)

            def client():
                return ClientSession(
                    base_url=url,
                    cookie_jar=CookieJar(unsafe=True),
                    headers={"Origin": url},
                )

            async with client() as a, client() as b:

                async def act(c, op, **kw):
                    res = await c.post("/action", json=dict(op=op, **kw))
                    assert res.status == 200, (op, await res.text())

                assert (await b.get("/p/1/api/health")).status == 401
                await act(a, "login", name="admin", password=pw)
                await act(
                    a,
                    "profile",
                    name="Internal",
                    provider="openai-compatible",
                    model="test-vision",
                    base_url=url + "/v1",
                    api_key="private-marker",
                    scope="local",
                    vision="yes",
                    ego_options=32,
                )
                assert "private-marker" not in await (await a.get("/state")).text()
                await act(a, "user", name="guest", password=pw)
                for i in [1, 2]:
                    await act(
                        a,
                        "project",
                        name="Test" + str(i),
                        profile="Qwen4" if i == 1 else "Internal",
                        engine="ego",
                    )
                    res = await a.get(f"/p/{i}/api/health")
                    assert res.status == 200, await res.text()
                await act(a, "member", pid=1, uid=2, role="viewer")
                await act(b, "login", name="guest", password=pw)
                assert (await b.get("/p/1/api/cases")).status == 200
                assert (await b.get("/p/2/api/cases")).status == 403
                assert (await b.post("/p/1/api/runs", json={})).status == 403
                await act(a, "member", pid=1, uid=2, role="tester")
                for engine in ("ego", "playwright"):
                    case = dict(
                        id="demo",
                        title="Probe <script>",
                        steps=[
                            dict(
                                action="health",
                                api=dict(
                                    method="GET",
                                    path=url + "/fixture",
                                    expect=dict(status=200),
                                ),
                            )
                        ],
                    )
                    resp = await b.post(
                        "/p/1/api/runs",
                        headers={"X-Team-Engine": engine},
                        json=dict(test_case=case, decider="stub"),
                    )
                    assert resp.status == 201, await resp.text()
                    rid = (await resp.json())["run_id"]
                    for _ in range(120):
                        await asyncio.sleep(0.15)
                        res = await b.get("/p/1/report/" + rid)
                        if res.status == 200:
                            break
                    assert res.status == 200, history(
                        1, "select status,reason from runs"
                    )
                    body = await res.text()
                    assert (
                        engine in body
                        and "&lt;script&gt;" in body
                        and "<script>" not in body
                    )
                    import json

                    meta = json.loads(
                        history(1, "select source_json from runs where id=?", rid)[0][
                            "source_json"
                        ]
                    )
                    assert meta["team_engine"] == engine and meta["team_uid"] == "2"
                    assert not history(2, "select id from runs")
                    assert (await b.get("/p/2/report/" + rid)).status == 403
                    ws = await b.ws_connect("/p/1/api/runs/" + rid + "/screencast")
                    event = await ws.receive_json()
                    print(event)
                    assert event["type"] == "end" and event["status"] == "passed", event
                    await ws.close()
                async with async_playwright() as pwapi:
                    browser = await pwapi.chromium.launch(
                        executable_path=os.getenv("CHROME_BIN")
                    )
                    page = await browser.new_page()
                    page.on("pageerror", lambda err: print("UI error", err))
                    await page.goto(url)
                    await page.fill("[name=name]", "admin")
                    await page.fill("[name=password]", pw)
                    await page.click("button.primary")
                    await page.locator("article a").first.click()
                    await page.wait_for_selector(
                        'select[aria-label="下次执行引擎"]', timeout=8000
                    )
                    await page.locator('a[href="/p/1/cases"]').first.click(timeout=5000)
                    await page.wait_for_timeout(600)
                    assert "Pre-Seeded" in await page.inner_text("body"), (
                        await page.inner_text("body")
                    )[:300]
                    await browser.close()
                await act(a, "toggle", uid=2)
                assert (await b.get("/state")).status == 401
                print("PASS permissions, projects, engine, report, WS and React routes")


if __name__ == "__main__":
    asyncio.run(main())
