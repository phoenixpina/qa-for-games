import sqlite3
import os
import uuid
from functools import wraps
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from database import DATABASE, initialize_database

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-only-change-this-key")
app.config["UPLOAD_FOLDER"] = os.path.join(
    app.root_path, "static", "uploads", "defects"
)

ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}


def save_defect_attachment(uploaded_file):
    """Save a valid defect screenshot and return its stored filename."""
    if uploaded_file is None or not uploaded_file.filename:
        return None

    original_name = secure_filename(uploaded_file.filename)
    if (
        not original_name
        or "." not in original_name
        or original_name.rsplit(".", 1)[1].lower()
        not in ALLOWED_IMAGE_EXTENSIONS
    ):
        return False

    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}_{original_name}"
    uploaded_file.save(os.path.join(app.config["UPLOAD_FOLDER"], stored_name))
    return stored_name


def login_required(view):
    @wraps(view)
    def wrapped_view(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped_view


def current_user_id():
    return session.get("user_id")


@app.context_processor
def add_current_user():
    return {"current_username": session.get("username")}


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")

        if not username or len(password) < 8:
            flash("Enter a username and a password with at least 8 characters.")
            return render_template("register.html")

        connection = sqlite3.connect(DATABASE)
        try:
            connection.execute(
                """
                INSERT INTO users (username, password_hash)
                VALUES (?, ?)
                """,
                (username, generate_password_hash(password))
            )
            connection.commit()
        except sqlite3.IntegrityError:
            connection.close()
            flash("That username is already in use.")
            return render_template("register.html")
        connection.close()
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        connection = sqlite3.connect(DATABASE)
        connection.row_factory = sqlite3.Row
        user = connection.execute(
            "SELECT id, username, password_hash FROM users WHERE username = ?",
            (username,)
        ).fetchone()
        connection.close()

        if user is None or not check_password_hash(user["password_hash"], password):
            flash("Invalid username or password.")
            return render_template("login.html")

        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]

        # Claim records created before accounts existed for the first account
        # that logs in after this migration.
        connection = sqlite3.connect(DATABASE)
        connection.execute(
            "UPDATE projects SET owner_id = ? WHERE owner_id IS NULL",
            (user["id"],)
        )
        connection.commit()
        connection.close()

        next_page = request.args.get("next", "")
        if next_page.startswith("/"):
            return redirect(next_page)
        return redirect(url_for("dashboard"))

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


def get_reporting_stats():
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    stats = connection.execute(
        """
        SELECT
            (
                SELECT COUNT(*) FROM test_cases
                JOIN projects ON projects.id = test_cases.project_id
                WHERE projects.owner_id = ?
            ) AS total_test_cases,
            (
                SELECT COUNT(*) FROM test_executions
                JOIN test_cases ON test_cases.id = test_executions.test_case_id
                JOIN projects ON projects.id = test_cases.project_id
                WHERE projects.owner_id = ?
            ) AS total_test_executions,
            (
                SELECT COUNT(*) FROM test_executions
                JOIN test_cases ON test_cases.id = test_executions.test_case_id
                JOIN projects ON projects.id = test_cases.project_id
                WHERE projects.owner_id = ? AND test_executions.result = 'Passed'
            ) AS passed_tests,
            (
                SELECT COUNT(*) FROM test_executions
                JOIN test_cases ON test_cases.id = test_executions.test_case_id
                JOIN projects ON projects.id = test_cases.project_id
                WHERE projects.owner_id = ? AND test_executions.result = 'Failed'
            ) AS failed_tests,
            (
                SELECT COUNT(*) FROM test_executions
                JOIN test_cases ON test_cases.id = test_executions.test_case_id
                JOIN projects ON projects.id = test_cases.project_id
                WHERE projects.owner_id = ? AND test_executions.result = 'Blocked'
            ) AS blocked_tests,
            (
                SELECT COUNT(*) FROM defects
                JOIN test_cases ON test_cases.id = defects.test_case_id
                JOIN projects ON projects.id = test_cases.project_id
                WHERE projects.owner_id = ? AND defects.status = 'Open'
            ) AS open_defects
        """
    , (current_user_id(),) * 6).fetchone()
    connection.close()
    return stats


@app.route("/")
@login_required
def dashboard():
    return render_template(
        "dashboard.html",
        stats=get_reporting_stats()
    )


@app.route("/projects", methods=["GET", "POST"])
@login_required
def projects():
    if request.method == "POST":
        name = request.form["name"].strip()
        description = request.form["description"].strip()

        if name:
            connection = sqlite3.connect(DATABASE)
            connection.execute(
                "INSERT INTO projects (name, description, owner_id) VALUES (?, ?, ?)",
                (name, description, current_user_id())
            )
            connection.commit()
            connection.close()

        return redirect(url_for("projects"))

    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    projects = connection.execute(
        """
        SELECT id, name, description
        FROM projects
        WHERE owner_id = ?
        ORDER BY id DESC
        """,
        (current_user_id(),)
    ).fetchall()
    connection.close()

    return render_template("projects.html", projects=projects)


@app.route("/projects/<int:project_id>/edit", methods=["GET", "POST"])
@login_required
def edit_project(project_id):
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        if name:
            connection.execute(
                """
                UPDATE projects SET name = ?, description = ?
                WHERE id = ? AND owner_id = ?
                """,
                (name, description, project_id, current_user_id())
            )
            connection.commit()
        connection.close()
        return redirect(url_for("projects"))

    project = connection.execute(
        """
        SELECT id, name, description FROM projects
        WHERE id = ? AND owner_id = ?
        """,
        (project_id, current_user_id())
    ).fetchone()
    connection.close()

    if project is None:
        return "Project not found", 404
    return render_template("edit_project.html", project=project)


@app.route("/projects/<int:project_id>/delete", methods=["POST"])
@login_required
def delete_project(project_id):
    connection = sqlite3.connect(DATABASE)
    suite_ids = [row[0] for row in connection.execute(
        """
        SELECT id FROM test_suites
        WHERE project_id = ? AND EXISTS (
            SELECT 1 FROM projects
            WHERE projects.id = test_suites.project_id
            AND projects.owner_id = ?
        )
        """,
        (project_id, current_user_id())
    ).fetchall()]
    test_case_ids = [row[0] for row in connection.execute(
        """
        SELECT id FROM test_cases
        WHERE project_id = ? AND EXISTS (
            SELECT 1 FROM projects
            WHERE projects.id = test_cases.project_id
            AND projects.owner_id = ?
        )
        """,
        (project_id, current_user_id())
    ).fetchall()]

    if test_case_ids:
        placeholders = ",".join("?" for _ in test_case_ids)
        connection.execute(
            f"DELETE FROM defects WHERE test_case_id IN ({placeholders})",
            test_case_ids
        )
        connection.execute(
            f"DELETE FROM test_executions WHERE test_case_id IN ({placeholders})",
            test_case_ids
        )
        connection.execute(
            f"DELETE FROM test_cases WHERE id IN ({placeholders})",
            test_case_ids
        )

    if suite_ids:
        placeholders = ",".join("?" for _ in suite_ids)
        connection.execute(
            f"DELETE FROM test_suites WHERE id IN ({placeholders})",
            suite_ids
        )

    connection.execute(
        "DELETE FROM projects WHERE id = ? AND owner_id = ?",
        (project_id, current_user_id())
    )
    connection.commit()
    connection.close()
    return redirect(url_for("projects"))


@app.route("/test-cases")
@login_required
def test_cases():
    search_text = request.args.get("q", "").strip()
    priority_filter = request.args.get("priority", "")
    result_filter = request.args.get("result", "")
    if priority_filter not in {"", "Low", "Medium", "High", "Critical"}:
        priority_filter = ""
    if result_filter not in {"", "Passed", "Failed", "Blocked"}:
        result_filter = ""
    search_active = bool(search_text or priority_filter or result_filter)

    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    projects = connection.execute(
        "SELECT id, name FROM projects WHERE owner_id = ? ORDER BY name",
        (current_user_id(),)
    ).fetchall()

    suites = connection.execute(
        """
        SELECT test_suites.id, test_suites.project_id, test_suites.name,
               test_suites.description, projects.name AS project_name,
               COUNT(test_cases.id) AS test_case_count
        FROM test_suites
        JOIN projects ON projects.id = test_suites.project_id
        LEFT JOIN test_cases ON test_cases.suite_id = test_suites.id
        WHERE projects.owner_id = ?
        GROUP BY test_suites.id
        ORDER BY projects.name, test_suites.name
        """,
        (current_user_id(),)
    ).fetchall()

    unassigned_test_cases = connection.execute(
        """
        SELECT test_cases.id,
               test_cases.title,
               test_cases.priority,
               projects.name AS project_name
        FROM test_cases
        JOIN projects ON projects.id = test_cases.project_id
        WHERE test_cases.suite_id IS NULL
          AND projects.owner_id = ?
        ORDER BY test_cases.id DESC
        """,
        (current_user_id(),)
    ).fetchall()

    search_results = []
    if search_active:
        conditions = ["projects.owner_id = ?"]
        parameters = [current_user_id()]

        if search_text:
            search_pattern = f"%{search_text}%"
            conditions.append(
                "(test_cases.title LIKE ? OR test_cases.steps LIKE ? "
                "OR test_cases.expected_result LIKE ? OR projects.name LIKE ? "
                "OR COALESCE(test_suites.name, '') LIKE ?)"
            )
            parameters.extend([search_pattern] * 5)

        if priority_filter in {"Low", "Medium", "High", "Critical"}:
            conditions.append("test_cases.priority = ?")
            parameters.append(priority_filter)

        if result_filter in {"Passed", "Failed", "Blocked"}:
            conditions.append(
                "EXISTS ("
                "SELECT 1 FROM test_executions filtered_execution "
                "WHERE filtered_execution.test_case_id = test_cases.id "
                "AND filtered_execution.result = ?"
                ")"
            )
            parameters.append(result_filter)

        search_results = connection.execute(
            f"""
            SELECT test_cases.id, test_cases.title, test_cases.steps,
                   test_cases.expected_result, test_cases.priority,
                   projects.name AS project_name,
                   test_suites.id AS suite_id,
                   test_suites.name AS suite_name,
                   COALESCE(
                       (
                           SELECT latest_execution.result
                           FROM test_executions latest_execution
                           WHERE latest_execution.test_case_id = test_cases.id
                           ORDER BY latest_execution.executed_at DESC,
                                    latest_execution.id DESC
                           LIMIT 1
                       ),
                       'Not executed'
                   ) AS latest_result
            FROM test_cases
            JOIN projects ON projects.id = test_cases.project_id
            LEFT JOIN test_suites ON test_suites.id = test_cases.suite_id
            WHERE {' AND '.join(conditions)}
            ORDER BY projects.name, test_suites.name, test_cases.title
            """,
            parameters
        ).fetchall()

    connection.close()

    return render_template(
        "test_cases.html",
        projects=projects,
        suites=suites,
        unassigned_test_cases=unassigned_test_cases,
        search_results=search_results,
        search_active=search_active
    )


@app.route("/suites/<int:suite_id>", methods=["GET", "POST"])
@login_required
def suite_detail(suite_id):
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    suite = connection.execute(
        """
        SELECT test_suites.id, test_suites.name, test_suites.description,
               projects.name AS project_name
        FROM test_suites
        JOIN projects ON projects.id = test_suites.project_id
        WHERE test_suites.id = ? AND projects.owner_id = ?
        """,
        (suite_id, current_user_id())
    ).fetchone()

    if suite is None:
        connection.close()
        return "Test suite not found", 404

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        steps = request.form.get("steps", "").strip()
        expected_result = request.form.get("expected_result", "").strip()
        priority = request.form.get("priority")

        if (
            title and steps and expected_result
            and priority in {"Low", "Medium", "High", "Critical"}
        ):
            connection.execute(
                """
                INSERT INTO test_cases
                    (project_id, suite_id, title, steps, expected_result, priority)
                SELECT project_id, ?, ?, ?, ?, ?
                FROM test_suites
                WHERE id = ? AND project_id IN (
                    SELECT id FROM projects WHERE owner_id = ?
                )
                """,
                (
                    suite_id, title, steps, expected_result, priority,
                    suite_id, current_user_id()
                )
            )
            connection.commit()

        connection.close()
        return redirect(url_for("suite_detail", suite_id=suite_id))

    test_cases = connection.execute(
        """
        SELECT id, title, steps, expected_result, priority
        FROM test_cases
        WHERE suite_id = ?
        ORDER BY id DESC
        """,
        (suite_id,)
    ).fetchall()

    executions = connection.execute(
        """
        SELECT id, test_case_id, result, notes, executed_at
        FROM test_executions
        WHERE test_case_id IN (
            SELECT id FROM test_cases WHERE suite_id = ?
        )
        ORDER BY executed_at DESC, id DESC
        """,
        (suite_id,)
    ).fetchall()

    executions_by_test_case = {}
    for execution in executions:
        executions_by_test_case.setdefault(
            execution["test_case_id"], []
        ).append(execution)

    connection.close()
    return render_template(
        "suite_detail.html",
        suite=suite,
        test_cases=test_cases,
        executions_by_test_case=executions_by_test_case
    )


@app.route("/suites", methods=["POST"])
@login_required
def create_suite():
    project_id = request.form.get("project_id")
    name = request.form.get("name", "").strip()
    description = request.form.get("description", "").strip()

    if project_id and name:
        connection = sqlite3.connect(DATABASE)
        owned_project = connection.execute(
            "SELECT 1 FROM projects WHERE id = ? AND owner_id = ?",
            (project_id, current_user_id())
        ).fetchone()
        if owned_project:
            connection.execute(
                """
                INSERT INTO test_suites (project_id, name, description)
                VALUES (?, ?, ?)
                """,
                (project_id, name, description)
            )
        connection.commit()
        connection.close()

    return redirect(url_for("test_cases"))


@app.route("/suites/<int:suite_id>/edit", methods=["GET", "POST"])
@login_required
def edit_suite(suite_id):
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    owned_suite = connection.execute(
        """
        SELECT id, name, description FROM test_suites
        WHERE id = ? AND project_id IN (
            SELECT id FROM projects WHERE owner_id = ?
        )
        """,
        (suite_id, current_user_id())
    ).fetchone()
    if owned_suite is None:
        connection.close()
        return "Test suite not found", 404

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        description = request.form.get("description", "").strip()
        if name:
            connection.execute(
                """
                UPDATE test_suites SET name = ?, description = ?
                WHERE id = ? AND project_id IN (
                    SELECT id FROM projects WHERE owner_id = ?
                )
                """,
                (name, description, suite_id, current_user_id())
            )
            connection.commit()
        connection.close()
        return redirect(url_for("suite_detail", suite_id=suite_id))

    connection.close()
    return render_template("edit_suite.html", suite=owned_suite)


@app.route("/suites/<int:suite_id>/delete", methods=["POST"])
@login_required
def delete_suite(suite_id):
    connection = sqlite3.connect(DATABASE)
    owned_suite = connection.execute(
        """
        SELECT 1 FROM test_suites
        WHERE id = ? AND project_id IN (
            SELECT id FROM projects WHERE owner_id = ?
        )
        """,
        (suite_id, current_user_id())
    ).fetchone()
    if owned_suite is None:
        connection.close()
        return "Test suite not found", 404
    test_case_ids = [row[0] for row in connection.execute(
        "SELECT id FROM test_cases WHERE suite_id = ?", (suite_id,)
    ).fetchall()]

    if test_case_ids:
        placeholders = ",".join("?" for _ in test_case_ids)
        connection.execute(
            f"DELETE FROM defects WHERE test_case_id IN ({placeholders})",
            test_case_ids
        )
        connection.execute(
            f"DELETE FROM test_executions WHERE test_case_id IN ({placeholders})",
            test_case_ids
        )
        connection.execute(
            f"DELETE FROM test_cases WHERE id IN ({placeholders})",
            test_case_ids
        )

    connection.execute("DELETE FROM test_suites WHERE id = ?", (suite_id,))
    connection.commit()
    connection.close()
    return redirect(url_for("test_cases"))


@app.route("/test-cases/<int:test_case_id>/edit", methods=["GET", "POST"])
@login_required
def edit_test_case(test_case_id):
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    test_case = connection.execute(
        """
        SELECT test_cases.id, test_cases.title, test_cases.steps,
               test_cases.expected_result, test_cases.priority,
               test_cases.suite_id
        FROM test_cases
        JOIN projects ON projects.id = test_cases.project_id
        WHERE test_cases.id = ? AND projects.owner_id = ?
        """,
        (test_case_id, current_user_id())
    ).fetchone()
    if test_case is None:
        connection.close()
        return "Test case not found", 404

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        steps = request.form.get("steps", "").strip()
        expected_result = request.form.get("expected_result", "").strip()
        priority = request.form.get("priority")
        if (
            title and steps and expected_result
            and priority in {"Low", "Medium", "High", "Critical"}
        ):
            connection.execute(
                """
                UPDATE test_cases
                SET title = ?, steps = ?, expected_result = ?, priority = ?
                WHERE id = ? AND project_id IN (
                    SELECT id FROM projects WHERE owner_id = ?
                )
                """,
                (
                    title, steps, expected_result, priority,
                    test_case_id, current_user_id()
                )
            )
            connection.commit()
        suite = connection.execute(
            "SELECT suite_id FROM test_cases WHERE id = ?", (test_case_id,)
        ).fetchone()
        connection.close()
        if suite and suite["suite_id"]:
            return redirect(url_for("suite_detail", suite_id=suite["suite_id"]))
        return redirect(url_for("test_cases"))

    connection.close()
    return render_template("edit_test_case.html", test_case=test_case)


@app.route("/test-cases/<int:test_case_id>/delete", methods=["POST"])
@login_required
def delete_test_case(test_case_id):
    connection = sqlite3.connect(DATABASE)
    test_case = connection.execute(
        """
        SELECT test_cases.suite_id
        FROM test_cases
        JOIN projects ON projects.id = test_cases.project_id
        WHERE test_cases.id = ? AND projects.owner_id = ?
        """,
        (test_case_id, current_user_id())
    ).fetchone()
    if test_case is None:
        connection.close()
        return "Test case not found", 404
    connection.execute("DELETE FROM defects WHERE test_case_id = ?", (test_case_id,))
    connection.execute("DELETE FROM test_executions WHERE test_case_id = ?", (test_case_id,))
    connection.execute("DELETE FROM test_cases WHERE id = ?", (test_case_id,))
    connection.commit()
    connection.close()
    if test_case and test_case[0]:
        return redirect(url_for("suite_detail", suite_id=test_case[0]))
    return redirect(url_for("test_cases"))


@app.route("/test-cases/<int:test_case_id>/execute", methods=["POST"])
@login_required
def execute_test_case(test_case_id):
    result = request.form.get("result")
    notes = request.form.get("notes", "").strip()
    allowed_results = {"Passed", "Failed", "Blocked"}

    if result in allowed_results:
        connection = sqlite3.connect(DATABASE)
        owned_test_case = connection.execute(
            """
            SELECT 1 FROM test_cases
            JOIN projects ON projects.id = test_cases.project_id
            WHERE test_cases.id = ? AND projects.owner_id = ?
            """,
            (test_case_id, current_user_id())
        ).fetchone()
        if not owned_test_case:
            connection.close()
            return "Test case not found", 404
        connection.execute(
            """
            INSERT INTO test_executions (test_case_id, result, notes)
            VALUES (?, ?, ?)
            """,
            (test_case_id, result, notes)
        )
        connection.commit()
        connection.close()

    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row
    test_case = connection.execute(
        """
        SELECT test_cases.suite_id
        FROM test_cases
        JOIN projects ON projects.id = test_cases.project_id
        WHERE test_cases.id = ? AND projects.owner_id = ?
        """,
        (test_case_id, current_user_id())
    ).fetchone()
    connection.close()

    if test_case and test_case["suite_id"]:
        return redirect(url_for("suite_detail", suite_id=test_case["suite_id"]))
    return redirect(url_for("test_cases"))


@app.route("/defects", methods=["GET", "POST"])
@login_required
def defects():
    if request.method == "POST":
        test_case_id = request.form.get("test_case_id")
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        reproduction_steps = request.form.get("reproduction_steps", "").strip()
        expected_result = request.form.get("expected_result", "").strip()
        actual_result = request.form.get("actual_result", "").strip()
        severity = request.form.get("severity")
        priority = request.form.get("priority")
        attachment_filename = save_defect_attachment(request.files.get("attachment"))

        if attachment_filename is False:
            flash("Only PNG, JPG, JPEG, GIF, and WEBP images can be attached.")
            return redirect(url_for("defects"))

        allowed_severities = {"Low", "Medium", "High", "Critical"}
        allowed_priorities = {"Low", "Medium", "High"}

        if (
            test_case_id and title and description and reproduction_steps
            and expected_result and actual_result
            and severity in allowed_severities
            and priority in allowed_priorities
        ):
            connection = sqlite3.connect(DATABASE)
            failed_test = connection.execute(
                """
                SELECT 1
                FROM test_executions
                JOIN test_cases ON test_cases.id = test_executions.test_case_id
                JOIN projects ON projects.id = test_cases.project_id
                WHERE test_executions.test_case_id = ?
                  AND test_executions.result = 'Failed'
                  AND projects.owner_id = ?
                LIMIT 1
                """,
                (test_case_id, current_user_id())
            ).fetchone()
            if not failed_test:
                connection.close()
                return redirect(url_for("defects"))
            connection.execute(
                """
                INSERT INTO defects (
                    test_case_id, title, description, reproduction_steps,
                    expected_result, actual_result, severity, priority,
                    attachment_filename
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    test_case_id,
                    title,
                    description,
                    reproduction_steps,
                    expected_result,
                    actual_result,
                    severity,
                    priority,
                    attachment_filename,
                )
            )
            connection.commit()
            connection.close()

        return redirect(url_for("defects"))

    search_text = request.args.get("q", "").strip()
    severity_filter = request.args.get("severity", "")
    status_filter = request.args.get("status", "")
    if severity_filter not in {"", "Low", "Medium", "High", "Critical"}:
        severity_filter = ""
    if status_filter not in {"", "Open", "In Progress", "Fixed", "Closed"}:
        status_filter = ""
    search_active = bool(search_text or severity_filter or status_filter)

    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    failed_tests = connection.execute(
        """
        SELECT DISTINCT test_cases.id, test_cases.title,
               projects.name AS project_name,
               test_suites.name AS suite_name
        FROM test_cases
        JOIN projects ON projects.id = test_cases.project_id
        JOIN test_executions ON test_executions.test_case_id = test_cases.id
        LEFT JOIN test_suites ON test_suites.id = test_cases.suite_id
        WHERE test_executions.result = 'Failed'
          AND projects.owner_id = ?
        ORDER BY projects.name, test_suites.name, test_cases.title
        """,
        (current_user_id(),)
    ).fetchall()

    defect_suites = connection.execute(
        """
        SELECT test_suites.id, test_suites.name, test_suites.description,
               projects.name AS project_name,
               COUNT(defects.id) AS defect_count
        FROM defects
        JOIN test_cases ON test_cases.id = defects.test_case_id
        JOIN projects ON projects.id = test_cases.project_id
        JOIN test_suites ON test_suites.id = test_cases.suite_id
        WHERE projects.owner_id = ?
        GROUP BY test_suites.id
        ORDER BY projects.name, test_suites.name
        """,
        (current_user_id(),)
    ).fetchall()

    unassigned_defects = connection.execute(
        """
        SELECT defects.id, defects.title,
               projects.name AS project_name,
               test_cases.title AS test_case_title
        FROM defects
        JOIN test_cases ON test_cases.id = defects.test_case_id
        JOIN projects ON projects.id = test_cases.project_id
        WHERE test_cases.suite_id IS NULL
          AND projects.owner_id = ?
        ORDER BY defects.id DESC
        """,
        (current_user_id(),)
    ).fetchall()

    search_results = []
    if search_active:
        conditions = ["projects.owner_id = ?"]
        parameters = [current_user_id()]

        if search_text:
            search_pattern = f"%{search_text}%"
            conditions.append(
                "(defects.title LIKE ? OR defects.description LIKE ? "
                "OR defects.reproduction_steps LIKE ? "
                "OR test_cases.title LIKE ? OR projects.name LIKE ? "
                "OR COALESCE(test_suites.name, '') LIKE ?)"
            )
            parameters.extend([search_pattern] * 6)

        if severity_filter:
            conditions.append("defects.severity = ?")
            parameters.append(severity_filter)

        if status_filter:
            conditions.append("defects.status = ?")
            parameters.append(status_filter)

        search_results = connection.execute(
            f"""
            SELECT defects.id, defects.title, defects.description,
                   defects.severity, defects.priority, defects.status,
                   test_cases.id AS test_case_id,
                   test_cases.suite_id AS suite_id,
                   test_cases.title AS test_case_title,
                   projects.name AS project_name,
                   test_suites.name AS suite_name
            FROM defects
            JOIN test_cases ON test_cases.id = defects.test_case_id
            JOIN projects ON projects.id = test_cases.project_id
            LEFT JOIN test_suites ON test_suites.id = test_cases.suite_id
            WHERE {' AND '.join(conditions)}
            ORDER BY defects.id DESC
            """,
            parameters
        ).fetchall()

    connection.close()

    return render_template(
        "defects.html",
        failed_tests=failed_tests,
        defect_suites=defect_suites,
        unassigned_defects=unassigned_defects,
        search_results=search_results,
        search_active=search_active
    )


@app.route("/defect-suites/<int:suite_id>")
@login_required
def defect_suite_detail(suite_id):
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    suite = connection.execute(
        """
        SELECT test_suites.id, test_suites.name, test_suites.description,
               projects.name AS project_name
        FROM test_suites
        JOIN projects ON projects.id = test_suites.project_id
        WHERE test_suites.id = ? AND projects.owner_id = ?
        """,
        (suite_id, current_user_id())
    ).fetchone()

    if suite is None:
        connection.close()
        return "Test suite not found", 404

    defects = connection.execute(
        """
        SELECT defects.id, defects.title, defects.description,
               defects.reproduction_steps, defects.expected_result,
               defects.actual_result, defects.severity, defects.priority,
               defects.status, defects.created_at, defects.attachment_filename,
               test_cases.id AS test_case_id,
               test_cases.suite_id AS suite_id,
               test_cases.title AS test_case_title
        FROM defects
        JOIN test_cases ON test_cases.id = defects.test_case_id
        JOIN projects ON projects.id = test_cases.project_id
        WHERE test_cases.suite_id = ? AND projects.owner_id = ?
        ORDER BY defects.id DESC
        """,
        (suite_id, current_user_id())
    ).fetchall()

    connection.close()
    return render_template(
        "defect_suite_detail.html",
        suite=suite,
        defects=defects
    )


@app.route("/defects/<int:defect_id>/status", methods=["POST"])
@login_required
def update_defect_status(defect_id):
    status = request.form.get("status")
    allowed_statuses = {"Open", "In Progress", "Fixed", "Closed"}

    if status in allowed_statuses:
        connection = sqlite3.connect(DATABASE)
        connection.row_factory = sqlite3.Row
        defect = connection.execute(
            """
            SELECT test_cases.suite_id
            FROM defects
            JOIN test_cases ON test_cases.id = defects.test_case_id
            JOIN projects ON projects.id = test_cases.project_id
            WHERE defects.id = ? AND projects.owner_id = ?
            """,
            (defect_id, current_user_id())
        ).fetchone()
        if defect is None:
            connection.close()
            return "Defect not found", 404
        connection.execute(
            """
            UPDATE defects SET status = ?
            WHERE id = ? AND test_case_id IN (
                SELECT test_cases.id
                FROM test_cases JOIN projects ON projects.id = test_cases.project_id
                WHERE projects.owner_id = ?
            )
            """,
            (status, defect_id, current_user_id())
        )
        connection.commit()
        connection.close()

        if defect and defect["suite_id"]:
            return redirect(url_for("defect_suite_detail", suite_id=defect["suite_id"]))

    return redirect(url_for("defects"))


@app.route("/defects/<int:defect_id>/edit", methods=["GET", "POST"])
@login_required
def edit_defect(defect_id):
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    defect = connection.execute(
        """
        SELECT defects.id, defects.title, defects.description,
               defects.reproduction_steps, defects.expected_result,
               defects.actual_result, defects.severity, defects.priority,
               defects.status, defects.attachment_filename
        FROM defects
        JOIN test_cases ON test_cases.id = defects.test_case_id
        JOIN projects ON projects.id = test_cases.project_id
        WHERE defects.id = ? AND projects.owner_id = ?
        """,
        (defect_id, current_user_id())
    ).fetchone()
    if defect is None:
        connection.close()
        return "Defect not found", 404

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        reproduction_steps = request.form.get("reproduction_steps", "").strip()
        expected_result = request.form.get("expected_result", "").strip()
        actual_result = request.form.get("actual_result", "").strip()
        severity = request.form.get("severity")
        priority = request.form.get("priority")
        status = request.form.get("status")
        attachment_filename = save_defect_attachment(request.files.get("attachment"))

        if attachment_filename is False:
            flash("Only PNG, JPG, JPEG, GIF, and WEBP images can be attached.")
            connection.close()
            return render_template("edit_defect.html", defect=defect)

        if (
            title and description and reproduction_steps
            and expected_result and actual_result
            and severity in {"Low", "Medium", "High", "Critical"}
            and priority in {"Low", "Medium", "High"}
            and status in {"Open", "In Progress", "Fixed", "Closed"}
        ):
            connection.execute(
                """
                UPDATE defects
                SET title = ?, description = ?, reproduction_steps = ?,
                    expected_result = ?, actual_result = ?, severity = ?,
                    priority = ?, status = ?,
                    attachment_filename = COALESCE(?, attachment_filename)
                WHERE id = ? AND test_case_id IN (
                    SELECT test_cases.id
                    FROM test_cases JOIN projects ON projects.id = test_cases.project_id
                    WHERE projects.owner_id = ?
                )
                """,
                (
                    title, description, reproduction_steps, expected_result,
                    actual_result, severity, priority, status,
                    attachment_filename,
                    defect_id, current_user_id()
                )
            )
            connection.commit()

        suite = connection.execute(
            """
            SELECT test_cases.suite_id
            FROM defects
            JOIN test_cases ON test_cases.id = defects.test_case_id
            JOIN projects ON projects.id = test_cases.project_id
            WHERE defects.id = ? AND projects.owner_id = ?
            """,
            (defect_id, current_user_id())
        ).fetchone()
        connection.close()
        if suite and suite["suite_id"]:
            return redirect(url_for("defect_suite_detail", suite_id=suite["suite_id"]))
        return redirect(url_for("defects"))

    connection.close()
    return render_template("edit_defect.html", defect=defect)


@app.route("/defects/<int:defect_id>/delete", methods=["POST"])
@login_required
def delete_defect(defect_id):
    connection = sqlite3.connect(DATABASE)
    connection.execute(
        """
        DELETE FROM defects
        WHERE id = ? AND test_case_id IN (
            SELECT test_cases.id
            FROM test_cases JOIN projects ON projects.id = test_cases.project_id
            WHERE projects.owner_id = ?
        )
        """,
        (defect_id, current_user_id())
    )
    connection.commit()
    connection.close()
    return redirect(url_for("defects"))


@app.route("/executions/<int:execution_id>/edit", methods=["GET", "POST"])
@login_required
def edit_execution(execution_id):
    connection = sqlite3.connect(DATABASE)
    connection.row_factory = sqlite3.Row

    if request.method == "POST":
        result = request.form.get("result")
        notes = request.form.get("notes", "").strip()
        if result in {"Passed", "Failed", "Blocked"}:
            owned_execution = connection.execute(
                """
                SELECT 1
                FROM test_executions
                JOIN test_cases ON test_cases.id = test_executions.test_case_id
                JOIN projects ON projects.id = test_cases.project_id
                WHERE test_executions.id = ? AND projects.owner_id = ?
                """,
                (execution_id, current_user_id())
            ).fetchone()
            if owned_execution is None:
                connection.close()
                return "Execution result not found", 404
            connection.execute(
                """
                UPDATE test_executions SET result = ?, notes = ?
                WHERE id = ?
                """,
                (result, notes, execution_id)
            )
            connection.commit()
        execution = connection.execute(
            "SELECT test_case_id FROM test_executions WHERE id = ?",
            (execution_id,)
        ).fetchone()
        test_case = None
        if execution:
            test_case = connection.execute(
                """
                SELECT test_cases.suite_id
                FROM test_cases
                JOIN projects ON projects.id = test_cases.project_id
                WHERE test_cases.id = ? AND projects.owner_id = ?
                """,
                (execution["test_case_id"], current_user_id())
            ).fetchone()
        connection.close()
        if test_case and test_case["suite_id"]:
            return redirect(url_for("suite_detail", suite_id=test_case["suite_id"]))
        return redirect(url_for("test_cases"))

    execution = connection.execute(
        """
        SELECT test_executions.id, test_executions.result, test_executions.notes
        FROM test_executions
        JOIN test_cases ON test_cases.id = test_executions.test_case_id
        JOIN projects ON projects.id = test_cases.project_id
        WHERE test_executions.id = ? AND projects.owner_id = ?
        """,
        (execution_id, current_user_id())
    ).fetchone()
    connection.close()
    if execution is None:
        return "Execution result not found", 404
    return render_template("edit_execution.html", execution=execution)


@app.route("/executions/<int:execution_id>/delete", methods=["POST"])
@login_required
def delete_execution(execution_id):
    connection = sqlite3.connect(DATABASE)
    execution = connection.execute(
        """
        SELECT test_executions.test_case_id
        FROM test_executions
        JOIN test_cases ON test_cases.id = test_executions.test_case_id
        JOIN projects ON projects.id = test_cases.project_id
        WHERE test_executions.id = ? AND projects.owner_id = ?
        """,
        (execution_id, current_user_id())
    ).fetchone()
    if execution is None:
        connection.close()
        return "Execution result not found", 404
    connection.execute("DELETE FROM test_executions WHERE id = ?", (execution_id,))
    connection.commit()
    test_case = None
    if execution:
        test_case = connection.execute(
            """
            SELECT test_cases.suite_id
            FROM test_cases JOIN projects ON projects.id = test_cases.project_id
            WHERE test_cases.id = ? AND projects.owner_id = ?
            """,
            (execution[0], current_user_id())
        ).fetchone()
    connection.close()
    if test_case and test_case[0]:
        return redirect(url_for("suite_detail", suite_id=test_case[0]))
    return redirect(url_for("test_cases"))


if __name__ == "__main__":
    initialize_database()
    app.run(debug=True)
