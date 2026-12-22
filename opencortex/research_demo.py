"""Run both discovery directions with temporary local data."""

import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .connectors import FolderConnector, SQLiteConnector
from .research import Monitor, Source, Trigger


def demo(root: Path):
    docs = root / "docs"
    docs.mkdir()
    brief = docs / "brief.md"
    brief.write_text("Quarterly review\n")
    links = root / "links"
    links.mkdir()
    (links / "projects.json").write_text('{"project":"PX-42","supplier":{"code":"V17"}}')
    database = root / "operations.db"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE orders(id INTEGER PRIMARY KEY, supplier TEXT, delivery TEXT)")
        db.execute("INSERT INTO orders VALUES (1,'V17','delayed until July')")
    monitor = Monitor(root / "state.db", {
        "briefs": Source(FolderConnector(docs), Trigger(intent="delivery")),
        "directory": Source(FolderConnector(links)),
        "operations": Source(SQLiteConnector(database, "orders", "id"), Trigger(intent="launch")),
    }, can_decide=True)
    monitor.tick()
    brief.write_text("Quarterly review\nPX-42 launch planned for June.\n")
    monitor.tick()
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("UPDATE orders SET delivery='delayed until August'")
    monitor.tick()
    return monitor


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        for review in demo(Path(folder)).reviews():
            print(review["message"])
            for node in review["trail"]["nodes"]:
                print(" ", node["source"], node["key"], "revision",
                      node["facts"][0]["provenance_metadata"]["sequence"])
