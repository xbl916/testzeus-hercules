"""Use a page-bound CDP pipe to the vendored Ego driver."""

import asyncio, json, os, secrets
from pathlib import Path
from playwright.async_api import Error


async def execute(page, op, locator=None, value=None, timeout=15):
    session = await page.context.new_cdp_session(page)
    proc = None
    try:
        async with asyncio.timeout(timeout):
            ref = None
            if locator is not None:
                mark = "data-ego-" + secrets.token_hex(10)
                handle = await locator.element_handle(timeout=int(timeout * 1000))
                await handle.evaluate('(e,k)=>e.setAttribute(k,"")', mark)
                try:
                    root = await session.send("DOM.getDocument")
                    node = await session.send(
                        "DOM.querySelector",
                        dict(nodeId=root["root"]["nodeId"], selector=f"[{mark}]"),
                    )
                    ref = (await session.send("DOM.describeNode", node))["node"][
                        "backendNodeId"
                    ]
                finally:
                    await handle.evaluate("(e,k)=>e.removeAttribute(k)", mark)
                    await handle.dispose()
            proc = await asyncio.create_subprocess_exec(
                "node",
                str(Path(__file__).with_suffix(".mjs")),
                stdin=-1,
                stdout=-1,
                limit=16 * 1024**2,
                env={"PATH": os.environ["PATH"]},
            )
            reply = dict(op=op, ref=ref, value=value)
            while True:
                proc.stdin.write(json.dumps(reply).encode() + b"\n")
                await proc.stdin.drain()
                msg = json.loads(await proc.stdout.readline())
                if "done" in msg:
                    return msg["done"]
                if "failure" in msg:
                    raise Error(msg["failure"])
                try:
                    reply = dict(
                        result=await session.send(msg["method"], msg["params"])
                    )
                except Error as exc:
                    reply = dict(error=str(exc))
    except Exception as exc:
        raise Error("Ego " + op + " failed: " + str(exc)) from exc
    finally:
        if proc:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            await proc.wait()
        await session.detach()
