import sys
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import production_repository as pr
import prospective_collection as pc


class FakeConn:
    """Connection double that counts rollbacks and closes."""

    def __init__(self):
        """Start open and healthy."""
        self.closed, self.broken, self.rollbacks = False, False, 0

    def rollback(self):
        """Count a rollback."""
        self.rollbacks += 1

    def close(self):
        """Mark closed."""
        self.closed = True


@pytest.fixture
def repo(monkeypatch):
    """A repository whose psycopg.connect hands out FakeConn objects, recorded on `.made`."""
    made = []

    def connect(*args, **kwargs):
        """Open one fake connection."""
        conn = FakeConn()
        made.append(conn)
        return conn

    monkeypatch.setattr(pr, "psycopg", SimpleNamespace(connect=connect))
    repository = pr.ProductionRepository("postgresql://user@host/db")
    repository.made = made
    return repository


def use(repository, times):
    """Call connect() the given number of times."""
    for _ in range(times):
        with repository.connect():
            pass


def test_without_sharing_every_connect_opens_and_closes_its_own_connection(repo):
    """Default behaviour is unchanged: three calls, three connections, all closed."""
    use(repo, 3)
    assert len(repo.made) == 3 and all(conn.closed for conn in repo.made)


def test_shared_connection_opens_once_and_closes_at_block_exit(repo):
    """Three calls inside the block use one connection, roll back after each, and it closes only when the block ends."""
    with repo.shared_connection():
        use(repo, 3)
        assert len(repo.made) == 1 and not repo.made[0].closed
    assert repo.made[0].closed and repo.made[0].rollbacks == 3
    use(repo, 1)
    assert len(repo.made) == 2 and repo._reuse is None


def test_an_error_rolls_back_and_keeps_a_healthy_connection_but_drops_a_broken_one(repo):
    """A failed call rolls back and re-raises; a broken connection is closed and the next call opens a new one."""
    with repo.shared_connection():
        with pytest.raises(RuntimeError):
            with repo.connect():
                raise RuntimeError("bad statement")
        assert len(repo.made) == 1 and repo.made[0].rollbacks == 1 and not repo.made[0].closed
        with pytest.raises(RuntimeError):
            with repo.connect():
                repo.made[0].broken = True
                raise RuntimeError("link down")
        assert repo.made[0].closed
        use(repo, 1)
        assert len(repo.made) == 2 and not repo.made[1].closed


def test_other_threads_keep_their_own_connections_and_nesting_joins_the_outer_block(repo):
    """Only the owning thread reuses; a second thread gets a private connection that closes; a nested block does not reopen or close early."""
    with repo.shared_connection():
        use(repo, 1)
        worker = threading.Thread(target=use, args=(repo, 1))
        worker.start()
        worker.join()
        assert len(repo.made) == 2 and repo.made[1].closed and not repo.made[0].closed
        with repo.shared_connection():
            use(repo, 1)
        assert len(repo.made) == 2 and not repo.made[0].closed
    assert repo.made[0].closed


def test_store_order_books_runs_inside_the_shared_connection_when_offered():
    """The wrapper enters shared_connection() around the whole stage and leaves it afterwards, passing arguments through."""
    events = []

    class Repo:
        """Repository double exposing only shared_connection."""

        @contextmanager
        def shared_connection(self):
            """Record entry and exit."""
            events.append("enter")
            yield
            events.append("exit")

    writer = SimpleNamespace(repository=Repo())
    result = pc.store_order_books(writer, {}, [], budget_seconds=5)
    assert events == ["enter", "exit"] and result["stored"] == 0 and result["not_attempted"] == 0


def test_constructor_falls_back_to_database_url_and_starts_unshared(monkeypatch):
    """The URL comes from DATABASE_URL when not passed, no sharing is active, and a bad schema mode is rejected."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://user@host/db")
    repository = pr.ProductionRepository()
    assert repository.configured and repository._reuse is None
    with pytest.raises(ValueError):
        pr.ProductionRepository("postgresql://user@host/db", schema_mode="other")


def test_a_nested_call_does_not_roll_back_the_outer_calls_work(repo):
    """Only the outermost connect() rolls back on exit; an inner call leaves the outer transaction alone."""
    with repo.shared_connection():
        with repo.connect():
            with repo.connect():
                pass
            assert repo.made[0].rollbacks == 0
        assert repo.made[0].rollbacks == 1
