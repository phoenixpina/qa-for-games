import sqlite3

import pytest

import app as app_module
import database


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Create a Flask client that uses a fresh temporary SQLite database."""
    test_database = tmp_path / "test_qa_for_games.db"
    monkeypatch.setattr(database, "DATABASE", test_database)
    monkeypatch.setattr(app_module, "DATABASE", test_database)

    database.initialize_database()
    app_module.app.config.update(TESTING=True)

    with app_module.app.test_client() as test_client:
        test_client.post(
            "/register",
            data={
                "username": "test-manager",
                "password": "test-password-123",
            },
        )
        test_client.post(
            "/login",
            data={
                "username": "test-manager",
                "password": "test-password-123",
            },
        )
        yield test_client


@pytest.fixture
def connection(tmp_path, monkeypatch):
    """Provide the temporary database connection used by the test client."""
    test_database = tmp_path / "test_qa_for_games.db"
    monkeypatch.setattr(database, "DATABASE", test_database)
    monkeypatch.setattr(app_module, "DATABASE", test_database)
    database.initialize_database()

    connection = sqlite3.connect(test_database)
    connection.row_factory = sqlite3.Row
    yield connection
    connection.close()
