"""Exercise the model form against a local compatible API and disposable DB."""

import asyncio
import json
import os
import secrets
import tempfile
from pathlib import Path
from aiohttp import web, ClientSession, CookieJar
from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright
from team.profiles import Registry


async def main():
    if os.getenv("TEAM_DATABASE_URL"):
        assert os.getenv("TEAM_TEST_EMPTY_DB") == "1"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        cfg = root / "models.json"
        keyfile = root / "master.key"
        pw = secrets.token_hex(16)
        key = secrets.token_hex(20)
        os.environ.update(
            ADMIN_PASSWORD=pw,
            TEAM_DATA=tmp,
            TEAM_MODELS=str(cfg),
            TEAM_PROFILE_KEY_FILE=str(keyfile),
        )
        os.environ.pop("PUBLIC_ORIGIN", None)
        preset = dict(
            provider="vllm",
            model="old",
            api_key=key,
            base_url="http://example.invalid/v1",
            local=True,
        )
        vault = root / "profiles.json"
        vault.write_text(json.dumps({"legacy": preset}))
        cfg.write_text(json.dumps({"preset": preset}))
        from team.server import app, registry

        assert key not in vault.read_text() and key not in cfg.read_text()
        assert keyfile.stat().st_mode & 0o777 == 0o600
        assert Registry(root, {}).models["legacy"]["api_key"] == key
        keyfile.rename(root / "saved")
        try:
            Registry(root, {})
        except RuntimeError:
            pass
        else:
            raise AssertionError("Missing key was not detected")
        (root / "saved").rename(keyfile)
        server = web.Application()

        async def mock(req):
            if req.headers.get("Authorization") != "Bearer " + key:
                return web.Response(status=401, text=key)
            if req.method == "GET":
                return web.json_response(
                    {"data": [{"id": "beta"}, {"id": "alpha"}, {"id": "beta"}]}
                )
            body = await req.json()
            assert (
                body["model"] in ("beta", "alpha")
                and body["messages"][0]["role"] == "user"
            )
            return web.json_response({"choices": [{"message": {"content": "OK"}}]})

        server.router.add_get("/v1/models", mock)
        server.router.add_post("/v1/chat/completions", mock)
        async with (
            TestServer(app()) as ts,
            TestServer(server) as upstream,
            async_playwright() as pwapi,
        ):
            url = str(ts.make_url("/")).rstrip("/")
            base = str(upstream.make_url("/v1"))
            browser = await pwapi.chromium.launch(
                executable_path=os.getenv("CHROME_BIN")
            )
            page = await browser.new_page()
            page.set_default_timeout(7000)
            await page.goto(url)
            await page.fill("[name=name]", "admin")
            await page.fill("[name=password]", pw)
            await page.click("button.primary")
            await page.click("#addService")
            f = page.locator("#editor")

            async def fill(k, v):
                await f.locator(f"[name={k}]").fill(v)

            await fill("name", "视觉服务")
            await fill("base_url", base)
            await fill("api_key", key)
            await f.locator("[name=vision]").select_option("yes")
            await page.click("#discover")
            await page.wait_for_selector("#choices:visible")
            assert await page.locator("#choices option").count() == 3
            await page.select_option("#choices", "beta")
            await page.click("#probe")
            await page.wait_for_selector('#editor output:has-text("连接成功")')
            await f.locator(".primary").click()
            card = page.locator(".service").filter(has_text="视觉服务")
            await card.locator("[data-test]").click()
            await card.locator("output").filter(has_text="连接成功").wait_for()
            await card.locator("[data-edit]").click()
            assert not await f.locator("[name=api_key]").input_value()
            await fill("model", "alpha")
            await f.locator(".primary").click()
            await card.filter(has_text="alpha").wait_for()
            assert Registry(root, {}).models["视觉服务"]["api_key"] == key
            project = page.locator("[data-op=project]")
            await project.locator("[name=name]").fill("测试项目")
            await project.locator("[name=profile]").select_option("视觉服务")
            await project.locator("button").click()
            await page.wait_for_selector("article")
            assert await card.locator("[data-delete]").is_disabled()
            assert key not in await page.content()
            async with ClientSession(
                base_url=url, cookie_jar=CookieJar(unsafe=True), headers={"Origin": url}
            ) as client:

                async def post(op, status=200, **kw):
                    res = await client.post("/action", json=dict(op=op, **kw))
                    body = await res.text()
                    assert key not in body and res.status == status, (op, res.status)

                await post("login", name="admin", password=pw)
                assert key not in await (await client.get("/state")).text()
                await post("profile_delete", 409, original="视觉服务")
                fields = dict(
                    original="视觉服务",
                    name="视觉服务",
                    provider="openai-compatible",
                    model="beta",
                    scope="local",
                    vision="yes",
                    base_url=base,
                )
                await post("profile_test", **fields)
                await post(
                    "profile_list", 400, **{**fields, "base_url": url + "/other"}
                )
                await post("profile_test", 502, api_key="wrong", **fields)
                await post("profile", **fields)
                await post("profile", clear_key=True, **fields)
                assert not registry.models["视觉服务"]["api_key"]
                await post("profile", api_key="rotated-marker", **fields)
                assert "rotated-marker" not in vault.read_text()
                assert (
                    Registry(root, {}).models["视觉服务"]["api_key"] == "rotated-marker"
                )
                await post("profile_delete", original="preset")
                assert "preset" not in Registry(root, {"preset": preset}).models
                await post("user", name="guest", password=pw)
                await post("login", name="guest", password=pw)
                for op in ("profile", "profile_delete", "profile_test", "profile_list"):
                    await post(op, 403, **fields)
                assert not (await (await client.get("/state")).json())["profiles"]
            page.on("dialog", lambda dialog: dialog.accept())
            await (
                page.locator(".service")
                .filter(has_text="legacy")
                .locator("[data-delete]")
                .click()
            )
            await (
                page.locator(".service")
                .filter(has_text="legacy")
                .wait_for(state="detached")
            )
            await browser.close()
            print(
                "PASS model list, chat, edit, delete, usage guard, permissions, migration and encryption"
            )


if __name__ == "__main__":
    asyncio.run(main())
