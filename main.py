import os
import json
import secrets
from datetime import date, timedelta
from typing import List, Optional, Dict
import numpy as np
from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel
from database import get_db, init_db, default_requirements_dict
from solver import solve_weekly_schedule

app = FastAPI()
init_db()

ACCESS_KEY = os.environ.get("ACCESS_KEY", "local-dev-key")

def verify_key(request: Request):
    provided = request.query_params.get("key", "")
    if not secrets.compare_digest(provided, ACCESS_KEY):
        raise HTTPException(status_code=403, detail="גישה נדחתה: נדרש מפתח גישה תקף בכתובת ה-URL")

def parse_week_info(week_str: Optional[str] = None):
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

def load_week_requirements(cur, week_id: str, role_ids: List[int]) -> dict:
    """טוען דרישות שבועיות; אם טרם הוגדרו לשבוע, יורש מתבנית ברירת המחדל"""
    cur.execute("SELECT req_json FROM shift_requirements WHERE week_id = ?", (week_id,))
    row = cur.fetchone()
    if not row:
        cur.execute("SELECT req_json FROM shift_requirements WHERE week_id = 'default'")
        row = cur.fetchone()

    base = json.loads(row["req_json"]) if row else default_requirements_dict(role_ids)
    # השלמת תפקידים חדשים שנוספו לאחרונה
    for s in range(21):
        s_key = str(s)
        if s_key not in base:
            base[s_key] = {}
        for rid in role_ids:
            r_key = str(rid)
            if r_key not in base[s_key]:
                base[s_key][r_key] = {"min": 0, "max": 0}
    return base

# --- מודלים ל-API ---
class SubmissionPayload(BaseModel):
    week_id: str
    availability: List[int]

class BulkImportPayload(BaseModel):
    week_id: str
    submissions: Dict[str, List[int]]

class RoleCreate(BaseModel):
    name: str

class EmployeeCreate(BaseModel):
    name: str
    role_id: int
    min_shifts: int
    max_shifts: int
    is_shomer_shabbat: int

class EmployeeUpdate(BaseModel):
    name: str
    role_id: int
    min_shifts: int
    max_shifts: int
    is_shomer_shabbat: int
    discomfort_debt: int

class RequirementsPayload(BaseModel):
    week_id: str
    requirements: dict
    save_as_default: bool = False

@app.get("/")
def root(request: Request):
    verify_key(request)
    return RedirectResponse(url=f"/admin?key={ACCESS_KEY}")

# --- ניהול תפקידים ---
@app.post("/api/roles", dependencies=[Depends(verify_key)])
def add_role(role: RoleCreate):
    name = role.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="שם תפקיד לא יכול להיות ריק")
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute("INSERT INTO roles (name) VALUES (?)", (name,))
        conn.commit()
    except Exception:
        conn.close()
        raise HTTPException(status_code=400, detail="תפקיד בשם זה כבר קיים")
    conn.close()
    return {"status": "created"}

@app.delete("/api/roles/{role_id}", dependencies=[Depends(verify_key)])
def delete_role(role_id: int):
    if role_id in (1, 2):
        raise HTTPException(status_code=400, detail="לא ניתן למחוק תפקידי בסיס (עובד רגיל / אחמ\"ש)")
    conn = get_db()
    cur = conn.cursor()
    cur.execute("UPDATE employees SET role_id = 1 WHERE role_id = ?", (role_id,))
    cur.execute("DELETE FROM roles WHERE id = ?", (role_id,))
    conn.commit()
    conn.close()
    return {"status": "deleted"}

# --- ניהול עובדים ---
@app.post("/api/employees", dependencies=[Depends(verify_key)])
def add_employee(emp: EmployeeCreate):
    conn = get_db()
    cur = conn.cursor()
    token = secrets.token_urlsafe(8)
    is_mgr = 1 if emp.role_id == 2 else 0
    cur.execute(
        """INSERT INTO employees 
           (name, is_manager, role_id, min_shifts, max_shifts, is_shomer_shabbat, token) 
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (emp.name.strip(), is_mgr, emp.role_id, emp.min_shifts, emp.max_shifts, emp.is_shomer_shabbat, token)
    )
    conn.commit()
    conn.close()
    return {"status": "created"}

@app.put("/api/employees/{emp_id}", dependencies=[Depends(verify_key)])
def update_employee(emp_id: int, emp: EmployeeUpdate):
    conn = get_db()
    cur = conn.cursor()
    is_mgr = 1 if emp.role_id == 2 else 0
    cur.execute(
        """UPDATE employees 
           SET name = ?, is_manager = ?, role_id = ?, min_shifts = ?, max_shifts = ?, 
               is_shomer_shabbat = ?, discomfort_debt = ? 
           WHERE id = ?""",
        (emp.name.strip(), is_mgr, emp.role_id, emp.min_shifts, emp.max_shifts,
         emp.is_shomer_shabbat, emp.discomfort_debt, emp_id)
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

# --- שמירת דרישות משמרת (מינימום/מקסימום לכל תפקיד) ---
@app.post("/api/requirements", dependencies=[Depends(verify_key)])
def save_requirements(payload: RequirementsPayload):
    w_info = parse_week_info(payload.week_id)
    req_str = json.dumps(payload.requirements)
    conn = get_db()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO shift_requirements (week_id, req_json)
        VALUES (?, ?)
        ON CONFLICT(week_id) DO UPDATE SET req_json = excluded.req_json
    """, (w_info["week_id"], req_str))

    if payload.save_as_default:
        cur.execute("""
            INSERT INTO shift_requirements (week_id, req_json)
            VALUES ('default', ?)
            ON CONFLICT(week_id) DO UPDATE SET req_json = excluded.req_json
        """, (req_str,))

    conn.commit()
    conn.close()
    return {"status": "saved"}

# --- הזנת משמרות ---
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
def run_solver(week: str):
    w_info = parse_week_info(week)
    week_id = w_info["week_id"]
    prev_week_id = w_info["prev_week_id"]

    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM roles ORDER BY id")
    roles_rows = cur.fetchall()
    roles_map = {r["id"]: r["name"] for r in roles_rows}
    role_ids_list = list(roles_map.keys())

    cur.execute("SELECT * FROM employees ORDER BY id")
    employees = cur.fetchall()
    n = len(employees)

    if n == 0:
        conn.close()
        raise HTTPException(status_code=400, detail="אין עובדים במערכת")

    shift_reqs = load_week_requirements(cur, week_id, role_ids_list)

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

    emp_role_ids = np.array([e["role_id"] for e in employees], dtype=int)
    min_shifts = np.array([e["min_shifts"] for e in employees], dtype=int)
    max_shifts = np.array([e["max_shifts"] for e in employees], dtype=int)
    is_shomer_shabbat = np.array([e["is_shomer_shabbat"] for e in employees], dtype=int)
    discomfort_debt = np.array([e["discomfort_debt"] for e in employees], dtype=int)

    schedule, updated_debt, warnings = solve_weekly_schedule(
        cost_matrix=cost_matrix,
        role_ids=emp_role_ids,
        roles_map=roles_map,
        shift_reqs=shift_reqs,
        prev_last_shift=prev_last,
        min_shifts=min_shifts,
        max_shifts=max_shifts,
        is_shomer_shabbat=is_shomer_shabbat,
        discomfort_debt=discomfort_debt,
        days_labels=w_info["days"]
    )

    if schedule is None:
        conn.close()
        raise HTTPException(status_code=422, detail="לא נמצא שיבוץ חוקי כלל.")

    # החלפת אינדקס עובד בשם העובד באזהרות מינימום משמרות
    named_warnings = []
    for w in warnings:
        if w.startswith("עובד #"):
            parts = w.split(" ", 2)
            idx_num = int(parts[1].replace("#", "")) - 1
            emp_name = employees[idx_num]["name"] if 0 <= idx_num < n else parts[1]
            named_warnings.append(f"{emp_name} {parts[2]}")
        else:
            named_warnings.append(w)

    cur.execute("""
        INSERT INTO schedules (week_id, matrix_json, is_published)
        VALUES (?, ?, 1)
        ON CONFLICT(week_id) DO UPDATE SET matrix_json = excluded.matrix_json
    """, (week_id, json.dumps(schedule.tolist())))

    for idx, emp in enumerate(employees):
        cur.execute("UPDATE employees SET discomfort_debt = ? WHERE id = ?", (int(updated_debt[idx]), emp["id"]))

    conn.commit()
    conn.close()
    return {"status": "solved", "schedule": schedule.tolist(), "warnings": named_warnings}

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
    shabbat_note = "<p class='text-xs text-indigo-700 bg-indigo-50 p-2 rounded-lg mb-3 font-medium'>🕯️ מוגדר כשומר/ת שבת: משמרות שישי צהריים ועד מוצ״ש חסומות אוטומטית.</p>" if emp["is_shomer_shabbat"] == 1 else ""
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
            <p class="text-sm font-semibold text-blue-700 mb-2">שבוע: {w_info['week_label']}</p>
            {shabbat_note}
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
            const isShomerShabbat = {emp['is_shomer_shabbat']};

            const styles = {{ 1: "bg-emerald-500 text-white", 0: "bg-rose-500 text-white", 2: "bg-amber-400 text-slate-900" }};
            const labels = {{ 1: "יכול", 0: "חוסם", 2: "מעדיף שלא" }};

            function render() {{
                const grid = document.getElementById("grid");
                grid.innerHTML = `<div></div>` + shifts.map(s => `<div class="font-bold text-slate-500 pb-1 text-xs">${{s}}</div>`).join("");
                for (let d = 0; d < 7; d++) {{
                    grid.innerHTML += `<div onclick="toggleDay(${{d}})" class="font-bold flex items-center justify-center bg-slate-200 rounded-lg cursor-pointer select-none py-2 text-xs" title="לחץ לחסימת כל היום">${{days[d]}}</div>`;
                    for (let s = 0; s < 3; s++) {{
                        const idx = d * 3 + s;
                        if (isShomerShabbat === 1 && [16, 17, 18, 19].includes(idx)) {{
                            grid.innerHTML += `<div class="bg-indigo-100 text-indigo-800 rounded-lg py-2.5 font-bold text-xs">🕯️ שבת</div>`;
                        }} else {{
                            const val = vec[idx];
                            grid.innerHTML += `<button onclick="cycle(${{idx}})" class="${{styles[val]}} rounded-lg py-2.5 font-medium text-xs shadow-sm active:scale-95">${{labels[val]}}</button>`;
                        }}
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

    cur.execute("SELECT * FROM roles ORDER BY id")
    roles = cur.fetchall()
    roles_list = [{"id": r["id"], "name": r["name"]} for r in roles]
    roles_map = {r["id"]: r["name"] for r in roles}
    role_ids = [r["id"] for r in roles]

    cur.execute("SELECT * FROM employees ORDER BY id")
    employees = cur.fetchall()

    cur.execute("SELECT employee_id FROM submissions WHERE week_id = ?", (week_id,))
    submitted_ids = {r["employee_id"] for r in cur.fetchall()}

    cur.execute("SELECT matrix_json FROM schedules WHERE week_id = ?", (week_id,))
    sched_row = cur.fetchone()
    schedule = json.loads(sched_row["matrix_json"]) if sched_row else None

    week_reqs = load_week_requirements(cur, week_id, role_ids)

    # רשימת תגיות תפקידים לניהול
    roles_badges = ""
    for r in roles:
        del_btn = f"<button onclick='deleteRole({r['id']}, \"{r['name']}\")' class='text-rose-600 font-bold mr-1 hover:underline' title='מחק תפקיד'>×</button>" if r["id"] not in (1, 2) else ""
        roles_badges += f"<span class='inline-flex items-center bg-white border px-2.5 py-1 rounded-lg text-xs font-bold'>{r['name']}{del_btn}</span>"

    new_role_options = "".join(f"<option value='{r['id']}'>{r['name']}</option>" for r in roles)

    emp_rows = ""
    sample_json_dict = {}
    for e in employees:
        sample_json_dict[e["name"]] = [1] * 21
        status_badge = "<span class='text-emerald-700 font-bold'>✅ הוזן</span>" if e["id"] in submitted_ids else "<span class='text-slate-400'>פתוח</span>"
        role_opts = "".join(
            f"<option value='{r['id']}' {'selected' if e['role_id'] == r['id'] else ''}>{r['name']}</option>"
            for r in roles
        )
        shabbat_checked = "checked" if e["is_shomer_shabbat"] == 1 else ""
        emp_rows += f"""
        <tr class="border-b hover:bg-slate-50">
            <td class="py-2"><input type="text" id="name_{e['id']}" value="{e['name']}" class="border rounded px-2 py-1 text-xs font-bold w-32"></td>
            <td class="py-2">
                <select id="role_{e['id']}" class="border rounded px-1.5 py-1 text-xs">{role_opts}</select>
            </td>
            <td class="py-2 text-center">
                <input type="checkbox" id="shabbat_{e['id']}" {shabbat_checked} class="w-4 h-4 accent-indigo-600 cursor-pointer" title="שומר שבת">
            </td>
            <td class="py-2 text-center">
                <input type="number" id="min_{e['id']}" value="{e['min_shifts']}" min="0" max="14" class="border rounded px-1 py-1 text-xs w-11 text-center" title="מינימום">
                -
                <input type="number" id="max_{e['id']}" value="{e['max_shifts']}" min="1" max="14" class="border rounded px-1 py-1 text-xs w-11 text-center" title="מקסימום">
            </td>
            <td class="py-2 text-center"><input type="number" id="debt_{e['id']}" value="{e['discomfort_debt']}" min="0" max="50" class="border rounded px-1.5 py-1 text-xs w-12 text-center"></td>
            <td class="py-2 text-xs">{status_badge}</td>
            <td class="py-2 text-xs flex gap-1.5 items-center">
                <a href="/submit/{e['token']}?week={week_id}&key={ACCESS_KEY}" class="bg-blue-100 text-blue-800 hover:bg-blue-200 px-2 py-1 rounded font-bold">הזן</a>
                <button onclick="saveEmp({e['id']})" class="bg-slate-200 hover:bg-slate-300 px-2 py-1 rounded font-medium">שמור</button>
                <button onclick='deleteEmp({e["id"]}, {json.dumps(e["name"], ensure_ascii=False)})' class="text-rose-600 hover:underline">מחק</button>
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
                        r_label = roles_map.get(employees[i]["role_id"], "")
                        shabbat_icon = "🕯️ " if employees[i]["is_shomer_shabbat"] == 1 else ""
                        if cost_mat[idx, i] == 2:
                            total_discomforts += 1
                            assigned_tags.append(f"<span class='inline-block bg-amber-200 text-amber-900 font-bold px-1.5 py-0.5 rounded ml-1 mb-1' title='העדיף שלא ({r_label})'>⚠️ {shabbat_icon}{emp_name} <span class='text-[10px] opacity-75'>({r_label})</span></span>")
                        else:
                            assigned_tags.append(f"<span class='inline-block bg-slate-100 px-1.5 py-0.5 rounded ml-1 mb-1'>{shabbat_icon}{emp_name} <span class='text-[10px] text-slate-500'>({r_label})</span></span>")
                cells += f"<td class='border p-2 text-xs align-top'>{' '.join(assigned_tags)}</td>"
            rows += f"<tr><td class='border p-2 font-bold bg-slate-50 text-xs'>{w_info['days'][d]}</td>{cells}</tr>"

        summary_badge = (
            f"<span class='text-xs font-semibold px-3 py-1 rounded-full bg-amber-100 text-amber-800'>שיבוצים בניגוד להעדפה: {total_discomforts}</span>"
            if total_discomforts > 0 else
            "<span class='text-xs font-semibold px-3 py-1 rounded-full bg-emerald-100 text-emerald-800'>✅ 0 פגיעות בהעדפות!</span>"
        )

        emp_counts_html = ""
        for i, emp in enumerate(employees):
            cnt = sum(schedule[s][i] for s in range(21))
            out_of_bounds = cnt > emp["max_shifts"] or cnt < emp["min_shifts"]
            badge_cls = "bg-rose-100 text-rose-800 font-bold" if out_of_bounds else "bg-slate-100 text-slate-700"
            emp_counts_html += f"<span class='{badge_cls} px-2.5 py-1 rounded-lg text-xs'>{emp['name']}: {cnt} (יעד {emp['min_shifts']}-{emp['max_shifts']})</span>"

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
    <body class="bg-slate-100 text-slate-800 p-5 max-w-6xl mx-auto">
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
                <div class="flex flex-wrap gap-2">
                    <button onclick="document.getElementById('reqBox').classList.toggle('hidden')" class="bg-indigo-600 hover:bg-indigo-700 text-white font-bold px-4 py-2.5 rounded-xl shadow text-sm">
                        ⚙️ דרישות תקנים ותפקידים
                    </button>
                    <button onclick="document.getElementById('bulkBox').classList.toggle('hidden')" class="bg-slate-700 hover:bg-slate-800 text-white font-bold px-4 py-2.5 rounded-xl shadow text-sm">
                        🤖 הדבקת JSON
                    </button>
                    <button onclick="solve()" class="bg-emerald-600 hover:bg-emerald-700 text-white font-bold px-5 py-2.5 rounded-xl shadow text-sm">
                        ⚡ הרץ שיבוץ אוטומטי
                    </button>
                </div>
            </div>

            <p id="banner" class="hidden mb-4 p-3 rounded-xl text-sm font-semibold"></p>

            <!-- ניהול תפקידנים ודרישות מינימום/מקסימום לכל משמרת -->
            <div id="reqBox" class="hidden bg-indigo-50/70 border border-indigo-200 rounded-2xl p-4 mb-5">
                <div class="flex flex-wrap justify-between items-center gap-3 border-b border-indigo-200 pb-3 mb-4">
                    <div>
                        <h2 class="text-base font-bold text-indigo-950">ניהול תפקידנים ודרישות איוש (מינימום - מקסימום)</h2>
                        <p class="text-xs text-slate-600">הגדר כמה עובדים מכל תפקיד נדרשים בכל משמרת. מוצ״ש שמור אוטומטית לשומרי שבת בעדיפות עליונה.</p>
                    </div>
                    <div class="flex items-center gap-2">
                        <input type="text" id="new_role_name" placeholder="שם תפקיד חדש (למשל מוקדן)" class="border rounded-lg px-2.5 py-1 text-xs bg-white">
                        <button onclick="addRole()" class="bg-indigo-700 hover:bg-indigo-800 text-white text-xs font-bold px-3 py-1.5 rounded-lg">+ הוסף תפקיד</button>
                    </div>
                </div>

                <div class="flex flex-wrap items-center gap-2 mb-4">
                    <span class="text-xs font-bold text-slate-600">תפקידים פעילים:</span>
                    {roles_badges}
                </div>

                <!-- כלי העתקת דרישות מהירה -->
                <div class="bg-white border border-indigo-200 rounded-xl p-3 mb-4 flex flex-wrap items-center gap-2 text-xs">
                    <span class="font-bold text-indigo-900">📋 שכפול דרישות:</span>
                    <span>העתק את הדרישות של</span>
                    <select id="copySource" class="border rounded px-2 py-1 font-bold bg-slate-50"></select>
                    <span>אל:</span>
                    <select id="copyTarget" class="border rounded px-2 py-1 bg-slate-50">
                        <option value="all_shifts">כל 21 המשמרות בשבוע</option>
                        <option value="same_type_weekdays">אותה משמרת בימי חול (א׳-ה׳)</option>
                        <option value="same_type_all">אותה משמרת בכל הימים (א׳-שבת)</option>
                        <option value="same_day">כל המשמרות באותו יום</option>
                    </select>
                    <button onclick="copyRequirements()" class="bg-indigo-100 hover:bg-indigo-200 text-indigo-900 font-bold px-3 py-1 rounded-lg">העתק עכשיו</button>
                </div>

                <div class="overflow-x-auto bg-white rounded-xl border">
                    <table class="w-full text-right border-collapse text-xs" id="reqTable"></table>
                </div>

                <div class="flex flex-wrap justify-between items-center gap-3 mt-4">
                    <label class="inline-flex items-center gap-2 text-xs font-medium cursor-pointer">
                        <input type="checkbox" id="saveAsDefault" class="w-4 h-4 accent-indigo-600">
                        שמור תבנית זו גם כברירת מחדל לשבועות הבאים
                    </label>
                    <button onclick="saveRequirements()" class="bg-indigo-600 hover:bg-indigo-700 text-white font-bold px-5 py-2 rounded-xl text-xs shadow">
                        💾 שמור דרישות משמרות
                    </button>
                </div>
            </div>

            <!-- חלונית הדבקת JSON מהירה לסוכן -->
            <div id="bulkBox" class="hidden bg-slate-50 border border-slate-300 rounded-xl p-4 mb-4">
                <h3 class="text-sm font-bold mb-1">הזנת אילוצים מרוכזת (JSON — 21 ערכים לכל עובד: 1=יכול, 0=חוסם, 2=מעדיף שלא):</h3>
                <textarea id="bulkJson" rows="6" class="w-full border rounded-lg p-2 font-mono text-xs mb-2" dir="ltr">{sample_json_str}</textarea>
                <button onclick="submitBulk()" class="bg-blue-600 hover:bg-blue-700 text-white font-bold px-4 py-1.5 rounded-lg text-xs">טען נתונים לשבוע זה</button>
            </div>

            <!-- הוספת עובד -->
            <div class="bg-slate-50 p-3 rounded-xl mb-4 flex flex-wrap gap-2 items-center text-xs">
                <span class="text-sm font-bold ml-1">➕ הוספת עובד:</span>
                <input type="text" id="new_name" placeholder="שם העובד" class="border rounded-lg px-2.5 py-1.5">
                <select id="new_role" class="border rounded-lg px-2.5 py-1.5">{new_role_options}</select>
                <label class="inline-flex items-center gap-1 bg-white border rounded-lg px-2.5 py-1.5 cursor-pointer">
                    <input type="checkbox" id="new_shabbat" class="accent-indigo-600"> 🕯️ שומר שבת
                </label>
                <span class="text-slate-500">מינ׳:</span>
                <input type="number" id="new_min" value="3" min="0" max="14" class="border rounded-lg px-1.5 py-1.5 w-12 text-center">
                <span class="text-slate-500">מקס׳:</span>
                <input type="number" id="new_max" value="5" min="1" max="14" class="border rounded-lg px-1.5 py-1.5 w-12 text-center">
                <button onclick="addEmp()" class="bg-slate-800 hover:bg-slate-900 text-white font-bold px-4 py-1.5 rounded-lg">הוסף</button>
            </div>

            <div class="overflow-x-auto">
                <table class="w-full text-right">
                    <thead>
                        <tr class="border-b text-slate-500 text-xs">
                            <th class="pb-2">שם</th>
                            <th class="pb-2">תפקיד</th>
                            <th class="pb-2 text-center">🕯️ שבת</th>
                            <th class="pb-2 text-center">טווח משמרות</th>
                            <th class="pb-2 text-center">חוב אי-נוחות</th>
                            <th class="pb-2">סטטוס הזנה</th>
                            <th class="pb-2">פעולות</th>
                        </tr>
                    </thead>
                    <tbody>{emp_rows}</tbody>
                </table>
            </div>
        </div>

        {schedule_html}

        <script>
            const accessKey = "{ACCESS_KEY}";
            const currentWeek = "{week_id}";
            const daysLabels = {json.dumps(w_info['days'], ensure_ascii=False)};
            const shiftNames = ["בוקר", "צהריים", "לילה"];
            const rolesList = {json.dumps(roles_list, ensure_ascii=False)};
            let weekReqs = {json.dumps(week_reqs)};

            function showBanner(text, isError = false) {{
                const b = document.getElementById("banner");
                b.innerText = text;
                b.className = "mb-4 p-3 rounded-xl text-sm font-semibold " + (isError ? "bg-rose-100 text-rose-800" : "bg-emerald-100 text-emerald-800");
                b.classList.remove("hidden");
            }}

            function renderRequirementsTable() {{
                const srcSel = document.getElementById("copySource");
                srcSel.innerHTML = "";
                for (let s = 0; s < 21; s++) {{
                    const label = `${{daysLabels[Math.floor(s/3)]}} - ${{shiftNames[s%3]}}`;
                    srcSel.innerHTML += `<option value="${{s}}">${{label}}</option>`;
                }}

                const tbl = document.getElementById("reqTable");
                let head = `<thead class="bg-slate-100"><tr><th class="border p-2">יום</th>`;
                for (let s = 0; s < 3; s++) {{
                    head += `<th class="border p-2 text-center">${{shiftNames[s]}} (מינ׳ - מקס׳)</th>`;
                }}
                head += `</tr></thead>`;

                let body = `<tbody>`;
                for (let d = 0; d < 7; d++) {{
                    body += `<tr><td class="border p-2 font-bold bg-slate-50">${{daysLabels[d]}}</td>`;
                    for (let s = 0; s < 3; s++) {{
                        const idx = d * 3 + s;
                        const sKey = String(idx);
                        let cellHtml = `<div class="space-y-1">`;
                        for (const r of rolesList) {{
                            const rKey = String(r.id);
                            const curMin = weekReqs[sKey]?.[rKey]?.min ?? 0;
                            const curMax = weekReqs[sKey]?.[rKey]?.max ?? 0;
                            cellHtml += `
                                <div class="flex items-center justify-between gap-1 bg-slate-50 px-1.5 py-0.5 rounded">
                                    <span class="truncate max-w-[75px]" title="${{r.name}}">${{r.name}}:</span>
                                    <div class="flex items-center gap-0.5">
                                        <input type="number" min="0" max="15" value="${{curMin}}"
                                            onchange="updateReqVal(${{idx}}, ${{r.id}}, 'min', this.value)"
                                            class="border rounded w-9 text-center bg-white py-0.5" title="מינימום">
                                        <span>-</span>
                                        <input type="number" min="0" max="15" value="${{curMax}}"
                                            onchange="updateReqVal(${{idx}}, ${{r.id}}, 'max', this.value)"
                                            class="border rounded w-9 text-center bg-white py-0.5" title="מקסימום">
                                    </div>
                                </div>`;
                        }}
                        cellHtml += `</div>`;
                        body += `<td class="border p-1.5 align-top">${{cellHtml}}</td>`;
                    }}
                    body += `</tr>`;
                }}
                body += `</tbody>`;
                tbl.innerHTML = head + body;
            }}

            function updateReqVal(sIdx, roleId, field, val) {{
                const sKey = String(sIdx);
                const rKey = String(roleId);
                const num = Math.max(0, parseInt(val) || 0);
                if (!weekReqs[sKey]) weekReqs[sKey] = {{}};
                if (!weekReqs[sKey][rKey]) weekReqs[sKey][rKey] = {{min: 0, max: 0}};
                weekReqs[sKey][rKey][field] = num;
                if (field === 'min' && weekReqs[sKey][rKey].max < num) {{
                    weekReqs[sKey][rKey].max = num;
                    renderRequirementsTable();
                }}
            }}

            function copyRequirements() {{
                const srcIdx = parseInt(document.getElementById("copySource").value);
                const mode = document.getElementById("copyTarget").value;
                const srcData = JSON.parse(JSON.stringify(weekReqs[String(srcIdx)]));
                const srcShiftType = srcIdx % 3;
                const srcDay = Math.floor(srcIdx / 3);

                for (let s = 0; s < 21; s++) {{
                    let match = false;
                    if (mode === "all_shifts") match = true;
                    else if (mode === "same_type_weekdays" && (s % 3 === srcShiftType) && Math.floor(s / 3) < 5) match = true;
                    else if (mode === "same_type_all" && (s % 3 === srcShiftType)) match = true;
                    else if (mode === "same_day" && Math.floor(s / 3) === srcDay) match = true;

                    if (match) {{
                        weekReqs[String(s)] = JSON.parse(JSON.stringify(srcData));
                    }}
                }}
                renderRequirementsTable();
                showBanner("הדרישות שוכפלו בטבלה — לחץ על 'שמור דרישות משמרות' להחלה.");
            }}

            async function saveRequirements() {{
                const saveAsDefault = document.getElementById("saveAsDefault").checked;
                const res = await fetch(`/api/requirements?key=${{accessKey}}`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{week_id: currentWeek, requirements: weekReqs, save_as_default: saveAsDefault}})
                }});
                if (res.ok) showBanner("דרישות המשמרות נשמרו בהצלחה!");
            }}

            async function addRole() {{
                const name = document.getElementById("new_role_name").value;
                if (!name.trim()) return alert("יש להזין שם תפקיד");
                const res = await fetch(`/api/roles?key=${{accessKey}}`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{name}})
                }});
                const data = await res.json();
                if (res.ok) location.reload();
                else alert(data.detail || "שגיאה");
            }}

            async function deleteRole(id, name) {{
                if (!confirm("למחוק את התפקיד '" + name + "'? עובדים בתפקיד זה יועברו לעובד רגיל.")) return;
                const res = await fetch(`/api/roles/${{id}}?key=${{accessKey}}`, {{method: "DELETE"}});
                if (res.ok) location.reload();
            }}

            async function addEmp() {{
                const name = document.getElementById("new_name").value;
                const role_id = parseInt(document.getElementById("new_role").value);
                const min_shifts = parseInt(document.getElementById("new_min").value);
                const max_shifts = parseInt(document.getElementById("new_max").value);
                const is_shomer_shabbat = document.getElementById("new_shabbat").checked ? 1 : 0;
                if (!name.trim()) return alert("יש להזין שם");

                const res = await fetch(`/api/employees?key=${{accessKey}}`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{name, role_id, min_shifts, max_shifts, is_shomer_shabbat}})
                }});
                if (res.ok) location.reload();
            }}

            async function saveEmp(id) {{
                const name = document.getElementById("name_" + id).value;
                const role_id = parseInt(document.getElementById("role_" + id).value);
                const min_shifts = parseInt(document.getElementById("min_" + id).value);
                const max_shifts = parseInt(document.getElementById("max_" + id).value);
                const is_shomer_shabbat = document.getElementById("shabbat_" + id).checked ? 1 : 0;
                const discomfort_debt = parseInt(document.getElementById("debt_" + id).value);

                const res = await fetch(`/api/employees/${{id}}?key=${{accessKey}}`, {{
                    method: "PUT",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{name, role_id, min_shifts, max_shifts, is_shomer_shabbat, discomfort_debt}})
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
                const res = await fetch(`/api/solve?week=${{currentWeek}}&key=${{accessKey}}`, {{method: "POST"}});
                const data = await res.json();
                if (res.ok) {{
                    if (data.warnings && data.warnings.length > 0) {{
                        alert("⚠️ הלוח שובץ עם ההערות הבאות:\\n" + data.warnings.join("\\n"));
                    }}
                    location.reload();
                }} else {{
                    showBanner(data.detail, true);
                }}
            }}

            renderRequirementsTable();
        </script>
    </body>
    </html>
    """