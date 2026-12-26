import threading

from src.db.database import _connect, get_connection, init_db


def test_every_connection_has_busy_timeout(tmp_path) -> None:
    db = tmp_path / "t.db"
    init_db(db)
    conn = _connect(db)
    try:
        val = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        assert val == 30000
    finally:
        conn.close()


def test_concurrent_writes_no_locked_errors(tmp_path) -> None:
    db = tmp_path / "t.db"
    init_db(db)
    errors: list[BaseException] = []

    def worker(n: int) -> None:
        try:
            for i in range(20):
                with get_connection(db) as conn:
                    conn.execute(
                        "INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (f"job-{n}-{i}", "cad", "generate", "completed", 0.0, "{}", None, None, "now", "now"),
                    )
                    conn.commit()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    assert not errors, errors
    with get_connection(db) as conn:
        count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    assert count == 160
