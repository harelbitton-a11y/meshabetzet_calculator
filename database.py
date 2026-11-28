import sqlite3
import secrets

DB_PATH = "shifts.db"

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    cur = conn.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS employees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        is_manager INTEGER NOT NULL DEFAULT 0, -- 1 = אחמ"ש, 0 = עובד רגיל
        max_shifts INTEGER NOT NULL DEFAULT 5,
        discomfort_debt INTEGER NOT NULL DEFAULT 0,
        token TEXT UNIQUE NOT NULL
    )
    """)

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

    cur.execute("SELECT COUNT(*) FROM employees")
    if cur.fetchone()[0] == 0:
        sample_employees = [
            ("דניאל (אחמ\"ש)", 1, 5),
            ("נועה (אחמ\"שית)", 1, 5),
            ("רועי (אחמ\"ש)", 1, 5),
            ("עומר", 0, 5),
            ("מאיה", 0, 4),
            ("איתי", 0, 5),
            ("שירה", 0, 4),
        ]
        for name, is_mgr, max_s in sample_employees:
            token = secrets.token_urlsafe(8)
            cur.execute(
                "INSERT INTO employees (name, is_manager, max_shifts, token) VALUES (?, ?, ?, ?)",
                (name, is_mgr, max_s, token)
            )

    conn.commit()
    conn.close()

if __name__ == "__main__":
    init_db()
    print("Database initialized successfully!")