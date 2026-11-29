import os
import json
import html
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

def load_week_requirements(cur, week_id: str, extra_role_ids: List[int]) -> dict:
    cur.execute("SELECT req_json FROM shift_requirements WHERE week_id = ?", (week_id,))
    row = cur.fetchone()
    if not row:
        cur.execute("SELECT req_json FROM shift_requirements WHERE week_id = 'default'")
        row = cur.fetchone()

    base = json.loads(row["req_json"]) if row else default_requirements_dict(extra_role_ids)
    if "managers" not in base.get("0", {}):
        base = default_requirements_dict(extra_role_ids)

    for s in range(21):
        s_key = str(s)
        if s_key not in base:
            base[s_key] = {"managers": {"min": 1, "max": 1}, "total": {"min": 2, "max": 2}, "extra": {}}
        if "extra" not in base[s_key]:
            base[s_key]["extra"] = {}
        for rid in extra_role_ids:
            r_key = str(rid)
            if r_key not in base[s_key]["extra"]:
                base[s_key]["extra"][r_key] = {"min": 0, "max": 0}
    return base

# --- מודלים ל-API ---
class SubmissionPayload(BaseModel):
    week_id: str
    availability: List[int]

class BulkImportPayload(BaseModel):
    week_id: str
    submissions: Dict[str, List[int]]

class ExtraRoleCreate(BaseModel):
    name: str

class EmployeeCreate(BaseModel):
    name: str
    is_manager: int
    extra_role_ids: List[int] = []
    min_shifts: int
    max_shifts: int
    is_shomer_shabbat: int

class EmployeeUpdate(BaseModel):
    name: str
    is_manager: int
    extra_role_ids: List[int] = []
    min_shifts: int
    max_shifts: int
    is_shomer_shabbat: int
    is_active: int
    discomfort_debt: int

class RequirementsPayload(BaseModel):
    week_id: str
    requirements: dict
    save_as_default: bool = False

@app.get("/")
def root(request: Request):
    verify_key(request)
    return RedirectResponse(url=f"/admin?key={ACCESS_KEY}")

# --- ניהול תפקידנים נוספים ---
@app.post("/api/extra-roles", dependencies=[Depends(verify_key)])
def add_extra_role(role: ExtraRoleCreate):
    name = role.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="שם תפקיד לא יכול להיות ריק")
    conn = get_db()
    cur = conn.cursor()
    try:
        cur.execute("INSERT INTO extra_roles (name) VALUES (?)", (name,))
        conn.commit()
    except Exception:
        conn.close()
        raise HTTPException(status_code=400, detail="תפקיד בשם זה כבר קיים")
    conn.close()
    return {"status": "created"}

@app.delete("/api/extra-roles/{role_id}", dependencies=[Depends(verify_key)])
def delete_extra_role(role_id: int):
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT id, extra_roles_json FROM employees")
    for emp in cur.fetchall():
        r_list = json.loads(emp["extra_roles_json"] or "[]")
        if role_id in r_list:
            r_list = [r for r in r_list if r != role_id]
            cur.execute("UPDATE employees SET extra_roles_json = ? WHERE id = ?", (json.dumps(r_list), emp["id"]))
    cur.execute("DELETE FROM extra_roles WHERE id = ?", (role_id,))
    conn.commit()
    conn.close()
    return {"status": "deleted"}

# --- ניהול עובדים ---
@app.post("/api/employees", dependencies=[Depends(verify_key)])
def add_employee(emp: EmployeeCreate):
    conn = get_db()
    cur = conn.cursor()
    token = secrets.token_urlsafe(8)
    er_json = json.dumps(sorted(set(emp.extra_role_ids)))
    cur.execute(
        """INSERT INTO employees 
           (name, is_manager, extra_roles_json, min_shifts, max_shifts, is_shomer_shabbat, is_active, token) 
           VALUES (?, ?, ?, ?, ?, ?, 1, ?)""",
        (emp.name.strip(), emp.is_manager, er_json, emp.min_shifts, emp.max_shifts, emp.is_shomer_shabbat, token)
    )
    conn.commit()
    conn.close()
    return {"status": "created"}

@app.put("/api/employees/{emp_id}", dependencies=[Depends(verify_key)])
def update_employee(emp_id: int, emp: EmployeeUpdate):
    conn = get_db()
    cur = conn.cursor()
    er_json = json.dumps(sorted(set(emp.extra_role_ids)))
    cur.execute(
        """UPDATE employees 
           SET name = ?, is_manager = ?, extra_roles_json = ?, min_shifts = ?, max_shifts = ?, 
               is_shomer_shabbat = ?, is_active = ?, discomfort_debt = ? 
           WHERE id = ?""",
        (emp.name.strip(), emp.is_manager, er_json, emp.min_shifts, emp.max_shifts,
         emp.is_shomer_shabbat, emp.is_active, emp.discomfort_debt, emp_id)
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

# --- שמירת דרישות משמרת ---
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
    cur.execute("SELECT * FROM extra_roles ORDER BY id")
    extra_roles_rows = cur.fetchall()
    extra_roles_map = {r["id"]: r["name"] for r in extra_roles_rows}
    extra_role_ids_list = list(extra_roles_map.keys())

    cur.execute("SELECT * FROM employees ORDER BY is_active DESC, id ASC")
    employees = cur.fetchall()
    n = len(employees)

    if n == 0:
        conn.close()
        raise HTTPException(status_code=400, detail="אין עובדים במערכת")

    shift_reqs = load_week_requirements(cur, week_id, extra_role_ids_list)

    cost_matrix = np.ones((21, n), dtype=int)
    for idx, emp in enumerate(employees):
        if emp["is_active"] == 0:
            cost_matrix[:, idx] = 0
            continue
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
    emp_extra_roles = [set(json.loads(e["extra_roles_json"] or "[]")) for e in employees]
    min_shifts = np.array([e["min_shifts"] if e["is_active"] == 1 else 0 for e in employees], dtype=int)
    max_shifts = np.array([e["max_shifts"] if e["is_active"] == 1 else 0 for e in employees], dtype=int)
    is_shomer_shabbat = np.array([e["is_shomer_shabbat"] for e in employees], dtype=int)
    discomfort_debt = np.array([e["discomfort_debt"] for e in employees], dtype=int)

    schedule, updated_debt, warnings = solve_weekly_schedule(
        cost_matrix=cost_matrix,
        is_manager=is_manager,
        emp_extra_roles=emp_extra_roles,
        extra_roles_map=extra_roles_map,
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
        <title>הזנת משמרות - {html.escape(emp['name'])}</title>
        <script src="https://cdn.tailwindcss.com"></script>
        <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/driver.js@1.3.1/dist/driver.css"/>
        <script src="https://cdn.jsdelivr.net/npm/driver.js@1.3.1/dist/driver.js.iife.js"></script>
        <style>
            .driver-popover {{ direction: rtl; text-align: right; font-family: inherit; }}
            .driver-popover-footer {{ direction: ltr; }}
        </style>
    </head>
    <body class="bg-slate-100 text-slate-800 p-4 max-w-md mx-auto">
        <div class="bg-white rounded-2xl shadow p-5 mb-4">
            <div class="flex justify-between items-center mb-2">
                <h1 class="text-xl font-bold">הזנה עבור: {html.escape(emp['name'])}</h1>
                <div class="flex items-center gap-2">
                    <button onclick="startEmpTour()" class="text-xs bg-slate-100 hover:bg-slate-200 text-slate-700 px-2 py-1 rounded font-bold">❓ עזרה</button>
                    <a href="/admin?week={week_id}&key={ACCESS_KEY}" class="text-xs text-blue-600 font-bold hover:underline">◀ ללוח</a>
                </div>
            </div>
            <p class="text-sm font-semibold text-blue-700 mb-2">שבוע: {w_info['week_label']}</p>
            {shabbat_note}
            <div id="empLegend" class="flex gap-2 text-xs font-medium mb-4">
                <span class="px-2 py-1 rounded bg-emerald-100 text-emerald-800">🟢 יכול</span>
                <span class="px-2 py-1 rounded bg-rose-100 text-rose-800">🔴 לא יכול</span>
                <span class="px-2 py-1 rounded bg-amber-100 text-amber-800">🟡 מעדיף שלא</span>
            </div>

            <div id="grid" class="grid grid-cols-4 gap-2 text-center text-sm"></div>

            <button id="empSaveBtn" onclick="submitShifts()" class="mt-6 w-full bg-blue-600 hover:bg-blue-700 text-white font-bold py-3 rounded-xl shadow transition">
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

            function startEmpTour() {{
                const driver = window.driver.js.driver;
                const tour = driver({{
                    showProgress: true,
                    nextBtnText: 'הבא ◀',
                    prevBtnText: '▶ הקודם',
                    doneBtnText: 'הבנתי!',
                    steps: [
                        {{ element: '#empLegend', popover: {{ title: 'מקרא זמינות', description: 'לכל משמרת יש 3 מצבים: ירוק (יכול), אדום (חוסם לגמרי), וצהוב (מעדיף שלא — ישובץ רק אם אין ברירה).' }} }},
                        {{ element: '#grid', popover: {{ title: 'בחירת משמרות מהירה', description: 'לחץ על משבצת כדי להחליף מצב, או לחץ על שם היום בצד ימין כדי לחסום/לפתוח יום שלם בבת אחת.' }} }},
                        {{ element: '#empSaveBtn', popover: {{ title: 'שמירת האילוצים', description: 'בסיום לחץ כאן והנתונים יישמרו אוטומטית אצל המשבצת.' }} }}
                    ]
                }});
                tour.drive();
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

    cur.execute("SELECT * FROM extra_roles ORDER BY id")
    extra_roles = cur.fetchall()
    extra_roles_list = [{"id": r["id"], "name": r["name"]} for r in extra_roles]
    extra_roles_map = {r["id"]: r["name"] for r in extra_roles}
    extra_role_ids = [r["id"] for r in extra_roles]

    cur.execute("SELECT * FROM employees ORDER BY is_active DESC, id ASC")
    employees = cur.fetchall()

    cur.execute("SELECT employee_id FROM submissions WHERE week_id = ?", (week_id,))
    submitted_ids = {r["employee_id"] for r in cur.fetchall()}

    cur.execute("SELECT matrix_json FROM schedules WHERE week_id = ?", (week_id,))
    sched_row = cur.fetchone()
    schedule = json.loads(sched_row["matrix_json"]) if sched_row else None

    week_reqs = load_week_requirements(cur, week_id, extra_role_ids)

    extra_roles_badges = ""
    for r in extra_roles:
        safe_rname = html.escape(r["name"], quote=True)
        extra_roles_badges += f"""
        <span class='inline-flex items-center bg-white border px-2.5 py-1 rounded-lg text-xs font-bold'>
            {safe_rname}
            <button data-id="{r['id']}" data-name="{safe_rname}" onclick="deleteExtraRole(this)" class='text-rose-600 font-bold mr-1.5 hover:underline' title='מחק תפקיד'>×</button>
        </span>"""
    if not extra_roles_badges:
        extra_roles_badges = "<span class='text-xs text-slate-400'>אין תפקידנים נוספים מוגדרים</span>"

    new_extra_checkboxes = ""
    if extra_roles:
        new_extra_checkboxes = "<div class='flex flex-wrap gap-1.5 items-center bg-white border rounded-lg px-2 py-1'>" + "".join(
            f"<label class='inline-flex items-center gap-1 cursor-pointer text-xs'><input type='checkbox' class='new-extra-cb accent-indigo-600' value='{r['id']}'> {html.escape(r['name'])}</label>"
            for r in extra_roles
        ) + "</div>"

    emp_rows = ""
    sample_json_dict = {}
    for idx_row, e in enumerate(employees):
        if e["is_active"] == 1:
            sample_json_dict[e["name"]] = [1] * 21

        safe_name = html.escape(e["name"], quote=True)
        row_opacity = "opacity-50 bg-slate-100" if e["is_active"] == 0 else "hover:bg-slate-50"
        status_badge = (
            "<span class='text-slate-500 font-bold'>⏸️ מוקפא</span>"
            if e["is_active"] == 0 else
            ("<span class='text-emerald-700 font-bold'>✅ הוזן</span>" if e["id"] in submitted_ids else "<span class='text-slate-400'>פתוח</span>")
        )
        emp_er_set = set(json.loads(e["extra_roles_json"] or "[]"))
        if extra_roles:
            extra_cbs = "<div class='flex flex-wrap gap-1.5'>" + "".join(
                f"""<label class='inline-flex items-center gap-1 bg-indigo-50/70 border border-indigo-100 px-1.5 py-0.5 rounded text-[11px] cursor-pointer'>
                    <input type='checkbox' class='emp-extra-cb-{e["id"]} accent-indigo-600' value='{r["id"]}' {'checked' if r['id'] in emp_er_set else ''}>
                    {html.escape(r['name'])}
                </label>"""
                for r in extra_roles
            ) + "</div>"
        else:
            extra_cbs = "<span class='text-slate-300 text-xs'>—</span>"

        shabbat_checked = "checked" if e["is_shomer_shabbat"] == 1 else ""
        active_checked = "checked" if e["is_active"] == 1 else ""
        first_submit_id = "id='tourFirstSubmit'" if idx_row == 0 else ""

        emp_rows += f"""
        <tr class="border-b {row_opacity}">
            <td class="py-2"><input type="text" id="name_{e['id']}" value="{safe_name}" class="border rounded px-2 py-1 text-xs font-bold w-32"></td>
            <td class="py-2">
                <select id="mgr_{e['id']}" class="border rounded px-1.5 py-1 text-xs font-medium">
                    <option value="0" {'selected' if e['is_manager'] == 0 else ''}>עובד</option>
                    <option value="1" {'selected' if e['is_manager'] == 1 else ''}>אחמ"ש</option>
                </select>
            </td>
            <td class="py-2">{extra_cbs}</td>
            <td class="py-2 text-center">
                <input type="checkbox" id="shabbat_{e['id']}" {shabbat_checked} class="w-4 h-4 accent-indigo-600 cursor-pointer" title="שומר שבת">
            </td>
            <td class="py-2 text-center whitespace-nowrap">
                <input type="number" id="min_{e['id']}" value="{e['min_shifts']}" min="0" max="14" class="border rounded px-1 py-1 text-xs w-11 text-center">
                -
                <input type="number" id="max_{e['id']}" value="{e['max_shifts']}" min="1" max="14" class="border rounded px-1 py-1 text-xs w-11 text-center">
            </td>
            <td class="py-2 text-center"><input type="number" id="debt_{e['id']}" value="{e['discomfort_debt']}" min="0" max="50" class="border rounded px-1 py-1 text-xs w-11 text-center"></td>
            <td class="py-2 text-center">
                <input type="checkbox" id="active_{e['id']}" {active_checked} class="w-4 h-4 accent-emerald-600 cursor-pointer" title="פעיל בשיבוץ">
            </td>
            <td class="py-2 text-xs whitespace-nowrap">{status_badge}</td>
            <td class="py-2 text-xs whitespace-nowrap">
                <div class="flex gap-1.5 items-center">
                    <a {first_submit_id} href="/submit/{e['token']}?week={week_id}&key={ACCESS_KEY}" class="bg-blue-100 text-blue-800 hover:bg-blue-200 px-2 py-1 rounded font-bold">הזן</a>
                    <button onclick="saveEmp({e['id']})" class="bg-slate-200 hover:bg-slate-300 px-2 py-1 rounded font-medium">שמור</button>
                    <button data-id="{e['id']}" data-name="{safe_name}" onclick="deleteEmp(this)" class="text-rose-600 hover:underline font-medium">מחק</button>
                </div>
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
                        emp_name = html.escape(employees[i]["name"])
                        badges = []
                        if employees[i]["is_manager"] == 1:
                            badges.append("אחמ\"ש")
                        emp_er_list = json.loads(employees[i]["extra_roles_json"] or "[]")
                        for rid in emp_er_list:
                            if rid in extra_roles_map:
                                badges.append(html.escape(extra_roles_map[rid]))
                        role_suffix = f" <span class='text-[10px] opacity-75'>({' + '.join(badges)})</span>" if badges else ""
                        shabbat_icon = "🕯️ " if employees[i]["is_shomer_shabbat"] == 1 else ""

                        if cost_mat[idx, i] == 2:
                            total_discomforts += 1
                            assigned_tags.append(f"<span class='inline-block bg-amber-200 text-amber-900 font-bold px-1.5 py-0.5 rounded ml-1 mb-1' title='העדיף שלא'>⚠️ {shabbat_icon}{emp_name}{role_suffix}</span>")
                        else:
                            bg_cls = "bg-blue-50 border border-blue-200" if employees[i]["is_manager"] == 1 else "bg-slate-100"
                            assigned_tags.append(f"<span class='inline-block {bg_cls} px-1.5 py-0.5 rounded ml-1 mb-1'>{shabbat_icon}{emp_name}{role_suffix}</span>")
                cells += f"<td class='border p-2 text-xs align-top'>{' '.join(assigned_tags)}</td>"
            rows += f"<tr><td class='border p-2 font-bold bg-slate-50 text-xs'>{w_info['days'][d]}</td>{cells}</tr>"

        summary_badge = (
            f"<span class='text-xs font-semibold px-3 py-1 rounded-full bg-amber-100 text-amber-800'>שיבוצים בניגוד להעדפה: {total_discomforts}</span>"
            if total_discomforts > 0 else
            "<span class='text-xs font-semibold px-3 py-1 rounded-full bg-emerald-100 text-emerald-800'>✅ 0 פגיעות בהעדפות!</span>"
        )

        emp_counts_html = ""
        for i, emp in enumerate(employees):
            if emp["is_active"] == 0:
                continue
            cnt = sum(schedule[s][i] for s in range(21))
            out_of_bounds = cnt > emp["max_shifts"] or cnt < emp["min_shifts"]
            badge_cls = "bg-rose-100 text-rose-800 font-bold" if out_of_bounds else "bg-slate-100 text-slate-700"
            emp_counts_html += f"<span class='{badge_cls} px-2.5 py-1 rounded-lg text-xs'>{html.escape(emp['name'])}: {cnt} (יעד {emp['min_shifts']}-{emp['max_shifts']})</span>"

        schedule_html = f"""
        <div id="tourScheduleBox" class="bg-white rounded-2xl shadow p-5 mt-6">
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
        <title>מחשבון המשמרות של שיר - {w_info['week_label']}</title>
        <script src="https://cdn.tailwindcss.com"></script>
        <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/driver.js@1.3.1/dist/driver.css"/>
        <script src="https://cdn.jsdelivr.net/npm/driver.js@1.3.1/dist/driver.js.iife.js"></script>
        <style>
            .driver-popover {{ direction: rtl; text-align: right; font-family: inherit; }}
            .driver-popover-footer {{ direction: ltr; }}
        </style>
    </head>
    <body class="bg-slate-100 text-slate-800 p-5 max-w-6xl mx-auto">
        <div class="bg-white rounded-2xl shadow p-5 mb-6">
            <div class="flex flex-wrap justify-between items-center gap-4 border-b pb-4 mb-4">
                <div id="tourWeekNav">
                    <h1 class="text-2xl font-bold"> מחשבון המשמרות של שיר</h1>
                    <div class="flex items-center gap-2 mt-2">
                        <a href="/admin?week={w_info['prev_week_id']}&key={ACCESS_KEY}" class="bg-slate-200 hover:bg-slate-300 px-3 py-1 rounded-lg text-sm font-medium">◀ שבוע קודם</a>
                        <span class="font-bold text-blue-700 px-3 py-1 bg-blue-50 rounded-lg">{w_info['week_label']}</span>
                        <a href="/admin?week={w_info['next_week_id']}&key={ACCESS_KEY}" class="bg-slate-200 hover:bg-slate-300 px-3 py-1 rounded-lg text-sm font-medium">שבוע הבא ▶</a>
                        <input type="date" value="{week_id}" onchange="location.href='/admin?week='+this.value+'&key={ACCESS_KEY}'" class="border rounded-lg px-2 py-1 text-sm mr-2">
                    </div>
                </div>
                <div class="flex flex-wrap gap-2">
                    <button id="tourHelpBtn" onclick="startAdminTour()" class="bg-amber-100 hover:bg-amber-200 text-amber-900 font-bold px-3.5 py-2.5 rounded-xl text-sm border border-amber-300">
                        ❓ סיור הדרכה
                    </button>
                    <button id="tourReqBtn" onclick="document.getElementById('reqBox').classList.toggle('hidden')" class="bg-indigo-600 hover:bg-indigo-700 text-white font-bold px-4 py-2.5 rounded-xl shadow text-sm">
                        ⚙️ דרישות תקנים ותפקידנים
                    </button>
                    <button id="tourBulkBtn" onclick="document.getElementById('bulkBox').classList.toggle('hidden')" class="bg-slate-700 hover:bg-slate-800 text-white font-bold px-4 py-2.5 rounded-xl shadow text-sm">
                        🤖 הדבקת JSON
                    </button>
                    <button id="tourSolveBtn" onclick="solve()" class="bg-emerald-600 hover:bg-emerald-700 text-white font-bold px-5 py-2.5 rounded-xl shadow text-sm">
                        ⚡ הרץ שיבוץ אוטומטי
                    </button>
                </div>
            </div>

            <p id="banner" class="hidden mb-4 p-3 rounded-xl text-sm font-semibold"></p>

            <!-- ניהול תפקידנים נוספים ודרישות מינימום/מקסימום -->
            <div id="reqBox" class="hidden bg-indigo-50/70 border border-indigo-200 rounded-2xl p-4 mb-5">
                <div class="flex flex-wrap justify-between items-center gap-3 border-b border-indigo-200 pb-3 mb-4">
                    <div>
                        <h2 class="text-base font-bold text-indigo-950">ניהול תפקידנים נוספים ודרישות איוש (מינ׳ - מקס׳)</h2>
                        <p class="text-xs text-slate-600">אחמ"ש נספר אוטומטית גם בתוך סה"כ העובדים במשמרת. כל עובד יכול להחזיק בכמה תפקידנים נוספים במקביל.</p>
                    </div>
                    <div class="flex items-center gap-2">
                        <input type="text" id="new_extra_role_name" placeholder="שם תפקידן נוסף (למשל מוקדן)" class="border rounded-lg px-2.5 py-1 text-xs bg-white">
                        <button onclick="addExtraRole()" class="bg-indigo-700 hover:bg-indigo-800 text-white text-xs font-bold px-3 py-1.5 rounded-lg">+ הוסף תפקידן</button>
                    </div>
                </div>

                <div class="flex flex-wrap items-center gap-2 mb-4">
                    <span class="text-xs font-bold text-slate-600">תפקידנים נוספים פעילים:</span>
                    {extra_roles_badges}
                </div>

                <div id="tourCopyBar" class="bg-white border border-indigo-200 rounded-xl p-3 mb-4 flex flex-wrap items-center gap-2 text-xs">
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

            <div id="bulkBox" class="hidden bg-slate-50 border border-slate-300 rounded-xl p-4 mb-4">
                <h3 class="text-sm font-bold mb-1">הזנת אילוצים מרוכזת (JSON — 21 ערכים לכל עובד: 1=יכול, 0=חוסם, 2=מעדיף שלא):</h3>
                <textarea id="bulkJson" rows="6" class="w-full border rounded-lg p-2 font-mono text-xs mb-2" dir="ltr">{sample_json_str}</textarea>
                <button onclick="submitBulk()" class="bg-blue-600 hover:bg-blue-700 text-white font-bold px-4 py-1.5 rounded-lg text-xs">טען נתונים לשבוע זה</button>
            </div>

            <!-- הוספת עובד -->
            <div id="tourAddEmpBar" class="bg-slate-50 p-3 rounded-xl mb-4 flex flex-wrap gap-2 items-center text-xs">
                <span class="text-sm font-bold ml-1">➕ הוספת עובד:</span>
                <input type="text" id="new_name" placeholder="שם העובד" class="border rounded-lg px-2.5 py-1.5">
                <select id="new_mgr" class="border rounded-lg px-2.5 py-1.5 font-medium">
                    <option value="0">עובד</option>
                    <option value="1">אחמ"ש</option>
                </select>
                {new_extra_checkboxes}
                <label class="inline-flex items-center gap-1 bg-white border rounded-lg px-2.5 py-1.5 cursor-pointer">
                    <input type="checkbox" id="new_shabbat" class="accent-indigo-600"> 🕯️ שומר שבת
                </label>
                <span class="text-slate-500">מינ׳:</span>
                <input type="number" id="new_min" value="3" min="0" max="14" class="border rounded-lg px-1.5 py-1.5 w-12 text-center">
                <span class="text-slate-500">מקס׳:</span>
                <input type="number" id="new_max" value="5" min="1" max="14" class="border rounded-lg px-1.5 py-1.5 w-12 text-center">
                <button onclick="addEmp()" class="bg-slate-800 hover:bg-slate-900 text-white font-bold px-4 py-1.5 rounded-lg">הוסף</button>
            </div>

            <div id="tourEmpTable" class="overflow-x-auto">
                <table class="w-full text-right">
                    <thead>
                        <tr class="border-b text-slate-500 text-xs">
                            <th class="pb-2">שם</th>
                            <th class="pb-2">דרגה</th>
                            <th class="pb-2">תפקידנים נוספים</th>
                            <th class="pb-2 text-center">🕯️ שבת</th>
                            <th class="pb-2 text-center">טווח משמרות</th>
                            <th class="pb-2 text-center">חוב</th>
                            <th class="pb-2 text-center">פעיל</th>
                            <th class="pb-2">הזנה</th>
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
            const extraRolesList = {json.dumps(extra_roles_list, ensure_ascii=False)};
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
                        const mMin = weekReqs[sKey]?.managers?.min ?? 1;
                        const mMax = weekReqs[sKey]?.managers?.max ?? 1;
                        const tMin = weekReqs[sKey]?.total?.min ?? 2;
                        const tMax = weekReqs[sKey]?.total?.max ?? 2;

                        let cellHtml = `
                        <div class="space-y-1">
                            <div class="flex items-center justify-between gap-1 bg-blue-50 px-1.5 py-0.5 rounded font-bold text-blue-900">
                                <span>אחמ"שים:</span>
                                <div class="flex items-center gap-0.5">
                                    <input type="number" min="0" max="15" value="${{mMin}}" onchange="updateBaseReq(${{idx}}, 'managers', 'min', this.value)" class="border rounded w-9 text-center bg-white py-0.5">
                                    <span>-</span>
                                    <input type="number" min="0" max="15" value="${{mMax}}" onchange="updateBaseReq(${{idx}}, 'managers', 'max', this.value)" class="border rounded w-9 text-center bg-white py-0.5">
                                </div>
                            </div>
                            <div class="flex items-center justify-between gap-1 bg-slate-100 px-1.5 py-0.5 rounded font-bold">
                                <span>סה"כ עובדים:</span>
                                <div class="flex items-center gap-0.5">
                                    <input type="number" min="0" max="25" value="${{tMin}}" onchange="updateBaseReq(${{idx}}, 'total', 'min', this.value)" class="border rounded w-9 text-center bg-white py-0.5">
                                    <span>-</span>
                                    <input type="number" min="0" max="25" value="${{tMax}}" onchange="updateBaseReq(${{idx}}, 'total', 'max', this.value)" class="border rounded w-9 text-center bg-white py-0.5">
                                </div>
                            </div>`;

                        for (const r of extraRolesList) {{
                            const rKey = String(r.id);
                            const curMin = weekReqs[sKey]?.extra?.[rKey]?.min ?? 0;
                            const curMax = weekReqs[sKey]?.extra?.[rKey]?.max ?? 0;
                            cellHtml += `
                                <div class="flex items-center justify-between gap-1 bg-indigo-50 px-1.5 py-0.5 rounded text-indigo-950">
                                    <span class="truncate max-w-[80px]" title="${{r.name}}">+ ${{r.name}}:</span>
                                    <div class="flex items-center gap-0.5">
                                        <input type="number" min="0" max="15" value="${{curMin}}" onchange="updateExtraReq(${{idx}}, ${{r.id}}, 'min', this.value)" class="border rounded w-9 text-center bg-white py-0.5">
                                        <span>-</span>
                                        <input type="number" min="0" max="15" value="${{curMax}}" onchange="updateExtraReq(${{idx}}, ${{r.id}}, 'max', this.value)" class="border rounded w-9 text-center bg-white py-0.5">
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

            function updateBaseReq(sIdx, category, field, val) {{
                const sKey = String(sIdx);
                const num = Math.max(0, parseInt(val) || 0);
                weekReqs[sKey][category][field] = num;
                if (field === 'min' && weekReqs[sKey][category].max < num) {{
                    weekReqs[sKey][category].max = num;
                    renderRequirementsTable();
                }}
            }}

            function updateExtraReq(sIdx, roleId, field, val) {{
                const sKey = String(sIdx);
                const rKey = String(roleId);
                const num = Math.max(0, parseInt(val) || 0);
                if (!weekReqs[sKey].extra) weekReqs[sKey].extra = {{}};
                if (!weekReqs[sKey].extra[rKey]) weekReqs[sKey].extra[rKey] = {{min: 0, max: 0}};
                weekReqs[sKey].extra[rKey][field] = num;
                if (field === 'min' && weekReqs[sKey].extra[rKey].max < num) {{
                    weekReqs[sKey].extra[rKey].max = num;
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

            async function addExtraRole() {{
                const name = document.getElementById("new_extra_role_name").value;
                if (!name.trim()) return alert("יש להזין שם תפקידן");
                const res = await fetch(`/api/extra-roles?key=${{accessKey}}`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{name}})
                }});
                const data = await res.json();
                if (res.ok) location.reload();
                else alert(data.detail || "שגיאה");
            }}

            async function deleteExtraRole(btn) {{
                const id = btn.getAttribute("data-id");
                const name = btn.getAttribute("data-name");
                if (!confirm("למחוק את התפקידן '" + name + "'?")) return;
                const res = await fetch(`/api/extra-roles/${{id}}?key=${{accessKey}}`, {{method: "DELETE"}});
                if (res.ok) location.reload();
            }}

            async function addEmp() {{
                const name = document.getElementById("new_name").value;
                const is_manager = parseInt(document.getElementById("new_mgr").value);
                const extra_role_ids = Array.from(document.querySelectorAll(".new-extra-cb:checked")).map(cb => parseInt(cb.value));
                const min_shifts = parseInt(document.getElementById("new_min").value);
                const max_shifts = parseInt(document.getElementById("new_max").value);
                const is_shomer_shabbat = document.getElementById("new_shabbat").checked ? 1 : 0;
                if (!name.trim()) return alert("יש להזין שם");

                const res = await fetch(`/api/employees?key=${{accessKey}}`, {{
                    method: "POST",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{name, is_manager, extra_role_ids, min_shifts, max_shifts, is_shomer_shabbat}})
                }});
                if (res.ok) location.reload();
            }}

            async function saveEmp(id) {{
                const name = document.getElementById("name_" + id).value;
                const is_manager = parseInt(document.getElementById("mgr_" + id).value);
                const extra_role_ids = Array.from(document.querySelectorAll(".emp-extra-cb-" + id + ":checked")).map(cb => parseInt(cb.value));
                const min_shifts = parseInt(document.getElementById("min_" + id).value);
                const max_shifts = parseInt(document.getElementById("max_" + id).value);
                const is_shomer_shabbat = document.getElementById("shabbat_" + id).checked ? 1 : 0;
                const is_active = document.getElementById("active_" + id).checked ? 1 : 0;
                const discomfort_debt = parseInt(document.getElementById("debt_" + id).value);

                const res = await fetch(`/api/employees/${{id}}?key=${{accessKey}}`, {{
                    method: "PUT",
                    headers: {{"Content-Type": "application/json"}},
                    body: JSON.stringify({{name, is_manager, extra_role_ids, min_shifts, max_shifts, is_shomer_shabbat, is_active, discomfort_debt}})
                }});
                if (res.ok) showBanner("פרטי העובד עודכנו!");
            }}

            async function deleteEmp(btn) {{
                const id = btn.getAttribute("data-id");
                const name = btn.getAttribute("data-name");
                if (!confirm("למחוק לצמיתות את " + name + "? (אם מדובר בהפסקה זמנית, בטל את סימון 'פעיל' ולחץ שמור)")) return;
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
                            alert("הנתונים נטענו, אך השמות הבאים לא נמצאו: " + data.not_found.join(", "));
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

            function startAdminTour() {{
                const driver = window.driver.js.driver;
                const steps = [
                    {{
                        element: '#tourWeekNav',
                        popover: {{
                            title: '1. ניווט בין שבועות',
                            description: 'כאן בוחרים את השבוע שאותו רוצים לשבץ. המערכת זוכרת אוטומטית מי עבד במוצ״ש של השבוע הקודם כדי למנוע שיבוץ ברצף בראשון בוקר.'
                        }}
                    }},
                    {{
                        element: '#tourReqBtn',
                        popover: {{
                            title: '2. דרישות תקנים ותפקידנים',
                            description: 'לחיצה כאן פותחת את טבלת התקנים (מינימום-מקסימום אחמ״שים, סה״כ עובדים ותפקידנים נוספים כמו מוקדן/חונך) כולל כלי שכפול מהיר לכל השבוע.'
                        }}
                    }},
                    {{
                        element: '#tourAddEmpBar',
                        popover: {{
                            title: '3. הוספת עובדים והגדרות',
                            description: 'הוספת עובד חדש, בחירת דרגה (עובד/אחמ״ש), סימון תפקידנים נוספים, סימון 🕯️ שומר שבת (שנחסם אוטומטית בשישי-שבת ומקבל עדיפות למוצ״ש), וטווח משמרות שבועי.'
                        }}
                    }},
                    {{
                        element: '#tourEmpTable',
                        popover: {{
                            title: '4. ניהול הצוות וסטטוס הזנות',
                            description: 'כאן עורכים פרטים, רואים מי כבר הזין אילוצים (✅), ומקפיאים עובד בחופשה דרך עמודת "פעיל" בלי למחוק אותו. בסוף כל שינוי לוחצים "שמור".'
                        }}
                    }}
                ];

                if (document.getElementById('tourFirstSubmit')) {{
                    steps.push({{
                        element: '#tourFirstSubmit',
                        popover: {{
                            title: '5. הזנת אילוצי עובד',
                            description: 'לחיצה על "הזן" פותחת את הטופס האישי של העובד (אפשר גם לשלוח לו את הקישור של הדף הזה ישירות לוואטסאפ).'
                        }}
                    }});
                }}

                steps.push({{
                    element: '#tourBulkBtn',
                    popover: {{
                        title: '6. ייבוא מהיר מ-JSON',
                        description: 'אם קיבלת את האילוצים מרוכזים או דרך סוכן AI, אפשר להדביק כאן את ה-JSON ולטעון את כולם בבת אחת.'
                    }}
                }});

                steps.push({{
                    element: '#tourSolveBtn',
                    popover: {{
                        title: '7. הרצת השיבוץ האוטומטי',
                        description: 'המנוע מחשב תוך שניות את הסידור האופטימלי לפי כל האילוצים, מציג התראות אם חסר כוח אדם, ומעדכן את מאזן הצדק ההיסטורי.'
                    }}
                }});

                if (document.getElementById('tourScheduleBox')) {{
                    steps.push({{
                        element: '#tourScheduleBox',
                        popover: {{
                            title: '8. סידור העבודה המוכן',
                            description: 'כאן מוצג הסידור הסופי, כמות המשמרות של כל עובד, וסימון ⚠️ אם מישהו שובץ למשמרת שסימן "מעדיף שלא".'
                        }}
                    }});
                }}

                const tour = driver({{
                    showProgress: true,
                    nextBtnText: 'הבא ◀',
                    prevBtnText: '▶ הקודם',
                    doneBtnText: 'סיום הסיור',
                    steps: steps
                }});
                tour.drive();
            }}

            renderRequirementsTable();

            // הפעלה אוטומטית בביקור הראשון בדפדפן
            if (!localStorage.getItem('meshabetzet_admin_tour_done')) {{
                localStorage.setItem('meshabetzet_admin_tour_done', '1');
                setTimeout(startAdminTour, 600);
            }}
        </script>
    </body>
    </html>
    """