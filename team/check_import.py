"""Run only on a disposable empty PostgreSQL database."""

import os
import tempfile
from pathlib import Path
from team import database
from testzeus_hercules.daemon.store import RunStore


def main():
    url = os.environ.pop("TEAM_DATABASE_URL")
    assert url and os.getenv("TEAM_TEST_EMPTY_DB") == "1"
    database.URL = ""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        db = database.platform(root)
        db.execute("insert into users values (2,'测试','hash',1,1)")
        db.execute("insert into projects values (7,'项目','ego','Qwen4')")
        db.execute("insert into grants values (7,2,'manager')")
        db.execute("insert into audit(uid,pid,event) values(2,7,'login')")
        db.close()
        path = root / "7/work/.hercules/history.db"
        store = RunStore(path)
        store.create_run(
            "a",
            case={"title": "用例"},
            options={},
            source={"batch": "x", "folder": "f", "path": "p"},
        )
        store.add_event("a", "test", {"text": "截图"})
        store.close()
        os.environ.update(
            TEAM_DATABASE_URL=url, TEAM_PROJECT_ID="7", TEAM_IMPORT_SQLITE="0"
        )
        database.URL = url
        try:
            database.platform(root)
        except RuntimeError as err:
            assert "TEAM_IMPORT_SQLITE" in str(err)
        else:
            raise AssertionError("silent migration")
        os.environ["TEAM_IMPORT_SQLITE"] = "1"
        database.platform(root).close()
        db = database.platform(root)
        assert (
            db.execute("select password from users where id=2").fetchone()["password"]
            == "hash"
        )
        assert db.execute("select role from grants").fetchone()["role"] == "manager"
        assert db.execute("select count(*) n from audit").fetchone()["n"] == 1
        assert (
            db.execute(
                "insert into projects(name) values('new') returning id"
            ).fetchone()["id"]
            == 8
        )
        db.close()
        store = RunStore(path)
        assert store.queued() == ["a"]
        assert store.list_runs(batch="x")[0]["title"] == "用例"
        assert store.batch_runs("x")[0]["folder"] == "f"
        assert store.events("a")[0]["data"]["text"] == "截图"
        assert store.add_event("a", "finish", {}) == 2
        assert store.transition("a", ["queued"], "running")
        assert store.recover_after_restart() == ["a"]
        store.close()
        for database.URL, target in [(url, root / "7"), ("", root)]:
            try:
                database.platform(target)
            except RuntimeError:
                continue
            raise AssertionError("unsafe data pairing")
        print(
            "PASS SQLite import, identity, grants, events, queue, restart and storage guard"
        )


if __name__ == "__main__":
    main()
