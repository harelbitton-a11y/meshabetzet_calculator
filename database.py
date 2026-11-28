import sqlite3
import secrets
import json

DB_PATH = "shifts.db"

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def default_requirements_dict(role_ids):
    """מייצר ברירת מחדל: 1..1 לכל תפקיד בכל 21 המשמרות"""
    reqs = {}
    for s in range(21):
        reqs[str(s)] = {str(rid): {"min": 1, "max": 1} for rid in role_ids}
    return reqs

def init_db():
    conn = get_db()
    cur = conn.cursor()

    # טבלת תפקידים דינמיים
    cur.execute("""
    CREATE TABLE IF NOT EXISTS roles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL
    )
    """)

    cur.execute("SELECT COUNT(*) FROM roles")
    if cur.fetchone()[0] == 0:
        cur.execute("INSERT INTO roles (id, name) VALUES (1, 'עובד רגיל')")
        cur.execute("INSERT INTO roles (id, name) VALUES (2, 'אחמ\"ש')")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        is_manager INTEGER NOT NULL DEFAULT 0,
        role_id INTEGER NOT NULL DEFAULT 1,
        min_shifts INTEGER NOT NULL DEFAULT 3,
        max_shifts INTEGER NOT NULL DEFAULT 5,
        is_shomer_shabbat INTEGER NOT NULL DEFAULT 0,
        discomfort_debt INTEGER NOT NULL DEFAULT 0,
        token TEXT UNIQUE NOT NULL
    )
    """)

    # מיגרציה אוטומטית בטוחה לעמודות חדשות אם מסד הנתונים כבר קיים
    cur.execute("PRAGMA table_info(employees)")
    existing_cols = {row["name"] for row in cur.fetchall()}

    if "role_id" not in existing_cols:
        cur.execute("ALTER TABLE employees ADD COLUMN role_id INTEGER NOT NULL DEFAULT 1")
        cur.execute("UPDATE employees SET role_id = CASE WHEN is_manager = 1 THEN 2 ELSE 1 END")
    if "min_shifts" not in existing_cols:
        cur.execute("ALTER TABLE employees ADD COLUMN min_shifts INTEGER NOT NULL DEFAULT 3")
    if "is_shomer_shabbat" not in existing_cols:
        cur.execute("ALTER TABLE employees ADD COLUMN is_shomer_shabbat INTEGER NOT NULL DEFAULT 0")

    cur.execute("""
    CREATE TABLE IF NOT EXISTS submissions (
        week_id TEXT NOT NULL,
        employee_id INTEGER NOT NULL,
        availability_json TEXT NOT NULL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (week_id, employee_id),
        FOREIGN KEY (employee_id) REFERENCES employees(id) ON DELETE CASCADE
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS schedules (
        week_id TEXT PRIMARY KEY,
        matrix_json TEXT NOT NULL,
        is_published INTEGER NOT NULL DEFAULT 0
    )
    """)

    # טבלת דרישות (מינ'/מקס' לכל תפקיד בכל משמרת) לפי שבוע + תבנית ברירת מחדל
    cur.execute("""
    CREATE TABLE IF NOT EXISTS shift_requirements (
        week_id TEXT PRIMARY KEY,
        req_json TEXT NOT NULL
    )
    """)

    cur.execute("SELECT id FROM roles ORDER BY id")
    r_ids = [r["id"] for r in cur.fetchall()]
    cur.execute("SELECT COUNT(*) FROM shift_requirements WHERE week_id = 'default'")
    if cur.fetchone()[0] == 0:
        cur.execute(
            "INSERT INTO shift_requirements (week_id, req_json) VALUES ('default', ?)",
            (json.dumps(default_requirements_dict(r_ids)),)
        )

    cur.execute("SELECT COUNT(*) FROM employees")
    if cur.fetchone()[0] == 0:
        sample_employees = [
            ("דניאל (אחמ\"ש)", 1, 2, 3, 5, 0),
            ("נועה (אחמ\"שית)", 1, 2, 3, 5, 1),
            ("רועי (אחמ\"ש)", 1, 2, 3, 5, 0),
            ("עומר", 0, 1, 3, 5, 0),
            ("מאיה", 0, 1, 3, 4, 1),
            ("איתי", 0, 1, 3, 5, 0),
            ("שירה", 0, 1, 3, 4, 0),
        ]
        for name, is_mgr, role_id, min_s, max_s, shabbat in sample_employees:
            token = secrets.token_urlsafe(8)
            cur.execute(
                """INSERT INTO employees 
                   (name, is_manager, role_id, min_shifts, max_shifts, is_shomer_shabbat, token) 
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (name, is_mgr, role_id, min_s, max_s, shabbat, token)
            )

    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()
    print("Database initialized successfully!")