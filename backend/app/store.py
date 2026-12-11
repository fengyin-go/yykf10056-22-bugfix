"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            # 发布申请/变更核验回执是运行期凭据，不混进业务模块列表。
            db.execute(
                "CREATE TABLE IF NOT EXISTS publications ("
                "request_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    @contextmanager
    def transaction(self, *modules):
        """一次事务内读写多个模块，退出时统一提交。

        发布计划需要同时核对季末计划、变更签收和发布凭据，只有把三者放进
        同一个写事务，才能保证“发布取到的签收项”与“签收被哪次发布消费”
        不会互相踩踏。

        事务可重入：内层调用只把新模块并入当前事务，避免同一连接重复
        BEGIN IMMEDIATE 把数据库锁死。
        """
        active = self.active.get()
        if active is not None:
            db, records = active
            for module in modules:
                if module not in records:
                    records[module] = self.read(db, module)
            yield records
            return

        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = {module: self.read(db, module) for module in modules}
            token = self.active.set((db, records))
            try:
                yield records
                for module, rows in records.items():
                    db.execute(
                        "INSERT INTO modules(name, records) VALUES (?, ?) "
                        "ON CONFLICT(name) DO UPDATE SET records=excluded.records",
                        (module, json.dumps(rows, ensure_ascii=False)),
                    )
            finally:
                self.active.reset(token)

    @contextmanager
    def edit(self, module):
        with self.transaction(module) as records:
            yield records[module]

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, records = active
            if module in records:
                return records[module]
            return self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    # ---- 发布申请 / 变更核验回执 ----

    @staticmethod
    def _read_publication(db, request_id: str):
        row = db.execute(
            "SELECT payload FROM publications WHERE request_id=?", (request_id,)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def publication(self, request_id: str):
        active = self.active.get()
        if active:
            return self._read_publication(active[0], request_id)
        with closing(self.connect()) as db:
            return self._read_publication(db, request_id)

    @staticmethod
    def _all_publications(db):
        return [
            json.loads(payload)
            for (payload,) in db.execute(
                "SELECT payload FROM publications ORDER BY rowid"
            )
        ]

    def publications(self, plan_id: int | None = None):
        active = self.active.get()
        if active:
            records = self._all_publications(active[0])
        else:
            with closing(self.connect()) as db:
                records = self._all_publications(db)
        if plan_id is not None:
            records = [item for item in records if item.get("plan_id") == plan_id]
        return records

    def save_publication(self, record: dict):
        active = self.active.get()
        encoded = json.dumps(record, ensure_ascii=False)
        if active:
            active[0].execute(
                "INSERT INTO publications(request_id, payload) VALUES (?, ?) "
                "ON CONFLICT(request_id) DO UPDATE SET payload=excluded.payload",
                (record["request_id"], encoded),
            )
            return
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO publications(request_id, payload) VALUES (?, ?) "
                "ON CONFLICT(request_id) DO UPDATE SET payload=excluded.payload",
                (record["request_id"], encoded),
            )

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
