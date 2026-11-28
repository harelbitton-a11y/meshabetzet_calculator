import os
import json
import secrets
from datetime import date, timedelta
from typing import List, Optional, Dict
import numpy as np
from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from database import get_db, init_db
from solver import solve_weekly_schedule

app = FastAPI()
init_db()

# בשרת GCP נגדיר ACCESS_KEY דרך משתנה סביבה; מקומית במחשב יש ברירת מחדל לבדיקה
ACCESS_KEY = os.environ.get("ACCESS_KEY", "local-dev-key")

def verify_key(request: Request):
    """בדיקת מפתח גישה מאובטחת (Constant-Time Comparison)"""
    provided = request.query_params.get("key", "")
    if not secrets.compare_digest(provided, ACCESS_KEY):
        raise HTTPException(status_code=403, detail="גישה נדחתה: נדרש מפתח גישה תקף בכתובת ה-URL")

def parse_week_info(week_str: Optional[str] = None):
    """מחשב תאריכים מדויקים (ראשון עד שבת) לפי תאריך נתון או יום ראשון הקרוב"""
    sunday = None
    if week_str:
        try:
            d = date.fromisoformat(week_str)
            offset = (d.weekday() + 1) % 7
            sunday = d - timedelta(days=offset)
        except ValueError:
            sunday = None

    if not sunday:
        today = date.today()
        days_until_sunday = (6 - today.weekday()) % 7
        if days_until_sunday == 0:
            days_until_sunday = 7
        sunday = today + timedelta(days=days_until_sunday)

    saturday = sunday + timedelta(days=6)
    prev_sunday = sunday - timedelta(days=7)
    next_sunday = sunday + timedelta(days=7)

    week_id = sunday.isoformat()
    week_label = f"{sunday.strftime('%d/%m/%Y')} - {saturday.strftime('%d/%m/%Y')}"
    hebrew_days = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת"]
    days_with_dates = [
        f"{hebrew_days[i]} {(sunday + timedelta(days=i)).strftime('%d/%m')}"
        for i in range(7)
    ]
    return {
        "week_id": week_id,
        "prev_week_id": prev_sunday.isoformat(),
        "next_week_id": next_sunday.isoformat(),
        "week_label": week_label,
        "days": days_with_dates
    }

# --- מודלים ל-API ---
class SubmissionPayload(BaseModel):
    week_id: str
    availability: List[int]

class BulkImportPayload(BaseModel):
    week_id: str
    submissions: Dict[str, List[int]]

class EmployeeCreate(BaseModel):
    name: str
    is_manager: int
    max_shifts: int

class EmployeeUpdate(BaseModel):
    name: str
    is_manager: int
    max_shifts: int
    discomfort_debt: int

@app.get("/")
def root(request: Request):
    verify_key(request)
    return RedirectResponse(url=f"/admin?key={ACCESS_KEY}")

# --- ניהול עובדים ---
@app.post("/api/employees", dependencies=[Depends(verify_key)])
def add_employee(emp: EmployeeCreate):
    conn = get_db()
    cur = conn.cursor()
    token = secrets.token_urlsafe(8)
    cur.execute(
        "INSERT INTO employees (name, is_manager, max_shifts, token) VALUES (?, ?, ?, ?)",
        (emp.name.strip(), emp.is_manager, emp.max_shifts, token)
    )
    conn.commit()
    conn.close()
    return {"status": "created"}

@app.put("/api/employees/{emp_id}", dependencies=[Depends(verify_key)])
def update_employee(emp_id: int, emp: EmployeeUpdate):
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "UPDATE employees SET name = ?, is_manager = ?, max_shifts = ?, discomfort_debt = ? WHERE id = ?",
        (emp.name.strip(), emp.is_manager, emp.max_shifts, emp.discomfort_debt, emp_id)
    )
    conn.commit()
    conn.close()
    return {"status": "updated"}

@app.delete("/api/employees/{emp_id}", dependencies=[Depends(verify_key)])
def delete_employee(emp_id: int):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("DELETE FROM submissions WHERE employee_id = ?", (emp_id,))
    cur.execute("DELETE FROM employees WHERE id = ?", (emp_id,))
    conn.commit()
    conn.close()
    return {"status": "deleted"}

# --- הזנת משמרות (ידני או דרך סוכן) ---
@app.post("/api/submit/{token}", dependencies=[Depends(verify_key)])
def submit_availability(token: str, payload: SubmissionPayload):
    if len(payload.availability) != 21 or any(v not in (0, 1, 2) for v in payload.availability):
        raise HTTPException(status_code=400, detail="וקטור לא תקין (נדרשים 21 ערכים: 0, 1, 2)")

    w_info = parse_week_info(payload.week_id)
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id FROM employees WHERE token = ?", (token,))
    emp = cur.fetchone()
    if not emp:
        conn.close()
        raise HTTPException(status_code=404, detail="עובד לא נמצא")

    cur.execute("""
        INSERT INTO submissions (week_id, employee_id, availability_json, updated_at)
        VALUES (?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(week_id, employee_id) DO UPDATE SET
            availability_json = excluded.availability_json,
            updated_at = CURRENT_TIMESTAMP
    """, (w_info["week_id"], emp["id"], json.dumps(payload.availability)))

    conn.commit()
    conn.close()
    return {"status": "ok"}

@app.post("/api/bulk-import", dependencies=[Depends(verify_key)])
def bulk_import(payload: BulkImportPayload):
    w_info = parse_week_info(payload.week_id)
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, name FROM employees")
    emp_map = {r["name"].strip(): r["id"] for r in cur.fetchall()}

    updated = 0
    not_found = []
    for emp_name, vec in payload.submissions.items():
        if len(vec) != 21 or any(v not in (0, 1, 2) for v in vec):
            conn.close()
            raise HTTPException(status_code=400, detail=f"וקטור לא תקין עבור {emp_name} (חייב להיות באורך 21)")
        emp_id = emp_map.get(emp_name.strip())
        if not emp_id:
            not_found.append(emp_name)
            continue
        cur.execute("""
            INSERT INTO submissions (week_id, employee_id, availability_json, updated_at)
            VALUES (?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(week_id, employee_id) DO UPDATE SET
                availability_json = excluded.availability_json,
                updated_at = CURRENT_TIMESTAMP
        """, (w_info["week_id"], emp_id, json.dumps(vec)))
        updated += 1

    conn.commit()
    conn.close()
    return {"status": "ok", "updated": updated, "not_found": not_found}

# --- הרצת הפותר ---
@app.post("/api/solve", dependencies=[Depends(verify_key)])
def run_solver(week: str, g_managers: int = 1, f_workers: int = 1):
    w_info = parse_week_info(week)
    week_id = w_info["week_id"]
    prev_week_id = w_info["prev_week_id"]

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM employees ORDER BY id")
    employees = cur.fetchall()
    n = len(employees)

    if n == 0:
        conn.close()
        raise HTTPException(status_code=400, detail="אין עובדים במערכת")

    cost_matrix = np.ones((21, n), dtype=int)
    for idx, emp in enumerate(employees):
        cur.execute(
            "SELECT availability_json FROM submissions WHERE week_id = ? AND employee_id = ?",
            (week_id, emp["id"])
        )
        sub = cur.fetchone()
        if sub:
            cost_matrix[:, idx] = json.loads(sub["availability_json"])

    prev_last = np.zeros(n, dtype=int)
    cur.execute("SELECT matrix_json FROM schedules WHERE week_id = ?", (prev_week_id,))
    prev_sched = cur.fetchone()
    if prev_sched:
        prev_mat = np.array(json.loads(prev_sched["matrix_json"]))
        if prev_mat.shape == (21, n):
            prev_last = prev_mat[20, :]

    is_manager = np.array([e["is_manager"] for e in employees], dtype=int)
    max_shifts = np.array([e["max_shifts"] for e in employees], dtype=int)
    discomfort_debt = np.array([e["discomfort_debt"] for e in employees], dtype=int)

    schedule, updated_debt, warnings = solve_weekly_schedule(
        cost_matrix=cost_matrix,
        is_manager=is_manager,
        prev_last_shift=prev_last,
        max_shifts=max_shifts,
        discomfort_debt=discomfort_debt,
        days_labels=w_info["days"],
        g_managers=g_managers,
        f_workers=f_workers
    )

    if schedule is None:
        conn.close()
        raise HTTPException(status_code=422, detail="לא נמצא שיבוץ חוקי כלל.")

    cur.execute("""
        INSERT INTO schedules (week_id, matrix_json, is_published)
        VALUES (?, ?, 1)
        ON CONFLICT(week_id) DO UPDATE SET matrix_json = excluded.matrix_json
    """, (week_id, json.dumps(schedule.tolist())))

    for idx, emp in enumerate(employees):
        cur.execute("UPDATE employees SET discomfort_debt = ? WHERE id = ?", (int(updated_debt[idx]), emp["id"]))

    conn.commit()
    conn.close()
    return {"status": "solved", "schedule": schedule.tolist(), "warnings": warnings}

# --- טופס הזנה ידנית לעובד בודד ---
@app.get("/submit/{token}", response_class=HTMLResponse, dependencies=[Depends(verify_key)])
def employee_page(token: str, week: Optional[str] = None):
    w_info = parse_week_info(week)
    week_id = w_info["week_id"]

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM employees WHERE token = ?", (token,))
    emp = cur.fetchone()
    if not emp:
        conn.close()
        return HTMLResponse("<h1>עובד לא נמצא</h1>", status_code=404)

    cur.execute(
        "SELECT availability_json FROM submissions WHERE week_id = ? AND employee_id = ?",
        (week_id, emp["id"])
    )
    sub = cur.fetchone()
    initial_vec = sub["availability_json"] if sub else json.dumps([1]*21)
    conn.close()

    return f"""
    <!DOCTYPE html>
    <html lang="he" dir="rtl">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>הזנת משמרות - {emp['name']}</title>
        <script src="https://cdn.tailwindcss.com"></script>
    </head>
    <body class="bg-slate-100 text-slate-800 p-4 max-w-md mx-auto">
        <div class="bg-white rounded-2xl shadow p-5 mb-4">
            <div class="flex justify-between items-center mb-2">
                <h1 class="text-xl font-bold">הזנה עבור: {emp['name']}</h1>
                <a href="/admin?week={week_id}&key={ACCESS_KEY}" class="text-xs text-blue-600 font-bold hover:underline">◀ חזרה ללוח</a>
            </div>
            <p class="text-sm font-semibold text-blue-700 mb-3">שבוע: {w_info['week_label']}</p>
            <div class="flex gap-2 text-xs font-medium mb-4">
                <span class="px-2 py-1 rounded bg-emerald-100 text-emerald-800">🟢 יכול</span>
                <span class="px-2 py-1 rounded bg-rose-100 text-rose-800">🔴 לא יכול</span>
                <span class="px-2 py-1 rounded bg-amber-100 text-amber-800">🟡 מעדיף שלא</span>
            </div>

            <div id="grid" class="grid grid-cols-4 gap-2 text-center text-sm"></div>

            <button onclick="submitShifts()" class="mt-6 w-full bg-blue-600 hover:bg-blue-700 text-white font-bold py-3 rounded-xl shadow transition">
                שמור וחזור ללוח הראשי
            </button>
        </div>

        <script>
            const accessKey = "{ACCESS_KEY}";
            const days = {json.dumps(w_info['days'], ensure_ascii=False)};
            const shifts = ["בוקר", "צהריים", "לילה"];
            let vec = {initial_vec};

            const styles = {{ 1: "bg-emerald-500 text-white", 0: "bg-rose-500 text-white", 2: "bg-amber-400 text-slate-900" }};
            const labels = {{ 1: "יכול", 0: "חוסם", 2: "מעדיף שלא" }};

            function render() {{
                const grid = document.getElementById("grid");
                grid.innerHTML = `<div></div>` + shifts.map(s => `<div class="font-bold text-slate-500 pb-1 text-xs">${{s}}</div>`).join("");
                for (let d = 0; d < 7; d++) {{
                    grid.innerHTML += `<div onclick="toggleDay(${{d}})" class="font-bold flex items-center justify-center bg-slate-200 rounded-lg cursor-pointer select-none py-2 text-xs" title="לחץ לחסימת כל היום">${{days[d]}}</div>`;
                    for (let s = 0; s < 3; s++) {{
                        const idx = d * 3 + s;
                        const val = vec[idx];
                        grid.innerHTML += `<button onclick="cycle(${{idx}})" class="${{styles[val]}} rounded-lg py-2.5 font-medium text-xs shadow-sm active:scale-95">${{labels[val]}}</button>`;
                    }}
                }}
            }}

            function cycle(idx) {{
                vec[idx] = vec[idx] === 1 ? 0 : (vec[idx] === 0 ? 2 : 1);
                render();
            }}

            function toggleDay(d) {{
                const allBlocked = [0,1,2].every(s => vec[d*3 + s] === 0);
                for (let s = 0; s < 3; s++) vec[d*3 + s] = allBlocked ? 1 : 0;
                render();
            }}

            async function submitShifts() {{
                const res = await fetch(`/api/submit/{token}?key=${{accessKey}}`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{week_id: "{week_id}", availability: vec}})
                }});
                if (res.ok) location.href = `/admin?week={week_id}&key=${{accessKey}}`;
            }}

            render();
        </script>
    </body>
    </html>
    """

# --- מסך ראשי: מחשבון משבצת ---
@app.get("/admin", response_class=HTMLResponse, dependencies=[Depends(verify_key)])
def admin_page(week: Optional[str] = None):
    w_info = parse_week_info(week)
    week_id = w_info["week_id"]

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM employees ORDER BY id")
    employees = cur.fetchall()

    cur.execute("SELECT employee_id FROM submissions WHERE week_id = ?", (week_id,))
    submitted_ids = {r["employee_id"] for r in cur.fetchall()}

    cur.execute("SELECT matrix_json FROM schedules WHERE week_id = ?", (week_id,))
    sched_row = cur.fetchone()
    schedule = json.loads(sched_row["matrix_json"]) if sched_row else None

    emp_rows = ""
    sample_json_dict = {}
    for e in employees:
        sample_json_dict[e["name"]] = [1] * 21
        status_badge = "<span class='text-emerald-700 font-bold'>✅ הוזן</span>" if e["id"] in submitted_ids else "<span class='text-slate-400'>ברירת מחדל (הכל פתוח)</span>"
        emp_rows += f"""
        <tr class="border-b hover:bg-slate-50">
            <td class="py-2"><input type="text" id="name_{e['id']}" value="{e['name']}" class="border rounded px-2 py-1 text-xs font-bold w-36"></td>
            <td class="py-2">
                <select id="role_{e['id']}" class="border rounded px-1.5 py-1 text-xs">
                    <option value="1" {'selected' if e['is_manager'] == 1 else ''}>אחמ"ש</option>
                    <option value="0" {'selected' if e['is_manager'] == 0 else ''}>עובד</option>
                </select>
            </td>
            <td class="py-2 text-center"><input type="number" id="max_{e['id']}" value="{e['max_shifts']}" min="1" max="14" class="border rounded px-2 py-1 text-xs w-14 text-center"></td>
            <td class="py-2 text-center"><input type="number" id="debt_{e['id']}" value="{e['discomfort_debt']}" min="0" max="50" class="border rounded px-2 py-1 text-xs w-14 text-center"></td>
            <td class="py-2 text-xs">{status_badge}</td>
            <td class="py-2 text-xs flex gap-2 items-center">
                <a href="/submit/{e['token']}?week={week_id}&key={ACCESS_KEY}" class="bg-blue-100 text-blue-800 hover:bg-blue-200 px-2.5 py-1 rounded font-bold">הזן משמרות</a>
                <button onclick="saveEmp({e['id']})" class="bg-slate-200 hover:bg-slate-300 px-2 py-1 rounded font-medium">שמור פרטים</button>
                <button onclick="deleteEmp({e['id']}, '{e['name']}')" class="text-rose-600 hover:underline mr-1">מחק</button>
            </td>
        </tr>"""

    schedule_html = ""
    if schedule and len(schedule) == 21 and len(schedule[0]) == len(employees):
        cost_mat = np.ones((21, len(employees)), dtype=int)
        for idx, emp in enumerate(employees):
            cur.execute(
                "SELECT availability_json FROM submissions WHERE week_id = ? AND employee_id = ?",
                (week_id, emp["id"])
            )
            sub = cur.fetchone()
            if sub:
                cost_mat[:, idx] = json.loads(sub["availability_json"])

        rows = ""
        total_discomforts = 0
        for d in range(7):
            cells = ""
            for s in range(3):
                idx = d * 3 + s
                assigned_tags = []
                for i in range(len(employees)):
                    if schedule[idx][i] == 1:
                        emp_name = employees[i]["name"]
                        if cost_mat[idx, i] == 2:
                            total_discomforts += 1
                            assigned_tags.append(f"<span class='inline-block bg-amber-200 text-amber-900 font-bold px-1.5 py-0.5 rounded ml-1' title='העדיף שלא'>⚠️ {emp_name}</span>")
                        else:
                            assigned_tags.append(f"<span class='inline-block bg-slate-100 px-1.5 py-0.5 rounded ml-1'>{emp_name}</span>")
                cells += f"<td class='border p-2 text-xs'>{' '.join(assigned_tags)}</td>"
            rows += f"<tr><td class='border p-2 font-bold bg-slate-50 text-xs'>{w_info['days'][d]}</td>{cells}</tr>"

        summary_badge = (
            f"<span class='text-xs font-semibold px-3 py-1 rounded-full bg-amber-100 text-amber-800'>שיבוצים בניגוד להעדפה: {total_discomforts}</span>"
            if total_discomforts > 0 else
            "<span class='text-xs font-semibold px-3 py-1 rounded-full bg-emerald-100 text-emerald-800'>✅ 0 פגיעות בהעדפות!</span>"
        )

        emp_counts_html = ""
        for i, emp in enumerate(employees):
            cnt = sum(schedule[s][i] for s in range(21))
            over = cnt > emp["max_shifts"]
            badge_cls = "bg-rose-100 text-rose-800 font-bold" if over else "bg-slate-100 text-slate-700"
            emp_counts_html += f"<span class='{badge_cls} px-2.5 py-1 rounded-lg text-xs'>{emp['name']}: {cnt}/{emp['max_shifts']}</span>"

        schedule_html = f"""
        <div class="bg-white rounded-2xl shadow p-5 mt-6">
            <div class="flex flex-wrap justify-between items-center gap-2 mb-3">
                <h2 class="text-lg font-bold">סידור עבודה משובץ ({w_info['week_label']})</h2>
                {summary_badge}
            </div>
            <div class="flex flex-wrap gap-1.5 mb-4">{emp_counts_html}</div>
            <table class="w-full border-collapse text-right">
                <thead><tr class="bg-slate-100"><th class="border p-2">יום</th><th class="border p-2">בוקר</th><th class="border p-2">צהריים</th><th class="border p-2">לילה</th></tr></thead>
                <tbody>{rows}</tbody>
            </table>
        </div>"""

    conn.close()
    sample_json_str = json.dumps(sample_json_dict, ensure_ascii=False, indent=2)

    return f"""
    <!DOCTYPE html>
    <html lang="he" dir="rtl">
    <head>
        <meta charset="UTF-8">
        <title>מחשבון משבצת - {w_info['week_label']}</title>
        <script src="https://cdn.tailwindcss.com"></script>
    </head>
    <body class="bg-slate-100 text-slate-800 p-5 max-w-5xl mx-auto">
        <div class="bg-white rounded-2xl shadow p-5 mb-6">
            <div class="flex flex-wrap justify-between items-center gap-4 border-b pb-4 mb-4">
                <div>
                    <h1 class="text-2xl font-bold">מחשבון שיבוץ משמרות</h1>
                    <div class="flex items-center gap-2 mt-2">
                        <a href="/admin?week={w_info['prev_week_id']}&key={ACCESS_KEY}" class="bg-slate-200 hover:bg-slate-300 px-3 py-1 rounded-lg text-sm font-medium">◀ שבוע קודם</a>
                        <span class="font-bold text-blue-700 px-3 py-1 bg-blue-50 rounded-lg">{w_info['week_label']}</span>
                        <a href="/admin?week={w_info['next_week_id']}&key={ACCESS_KEY}" class="bg-slate-200 hover:bg-slate-300 px-3 py-1 rounded-lg text-sm font-medium">שבוע הבא ▶</a>
                        <input type="date" value="{week_id}" onchange="location.href='/admin?week='+this.value+'&key={ACCESS_KEY}'" class="border rounded-lg px-2 py-1 text-sm mr-2" title="קפוץ לשבוע לפי תאריך">
                    </div>
                </div>
                <div class="flex gap-2">
                    <button onclick="document.getElementById('bulkBox').classList.toggle('hidden')" class="bg-slate-700 hover:bg-slate-800 text-white font-bold px-4 py-2.5 rounded-xl shadow text-sm">
                        🤖 הדבקת JSON (סוכן / ייבוא)
                    </button>
                    <button onclick="solve()" class="bg-emerald-600 hover:bg-emerald-700 text-white font-bold px-5 py-2.5 rounded-xl shadow text-sm">
                        ⚡ הרץ שיבוץ אוטומטי
                    </button>
                </div>
            </div>

            <p id="banner" class="hidden mb-4 p-3 rounded-xl text-sm font-semibold"></p>

            <!-- חלונית הדבקת JSON מהירה לסוכן -->
            <div id="bulkBox" class="hidden bg-slate-50 border border-slate-300 rounded-xl p-4 mb-4">
                <h3 class="text-sm font-bold mb-1">הזנת אילוצים מרוכזת (JSON — 21 ערכים לכל עובד: 1=יכול, 0=חוסם, 2=מעדיף שלא):</h3>
                <textarea id="bulkJson" rows="6" class="w-full border rounded-lg p-2 font-mono text-xs mb-2" dir="ltr">{sample_json_str}</textarea>
                <button onclick="submitBulk()" class="bg-blue-600 hover:bg-blue-700 text-white font-bold px-4 py-1.5 rounded-lg text-xs">טען נתונים לשבוע זה</button>
            </div>

            <!-- הוספת עובד -->
            <div class="bg-slate-50 p-3 rounded-xl mb-4 flex flex-wrap gap-2 items-center">
                <span class="text-sm font-bold ml-2">➕ הוספת עובד:</span>
                <input type="text" id="new_name" placeholder="שם העובד" class="border rounded-lg px-3 py-1.5 text-sm">
                <select id="new_role" class="border rounded-lg px-3 py-1.5 text-sm">
                    <option value="0">עובד רגיל</option>
                    <option value="1">אחמ"ש</option>
                </select>
                <input type="number" id="new_max" value="5" min="1" max="14" class="border rounded-lg px-2 py-1.5 text-sm w-20 text-center" title="מכסת משמרות בשבוע">
                <button onclick="addEmp()" class="bg-slate-800 hover:bg-slate-900 text-white text-sm font-bold px-4 py-1.5 rounded-lg">הוסף</button>
            </div>

            <table class="w-full text-right">
                <thead>
                    <tr class="border-b text-slate-500 text-xs">
                        <th class="pb-2">שם</th>
                        <th class="pb-2">תפקיד</th>
                        <th class="pb-2 text-center">מכסה שבועית</th>
                        <th class="pb-2 text-center">חוב אי-נוחות</th>
                        <th class="pb-2">סטטוס הזנה</th>
                        <th class="pb-2">פעולות</th>
                    </tr>
                </thead>
                <tbody>{emp_rows}</tbody>
            </table>
        </div>

        {schedule_html}

        <script>
            const accessKey = "{ACCESS_KEY}";
            const currentWeek = "{week_id}";

            function showBanner(text, isError = false) {{
                const b = document.getElementById("banner");
                b.innerText = text;
                b.className = "mb-4 p-3 rounded-xl text-sm font-semibold " + (isError ? "bg-rose-100 text-rose-800" : "bg-emerald-100 text-emerald-800");
                b.classList.remove("hidden");
            }}

            async function addEmp() {{
                const name = document.getElementById("new_name").value;
                const is_manager = parseInt(document.getElementById("new_role").value);
                const max_shifts = parseInt(document.getElementById("new_max").value);
                if (!name.trim()) return alert("יש להזין שם");

                const res = await fetch(`/api/employees?key=${{accessKey}}`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{name, is_manager, max_shifts}})
                }});
                if (res.ok) location.reload();
            }}

            async function saveEmp(id) {{
                const name = document.getElementById("name_" + id).value;
                const is_manager = parseInt(document.getElementById("role_" + id).value);
                const max_shifts = parseInt(document.getElementById("max_" + id).value);
                const discomfort_debt = parseInt(document.getElementById("debt_" + id).value);

                const res = await fetch(`/api/employees/${{id}}?key=${{accessKey}}`, {{
                    method: "PUT",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{name, is_manager, max_shifts, discomfort_debt}})
                }});
                if (res.ok) showBanner("פרטי העובד עודכנו!");
            }}

            async function deleteEmp(id, name) {{
                if (!confirm("למחוק את " + name + "?")) return;
                const res = await fetch(`/api/employees/${{id}}?key=${{accessKey}}`, {{method: "DELETE"}});
                if (res.ok) location.reload();
            }}

            async function submitBulk() {{
                try {{
                    const submissions = JSON.parse(document.getElementById("bulkJson").value);
                    const res = await fetch(`/api/bulk-import?key=${{accessKey}}`, {{
                        method: "POST",
                        headers: {{"Content-Type": "application/json"}},
                        body: JSON.stringify({{week_id: currentWeek, submissions}})
                    }});
                    const data = await res.json();
                    if (res.ok) {{
                        if (data.not_found && data.not_found.length > 0) {{
                            alert("הנתונים נטענו, אך השמות הבאים לא נמצאו בטבלת העובדים: " + data.not_found.join(", "));
                        }}
                        location.reload();
                    }} else {{
                        alert("שגיאה: " + data.detail);
                    }}
                }} catch (e) {{
                    alert("פורמט JSON לא תקין");
                }}
            }}

            async function solve() {{
                const res = await fetch(`/api/solve?week=${{currentWeek}}&g_managers=1&f_workers=1&key=${{accessKey}}`, {{method: "POST"}});
                const data = await res.json();
                if (res.ok) {{
                    if (data.warnings && data.warnings.length > 0) {{
                        alert("⚠️ הלוח שובץ חלקית עם החוסרים הבאים:\\n" + data.warnings.join("\\n"));
                    }}
                    location.reload();
                }} else {{
                    showBanner(data.detail, true);
                }}
            }}
        </script>
    </body>
    </html>
    """