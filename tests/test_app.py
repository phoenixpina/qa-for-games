import sqlite3


def create_project(client, name="Demo Game"):
    response = client.post(
        "/projects",
        data={"name": name, "description": "A test project"},
        follow_redirects=True,
    )
    assert response.status_code == 200


def create_suite(client, project_id=1, name="Player Controls"):
    response = client.post(
        "/suites",
        data={
            "project_id": project_id,
            "name": name,
            "description": "Tests for player controls",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200


def create_test_case(client, suite_id=1, title="Player can jump", priority="High"):
    response = client.post(
        f"/suites/{suite_id}",
        data={
            "title": title,
            "steps": "Press the jump button",
            "expected_result": "The player jumps",
            "priority": priority,
        },
        follow_redirects=True,
    )
    assert response.status_code == 200


def record_execution(client, test_case_id=1, result="Failed"):
    response = client.post(
        f"/test-cases/{test_case_id}/execute",
        data={"result": result, "notes": "Recorded by an automated test"},
        follow_redirects=True,
    )
    assert response.status_code == 200


def create_failed_test(client):
    create_project(client)
    create_suite(client)
    create_test_case(client)
    record_execution(client)


def create_defect(client, title="Player cannot jump", test_case_id=1):
    response = client.post(
        "/defects",
        data={
            "test_case_id": test_case_id,
            "title": title,
            "description": "The jump action does not work.",
            "reproduction_steps": "1. Start the game\n2. Press jump",
            "expected_result": "The player jumps",
            "actual_result": "The player stays on the ground",
            "severity": "High",
            "priority": "High",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200


def test_project_and_suite_can_be_created(client, connection):
    create_project(client)
    create_suite(client)

    project = connection.execute("SELECT name FROM projects").fetchone()
    suite = connection.execute("SELECT name FROM test_suites").fetchone()

    assert project["name"] == "Demo Game"
    assert suite["name"] == "Player Controls"


def test_incorrect_password_is_rejected(client):
    client.get("/logout")
    response = client.post(
        "/login",
        data={"username": "test-manager", "password": "wrong-password"},
    )

    assert response.status_code == 200
    assert b"Invalid username or password" in response.data


def test_second_account_can_create_its_own_project(client):
    create_project(client, name="First User Game")
    client.get("/logout")
    client.post(
        "/register",
        data={
            "username": "test-tester",
            "password": "test-password-123",
        },
    )
    client.post(
        "/login",
        data={
            "username": "test-tester",
            "password": "test-password-123",
        },
    )

    response = client.post(
        "/projects",
        data={"name": "Second User Game", "description": "Own project"},
    )

    assert response.status_code == 200
    projects_page = client.get("/projects")
    assert b"Second User Game" in projects_page.data
    assert b"First User Game" not in projects_page.data


def test_test_case_saves_priority(client, connection):
    create_project(client)
    create_suite(client)
    create_test_case(client, priority="Critical")

    test_case = connection.execute(
        "SELECT title, priority FROM test_cases"
    ).fetchone()

    assert test_case["title"] == "Player can jump"
    assert test_case["priority"] == "Critical"


def test_failed_execution_is_saved_and_available_for_defects(client, connection):
    create_failed_test(client)

    execution = connection.execute(
        "SELECT result, notes FROM test_executions"
    ).fetchone()
    defects_page = client.get("/defects")

    assert execution["result"] == "Failed"
    assert "Recorded by an automated test" in execution["notes"]
    assert b"Player can jump" in defects_page.data


def test_defect_links_to_failed_test_case(client):
    create_failed_test(client)
    create_defect(client)

    defect_page = client.get("/defect-suites/1")

    assert defect_page.status_code == 200
    assert b"Player cannot jump" in defect_page.data
    assert b"/suites/1#test-case-1" in defect_page.data


def test_test_case_search_and_filters_work(client):
    create_project(client)
    create_suite(client)
    create_test_case(client, title="Player can jump", priority="High")
    record_execution(client, result="Failed")

    matching_results = client.get(
        "/test-cases?q=jump&priority=High&result=Failed"
    )
    non_matching_results = client.get(
        "/test-cases?q=jump&priority=Low"
    )

    assert b"Player can jump" in matching_results.data
    assert b"No test cases matched" in non_matching_results.data


def test_defect_search_and_filters_work(client):
    create_failed_test(client)
    create_defect(client, title="Jumping is broken")

    matching_results = client.get(
        "/defects?q=Jumping&severity=High&status=Open"
    )
    non_matching_results = client.get(
        "/defects?q=Jumping&severity=Low"
    )

    assert b"Jumping is broken" in matching_results.data
    assert b"No defects matched" in non_matching_results.data


def test_dashboard_reports_current_totals(client):
    create_project(client)
    create_suite(client)
    create_test_case(client, title="Passed test")
    record_execution(client, result="Passed")
    create_test_case(client, title="Failed test")
    record_execution(client, test_case_id=2, result="Failed")
    create_test_case(client, title="Blocked test")
    record_execution(client, test_case_id=3, result="Blocked")
    create_defect(client, test_case_id=2)

    dashboard = client.get("/")

    assert b"3" in dashboard.data
    assert b"Passed executions" in dashboard.data
    assert b"Failed executions" in dashboard.data
    assert b"Blocked executions" in dashboard.data
    assert b"Open defects" in dashboard.data
