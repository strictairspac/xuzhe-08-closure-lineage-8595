from sqlalchemy import Connection, text

TABLES = (
    "CREATE TEMP TABLE parts (code TEXT PRIMARY KEY) ON COMMIT DROP",
    """CREATE TEMP TABLE repair_links (
        parent TEXT REFERENCES parts(code), child TEXT REFERENCES parts(code),
        PRIMARY KEY(parent, child)
    ) ON COMMIT DROP""",
    """CREATE TEMP TABLE repair_closure (
        ancestor TEXT REFERENCES parts(code), descendant TEXT REFERENCES parts(code),
        paths BIGINT NOT NULL CHECK (paths > 0),
        PRIMARY KEY(ancestor, descendant)
    ) ON COMMIT DROP""",
)


class GraphStore:
    def __init__(self, connection: Connection, codes: list[str]):
        self.connection = connection
        for ddl in TABLES:
            self.connection.execute(text(ddl))
        self.connection.execute(text("INSERT INTO parts VALUES (:code)"), [{"code": code} for code in codes])
        self.connection.execute(text("INSERT INTO repair_closure SELECT code, code, 1 FROM parts"))

    def path_count(self, parent: str, child: str) -> int:
        return self.connection.execute(text(
            "SELECT paths FROM repair_closure WHERE ancestor=:parent AND descendant=:child"
        ), {"parent": parent, "child": child}).scalar_one_or_none() or 0

    def connected(self, parent: str, child: str) -> bool:
        return bool(self.connection.execute(text(
            "SELECT EXISTS (SELECT 1 FROM repair_links WHERE parent=:parent AND child=:child)"
        ), {"parent": parent, "child": child}).scalar_one())

    def change(self, parent: str, child: str, add: bool) -> list[dict]:
        affected = self.connection.execute(text("""
            SELECT upstream.ancestor, downstream.descendant,
                   upstream.paths * downstream.paths AS contribution,
                   COALESCE(existing.paths, 0) AS previous
            FROM (repair_closure upstream CROSS JOIN repair_closure downstream)
            LEFT JOIN repair_closure existing ON existing.ancestor = upstream.ancestor
                AND existing.descendant = downstream.descendant
            WHERE upstream.descendant=:parent AND downstream.ancestor=:child
        """), {"parent": parent, "child": child}).mappings().all()

        if add:
            self.connection.execute(text("INSERT INTO repair_links VALUES (:parent, :child)"),
                                    {"parent": parent, "child": child})
        else:
            self.connection.execute(text("DELETE FROM repair_links WHERE parent=:parent AND child=:child"),
                                    {"parent": parent, "child": child})

        changes = []
        sign = 1 if add else -1
        for row in sorted(affected, key=lambda item: (item["ancestor"], item["descendant"])):
            count = row["previous"] + sign * row["contribution"]
            if count < 0:
                raise RuntimeError("removed edge contributed more than the stored path count")
            changes.append({
                "ancestor": row["ancestor"], "descendant": row["descendant"],
                "before": row["previous"], "after": count,
            })
        remaining = [change for change in changes if change["after"]]
        vanished = [change for change in changes if not change["after"]]
        if remaining:
            self.connection.execute(text("""
                INSERT INTO repair_closure VALUES (:ancestor, :descendant, :after)
                ON CONFLICT (ancestor, descendant) DO UPDATE SET paths = excluded.paths
            """), remaining)
        if vanished:
            self.connection.execute(text(
                "DELETE FROM repair_closure WHERE ancestor=:ancestor AND descendant=:descendant"
            ), vanished)
        return changes

    def snapshot(self) -> dict[tuple[str, str], int]:
        rows = self.connection.execute(text("SELECT ancestor, descendant, paths FROM repair_closure"))
        return {(ancestor, descendant): paths for ancestor, descendant, paths in rows}
