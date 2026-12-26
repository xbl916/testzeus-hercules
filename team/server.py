"""Single-process team gateway. Each project owns a loopback Hercules daemon."""

import asyncio, base64, hashlib, html, json, os, re, secrets, sqlite3, sys, time
from pathlib import Path
from urllib.parse import urlsplit
from aiohttp import web, ClientSession, ClientTimeout, DummyCookieJar, WSMsgType
import yaml

ROOT = Path(os.environ.get("TEAM_DATA", "/data")).resolve()
HERE = Path(__file__).resolve().parent
os.umask(0o077)
ROOT.mkdir(parents=True, exist_ok=True)
(ROOT / "slots").mkdir(exist_ok=True)
db = sqlite3.connect(ROOT / "team.db", isolation_level=None)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY,name TEXT UNIQUE,password TEXT,admin INTEGER,enabled INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,name TEXT UNIQUE,engine TEXT,profile TEXT);
CREATE TABLE IF NOT EXISTS grants(pid INTEGER,uid INTEGER,role TEXT,PRIMARY KEY(pid,uid));
CREATE TABLE IF NOT EXISTS audit(at TEXT DEFAULT CURRENT_TIMESTAMP,uid INTEGER,pid INTEGER,event TEXT);
""")


def one(q, *args):
    return db.execute(q, args).fetchone()


def rows(q, *args):
    return [dict(r) for r in db.execute(q, args)]


def digest(p, salt=None):
    salt = salt or secrets.token_hex(16)
    return (
        salt
        + ":"
        + hashlib.scrypt(
            p.encode(), salt=salt.encode(), n=32768, r=8, p=1, maxmem=67108864
        ).hex()
    )


def check(ok, msg="请求无效"):
    if not ok:
        raise web.HTTPBadRequest(text=msg)


def allow(ok):
    if not ok:
        raise web.HTTPForbidden(text="无权执行此操作")


def password(s):
    check(12 <= len(s) <= 256, "密码长度应为 12 至 256 位")
    return digest(s)


if not one("select id from users"):
    db.execute(
        "insert into users(name,password,admin) values(?,?,1)",
        ("admin", password(os.environ.get("ADMIN_PASSWORD", ""))),
    )
models = json.loads(
    Path(os.getenv("TEAM_MODELS", HERE / "models.example.json")).read_text()
)
profiles_file = ROOT / "profiles.json"
custom = json.loads(profiles_file.read_text()) if profiles_file.exists() else {}
models.update(custom)


def validate_model(m):
    url = urlsplit(m["base_url"])
    check(
        url.hostname
        and url.scheme in ("http", "https")
        and not url.username
        and not url.query
        and not url.fragment
    )
    check(m["provider"] in ("vllm", "openai-compatible") and m["model"])
    check(m.get("local") or url.scheme == "https", "远程服务请使用 HTTPS")
    check(isinstance(m["model"], str) and isinstance(m.get("api_key", ""), str))
    check(8 <= int(m.get("ego_options", 16)) <= 128)


for m in models.values():
    validate_model(m)
sessions = {}
attempts = {}
processes = {}
locks = {}
leases = {}


def user(req):
    uid, exp = sessions.get(req.cookies.get("team", ""), (0, 0))
    u = one("select id,name,admin from users where id=? and enabled=1", uid)
    if not u or exp < time.time():
        raise web.HTTPUnauthorized(text="请重新登录")
    return u


def revoke(uid):
    for k, (i, _) in list(sessions.items()):
        if uid == i:
            sessions.pop(k)


def access(u, pid):
    p = one("select * from projects where id=?", pid)
    g = one("select role from grants where pid=? and uid=?", pid, u["id"])
    allow(p and (u["admin"] or g))
    return p, "manager" if u["admin"] else g["role"]


def audit(u, p, event):
    db.execute("insert into audit(uid,pid,event) values(?,?,?)", (u["id"], p, event))


@web.middleware
async def guard(req, handler):
    origin = req.headers.get("Origin")
    if origin or req.method not in ("GET", "HEAD") or req.headers.get("Upgrade"):
        allow(
            origin
            and origin
            in {os.getenv("PUBLIC_ORIGIN") or str(req.scheme + "://" + req.host)}
        )
    try:
        return await handler(req)
    except sqlite3.IntegrityError:
        raise web.HTTPBadRequest(text="名称已存在")
    except (ValueError, KeyError, TypeError):
        raise web.HTTPBadRequest(text="参数错误")


async def action(r):
    d = await r.json()
    op = d["op"]
    if op == "login":
        check(isinstance(d["password"], str) and len(d["password"]) <= 256)
        key = r.remote
        t = time.time()
        attempts[key] = [v for v in attempts.get(key, []) if v > t - 60]
        if len(attempts[key]) >= 10:
            raise web.HTTPTooManyRequests(text="请稍后重试")
        attempts[key].append(t)
        u = one("select * from users where name=? and enabled=1", d["name"])
        if not u or not secrets.compare_digest(
            u["password"], digest(d["password"], u["password"].split(":")[0])
        ):
            raise web.HTTPUnauthorized(text="账号或密码错误")
        attempts[key].pop()
        for expired, (_, until) in list(sessions.items()):
            if until < t:
                sessions.pop(expired)
        sid = secrets.token_urlsafe(32)
        sessions[sid] = (u["id"], t + 43200)
        res = web.json_response(True)
        res.set_cookie(
            "team",
            sid,
            httponly=True,
            samesite="Strict",
            secure=r.headers["Origin"].startswith("https:"),
            path="/",
        )
        audit(u, None, "login")
        return res
    u = user(r)
    pid = int(d.get("pid") or 0)
    uid = int(d.get("uid") or 0)
    if op == "logout":
        sessions.pop(r.cookies["team"], None)
    elif op == "password":
        db.execute(
            "update users set password=? where id=?", (password(d["password"]), u["id"])
        )
        revoke(u["id"])
    elif op == "member":
        _, role = access(u, pid)
        allow(role == "manager" and (u["admin"] or uid != u["id"]))
        check(
            d["role"] in ("manager", "tester", "viewer", "remove")
            and one("select id from users where id=?", uid)
        )
        if d["role"] == "remove":
            db.execute("delete from grants where pid=? and uid=?", (pid, uid))
        else:
            db.execute(
                "insert or replace into grants values(?,?,?)", (pid, uid, d["role"])
            )
    elif op == "engine":
        _, role = access(u, pid)
        allow(role == "manager")
        check(d["engine"] in ("playwright", "ego"))
        db.execute("update projects set engine=? where id=?", (d["engine"], pid))
    else:
        allow(u["admin"])
        if op == "profile":
            name = d["name"].strip()
            check(name and len(name) <= 80 and name not in models, "名称为空或已存在")
            entry = dict(
                provider=d["provider"],
                model=d["model"].strip(),
                base_url=d["base_url"].strip(),
                api_key=d["api_key"],
                local=d["scope"] == "local",
                vision=d["vision"] == "yes",
                ego_options=int(d["ego_options"]),
            )
            validate_model(entry)
            tmp = profiles_file.with_suffix(".new")
            tmp.write_text(json.dumps({**custom, name: entry}))
            tmp.replace(profiles_file)
            custom[name] = models[name] = entry
        elif op in ("project", "user"):
            name = d["name"].strip()
            check(1 <= len(name) <= 80)
            if op == "user":
                db.execute(
                    "insert into users(name,password,admin) values(?,?,0)",
                    (name, password(d["password"])),
                )
            else:
                check(d["profile"] in models and d["engine"] in ("playwright", "ego"))
                pid = db.execute(
                    "insert into projects(name,engine,profile) values(?,?,?)",
                    (name, d["engine"], d["profile"]),
                ).lastrowid
        elif op == "toggle":
            check(uid != u["id"])
            db.execute(
                "update users set enabled=1-enabled where id=? and admin=0", (uid,)
            )
            revoke(uid)
        elif op == "model":
            check(d["profile"] in models)
            async with locks.setdefault(pid, asyncio.Lock()):
                check(not busy(pid), "项目仍有任务，请结束后切换")
                await stop(pid)
                db.execute(
                    "update projects set profile=? where id=?", (d["profile"], pid)
                )
        else:
            raise web.HTTPBadRequest()
    audit(u, pid, op + " " + str(uid) + " " + d.get("role", ""))
    return web.json_response(True)


async def state(r):
    u = user(r)
    ps = rows(
        "select p.*,g.role from projects p left join grants g on p.id=g.pid and g.uid=? where ? or g.role is not null",
        u["id"],
        u["admin"],
    )
    for p in ps:
        if u["admin"]:
            p["role"] = "manager"
        p["active"] = p["id"] in processes
        p["model"] = models.get(p["profile"], {}).get("model", "配置缺失")
    managed = [p["id"] for p in ps if p["role"] == "manager"]
    return web.json_response(
        dict(
            user=dict(u),
            projects=ps,
            models=list(models) if u["admin"] else [],
            users=rows("select id,name,enabled,admin from users")
            if u["admin"] or managed
            else [],
            grants=[g for g in rows("select * from grants") if g["pid"] in managed],
        )
    )


def work(pid):
    return ROOT / str(pid) / "work"


def history(pid, q, *args):
    path = work(pid) / ".hercules/history.db"
    if not path.exists():
        return []
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(t) for t in conn.execute(q, args)]
    finally:
        conn.close()


def busy(pid):
    return bool(
        history(
            pid,
            "select id from runs where status in ('running','paused','queued','needs_approval','needs_plan_approval') limit 1",
        )
    )


async def stop(pid):
    rec = processes.pop(pid, None)
    if rec and rec[0].returncode is None:
        rec[0].terminate()
        await rec[0].wait()


async def start(pid):
    async with locks.setdefault(pid, asyncio.Lock()):
        if pid in processes and processes[pid][0].returncode is None:
            return processes[pid][1:]
        p = one("select * from projects where id=?", pid)
        if p["profile"] not in models:
            raise web.HTTPServiceUnavailable(text="模型配置缺失")
        m = models[p["profile"]]
        home = ROOT / str(pid) / "home"
        home.mkdir(parents=True, exist_ok=True)
        project = work(pid)
        project.mkdir(exist_ok=True)
        local = m.get("local", False)
        cfg = {
            "llm": dict(
                provider=m["provider"],
                model=m["model"],
                base_url=m["base_url"],
                tier="comfortable",
                api_key_env="TEAM_MODEL_KEY",
            ),
            "decider": {"backend": "local"},
            "egress": dict(
                policy="local" if local else "hybrid",
                local_hosts=[urlsplit(m["base_url"]).hostname] if local else [],
            ),
        }
        (home / "config.yaml").write_text(yaml.safe_dump(cfg))
        env = {
            k: os.environ[k]
            for k in (
                "PATH",
                "LANG",
                "PLAYWRIGHT_BROWSERS_PATH",
                "MODEL_PARALLEL",
                "SSL_CERT_FILE",
            )
            if k in os.environ
        }
        env.update(
            HOME=str(home.parent),
            HERCULES_HOME=str(home),
            HERCULES_TELEMETRY="0",
            TEAM_MODEL_KEY=m.get("api_key", ""),
            TEAM_SLOTS=str(ROOT / "slots"),
            TEAM_VISION="1" if m.get("vision", m["provider"] == "vllm") else "0",
            TEAM_EGO_OPTIONS=str(m.get("ego_options", 16)),
            PYTHONPATH=str(HERE.parent),
            PYTHONUNBUFFERED="1",
        )
        with (home / "log").open("ab") as log:
            proc = await asyncio.create_subprocess_exec(
                str(Path(sys.executable).parent / "hercules"),
                "serve",
                "--project",
                str(project),
                "--port",
                "0",
                "--parallel",
                "1",
                cwd=project,
                env=env,
                stdout=log,
                stderr=log,
            )
        for _ in range(300):
            if proc.returncode is not None:
                break
            try:
                info = json.loads((home / "daemon.json").read_text())
                if info["pid"] == proc.pid:
                    processes[pid] = (
                        proc,
                        "http://127.0.0.1:" + str(info["port"]),
                        info["token"],
                    )
                    return processes[pid][1:]
            except (OSError, ValueError):
                pass
            await asyncio.sleep(0.1)
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise web.HTTPServiceUnavailable(text=f"启动失败，请检查项目 {pid}/home/log")


def report(pid, rid):
    path = work(pid) / ".hercules/runs" / rid / "run.json"
    if not path.is_file():
        raise web.HTTPNotFound(text="报告尚未生成")
    data = json.loads(path.read_text())
    esc = lambda v: html.escape(str(v or ""))
    info = history(pid, "select title,source_json from runs where id=?", rid)
    src = json.loads(info[0]["source_json"] or "{}") if info else {}
    title = esc(info[0]["title"] if info else rid)
    out = [
        "<!doctype html><meta charset=utf-8><title>Hercules 测试报告</title><style>body{max-width:900px;margin:5% auto;font:16px/1.7 sans-serif;color:#172d46}article{border-top:1px solid #ddd;padding:16px 0}img{max-width:100%}pre{white-space:pre-wrap}</style>",
        f"<h1>{title}</h1>项目 {pid} · {rid} · {esc(src.get('team_engine', 'playwright'))}<h2>{esc(data['status'])} · {data.get('duration_s', 0)} s</h2>",
    ]
    budget = 12 * 1024**2
    for s in data.get("steps", []):
        out.append(
            f"<article><b>{s['index']}. {esc(s['action'])}</b> · {esc(s['status'])} · {s['duration_ms']} ms<br>预期　{esc(s.get('expected'))}<br>实际　{esc(s.get('actual'))}"
        )
        for name in [*s.get("evidence", []), f"steps/{s['index']}/plain.jpg"]:
            img = (path.parent / name).resolve()
            if (
                img.name == "plain.jpg"
                and img.is_relative_to(path.parent.resolve())
                and img.is_file()
                and img.stat().st_size <= budget
            ):
                raw = img.read_bytes()
                budget -= len(raw)
                out.append(
                    '<img src="data:image/jpeg;base64,'
                    + base64.b64encode(raw).decode()
                    + '">'
                )
                break
        out.append("</article>")
    out.append(
        "<pre>"
        + esc(
            json.dumps(
                data.get("failure") or data.get("assertions"),
                ensure_ascii=False,
                indent=2,
            )
        )
        + "</pre>截图按步骤嵌入，最多 12 MiB。完整证据和录像请查看在线记录。"
    )
    return web.Response(
        text="".join(out),
        content_type="text/html",
        headers={
            "Content-Disposition": f'attachment; filename="{rid}.html"',
            "Cache-Control": "no-store",
        },
    )


async def proxy(r):
    u = user(r)
    pid = int(r.match_info["pid"])
    p, role = access(u, pid)
    path = "/" + r.match_info["tail"]
    check(
        not any(s in (".", "..") for s in path.split("/"))
        and not any(c in path for c in "%?#\\\x00")
    )
    rid = re.fullmatch("/report/([a-zA-Z0-9_.-]+)", path)
    if rid and r.method == "GET":
        return report(pid, rid[1])
    allow(path not in ("/login", "/api/login-url", "/api/shutdown"))
    live = re.fullmatch("/api/runs/([^/]+)/screencast", path)
    if live:
        allow(role != "viewer")
    if r.method not in ("GET", "HEAD"):
        allow(role != "viewer")
        if role == "tester":
            allow(
                path.startswith(
                    ("/api/runs", "/api/cases", "/api/folders", "/api/plans")
                )
                and r.method != "DELETE"
            )
        control = re.fullmatch(
            "/api/runs/([^/]+)/(control|input|cancel|resume|approve)", path
        )
        if control:
            rec = history(pid, "select source_json from runs where id=?", control[1])
            if role != "manager":
                allow(
                    rec
                    and json.loads(rec[0]["source_json"] or "{}").get("team_uid")
                    == str(u["id"])
                )
            if control[2] in ("control", "input"):
                key = (pid, control[1])
                owner, expiry = leases.get(key, (None, 0))
                if owner != u["id"] and expiry > time.time():
                    raise web.HTTPConflict(text="另一用户正在控制")
                leases[key] = (u["id"], time.time() + 30)
        audit(u, pid, r.method + " " + path)
    engine = r.headers.get("X-Team-Engine", "default")
    if engine == "default":
        engine = p["engine"]
    check(engine in ("ego", "playwright"))
    last_used[pid] = time.monotonic()
    base, token = await start(pid)
    headers = {
        "Authorization": "Bearer " + token,
        "X-Team-Engine": engine,
        "X-Team-Uid": str(u["id"]),
    }
    client = r.app["http"]
    if live:
        async with client.ws_connect(
            base + path, headers=headers, max_msg_size=10 * 1024**2
        ) as upstream:
            sock = web.WebSocketResponse(heartbeat=15)
            await sock.prepare(r)

            async def drain():
                async for _ in sock:
                    pass
                await upstream.close()

            task = asyncio.create_task(drain())
            try:
                async for msg in upstream:
                    if access(user(r), pid)[1] == "viewer":
                        break
                    if msg.type == WSMsgType.BINARY:
                        await sock.send_bytes(msg.data)
                    elif msg.type == WSMsgType.TEXT:
                        await sock.send_str(msg.data)
            finally:
                task.cancel()
                await sock.close()
            return sock
    for h in ["Content-Type", "Range", "Last-Event-ID", "Accept"]:
        if h in r.headers:
            headers[h] = r.headers[h]
    async with client.request(
        r.method,
        base + path,
        params=r.query,
        headers=headers,
        data=await r.read(),
        allow_redirects=False,
    ) as resp:
        out = web.StreamResponse(
            status=resp.status,
            headers={
                k: v
                for k, v in resp.headers.items()
                if k.lower()
                in (
                    "content-type",
                    "content-disposition",
                    "content-range",
                    "accept-ranges",
                    "content-security-policy",
                    "x-content-type-options",
                )
            },
        )
        out.headers["Cache-Control"] = "no-store"
        await out.prepare(r)
        async for chunk in resp.content.iter_any():
            access(user(r), pid)
            await out.write(chunk)
        return out


async def idle_cleanup():
    while True:
        await asyncio.sleep(60)
        for pid in list(processes):
            async with locks.setdefault(pid, asyncio.Lock()):
                if time.monotonic() - last_used.get(pid, 0) > 1800 and not busy(pid):
                    await stop(pid)


last_used = {}


async def resources(app):
    async with ClientSession(
        cookie_jar=DummyCookieJar(), timeout=ClientTimeout(total=None, sock_connect=8)
    ) as client:
        app["http"] = client
        cleanup = asyncio.create_task(idle_cleanup())
        yield
        cleanup.cancel()
        await asyncio.gather(cleanup, return_exceptions=True)
        await asyncio.gather(*(stop(pid) for pid in list(processes)))


async def home(r):
    return web.FileResponse(HERE / "index.html", headers={"X-Frame-Options": "DENY"})


async def health(r):
    return web.Response(text="ok")


def app():
    import testzeus_hercules

    a = web.Application(middlewares=[guard], client_max_size=32 * 1024**2)
    a.cleanup_ctx.append(resources)
    a.router.add_get("/", home)
    a.router.add_get("/healthz", health)
    a.router.add_get("/state", state)
    a.router.add_post("/action", action)
    a.router.add_static(
        "/assets", Path(testzeus_hercules.__file__).parent / "ui/static/assets"
    )
    a.router.add_route("*", r"/p/{pid:\d+}/{tail:.*}", proxy)
    return a


if __name__ == "__main__":
    web.run_app(
        app(), host=os.getenv("TEAM_BIND", "0.0.0.0"), port=7373, access_log=None
    )
