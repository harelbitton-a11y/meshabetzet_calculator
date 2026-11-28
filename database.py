import sqlite3
import secrets
import json

DB_PATH = "shifts.db"

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def default_requirements_dict(extra_role_ids):
    """מייצר ברירת מחדל: אחמ"ש 1..1, סה"כ עובדים (כולל אחמ"ש) 2..2, ותפקידים נוספים 0..0"""
    reqs = {}
    for s in range(21):
        reqs[str(s)] = {
            "managers": {"min": 1, "max": 1},
            "total": {"min": 2, "max": 2},
            "extra": {str(rid): {"min": 0, "max": 0} for rid in extra_role_ids}
        }
    return reqs

def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS extra_roles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        is_manager INTEGER NOT NULL DEFAULT 0,
        extra_role_id INTEGER DEFAULT NULL,
        extra_roles_json TEXT NOT NULL DEFAULT '[]',
        min_shifts INTEGER NOT NULL DEFAULT 3,
        max_shifts INTEGER NOT NULL DEFAULT 5,
        is_shomer_shabbat INTEGER NOT NULL DEFAULT 0,
        is_active INTEGER NOT NULL DEFAULT 1,
        discomfort_debt INTEGER NOT NULL DEFAULT 0,
        token TEXT UNIQUE NOT NULL
    )
    """)

    cur.execute("PRAGMA table_info(employees)")
    existing_cols = {row["name"] for row in cur.fetchall()}

    if "extra_role_id" not in existing_cols:
        cur.execute("ALTER TABLE employees ADD COLUMN extra_role_id INTEGER DEFAULT NULL")
    if "extra_roles_json" not in existing_cols:
        cur.execute("ALTER TABLE employees ADD COLUMN extra_roles_json TEXT NOT NULL DEFAULT '[]'")
        # העברת נתונים קיימים מבחירה בודדת לרשימה
        cur.execute("SELECT id, extra_role_id FROM employees WHERE extra_role_id IS NOT NULL")
        for row in cur.fetchall():
            cur.execute(
                "UPDATE employees SET extra_roles_json = ? WHERE id = ?",
                (json.dumps([row["extra_role_id"]]), row["id"])
            )
    if "min_shifts" not in existing_cols:
        cur.execute("ALTER TABLE employees ADD COLUMN min_shifts INTEGER NOT NULL DEFAULT 3")
    if "is_shomer_shabbat" not in existing_cols:
        cur.execute("ALTER TABLE employees ADD COLUMN is_shomer_shabbat INTEGER NOT NULL DEFAULT 0")
    if "is_active" not in existing_cols:
        cur.execute("ALTER TABLE employees ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")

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

    cur.execute("""
    CREATE TABLE IF NOT EXISTS shift_requirements (
        week_id TEXT PRIMARY KEY,
        req_json TEXT NOT NULL
    )
    """)

    cur.execute("SELECT id FROM extra_roles ORDER BY id")
    er_ids = [r["id"] for r in cur.fetchall()]
    cur.execute("SELECT req_json FROM shift_requirements WHERE week_id = 'default'")
    def_row = cur.fetchone()
    if not def_row:
        cur.execute(
            "INSERT INTO shift_requirements (week_id, req_json) VALUES ('default', ?)",
            (json.dumps(default_requirements_dict(er_ids)),)
        )
    else:
        parsed = json.loads(def_row["req_json"])
        if "managers" not in parsed.get("0", {}):
            cur.execute(
                "UPDATE shift_requirements SET req_json = ? WHERE week_id = 'default'",
                (json.dumps(default_requirements_dict(er_ids)),)
            )

    cur.execute("SELECT COUNT(*) FROM employees")
    if cur.fetchone()[0] == 0:
        sample_employees = [
            ("דניאל (אחמ\"ש)", 1, "[]", 3, 5, 0),
            ("נועה (אחמ\"שית)", 1, "[]", 3, 5, 1),
            ("רועי (אחמ\"ש)", 1, "[]", 3, 5, 0),
            ("עומר", 0, "[]", 3, 5, 0),
            ("מאיה", 0, "[]", 3, 4, 1),
            ("איתי", 0, "[]", 3, 5, 0),
            ("שירה", 0, "[]", 3, 4, 0),
        ]
        for name, is_mgr, er_json, min_s, max_s, shabbat in sample_employees:
            token = secrets.token_urlsafe(8)
            cur.execute(
                """INSERT INTO employees 
                   (name, is_manager, extra_roles_json, min_shifts, max_shifts, is_shomer_shabbat, is_active, token) 
                   VALUES (?, ?, ?, ?, ?, ?, 1, ?)""",
                (name, is_mgr, er_json, min_s, max_s, shabbat, token)
            )

    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()
    print("Database initialized successfully!")