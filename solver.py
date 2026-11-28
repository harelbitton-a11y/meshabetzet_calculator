import numpy as np
from ortools.sat.python import cp_model

def solve_weekly_schedule(
    cost_matrix: np.ndarray,      # 21xN: 0=לא יכול, 1=רוצה, 2=מעדיף שלא
    is_manager: np.ndarray,       # וקטור באורך N: 1=אחמ"ש, 0=עובד
    prev_last_shift: np.ndarray,  # וקטור באורך N: שיבוץ משמרת 21 משבוע שעבר
    max_shifts: np.ndarray,       # וקטור באורך N: מכסת משמרות שבועית
    discomfort_debt: np.ndarray,  # וקטור באורך N: חוב אי-נוחות צבור
    days_labels: list = None,     # שמות הימים עם תאריכים מדויקים
    g_managers: int = 1,          # מינימום אחמ"שים במשמרת
    f_workers: int = 1            # כמות עובדים רגילים נוספת במשמרת
):
    num_shifts, num_emps = cost_matrix.shape
    model = cp_model.CpModel()

    g_req = np.full(num_shifts, g_managers) if np.isscalar(g_managers) else g_managers
    f_req = np.full(num_shifts, f_workers) if np.isscalar(f_workers) else f_workers

    effective_cost = cost_matrix.copy()
    effective_cost[0, prev_last_shift == 1] = 0

    X = {}
    for s in range(num_shifts):
        for e in range(num_emps):
            if effective_cost[s, e] == 0:
                X[(s, e)] = 0
            else:
                X[(s, e)] = model.NewBoolVar(f"x_{s}_{e}")

    # משתני גיבוי (Slack) למקרה שאין מספיק כוח אדם
    managers_idx = np.where(is_manager == 1)[0]
    missing_mgr_vars = []
    missing_wrk_vars = []
    shortage_penalties = []

    for s in range(num_shifts):
        req_g = int(g_req[s])
        req_total = int(g_req[s] + f_req[s])

        m_gap = model.NewIntVar(0, req_g, f"missing_mgr_{s}")
        w_gap = model.NewIntVar(0, req_total, f"missing_total_{s}")

        model.Add(sum(X[(s, e)] for e in managers_idx) + m_gap >= req_g)
        model.Add(sum(X[(s, e)] for e in range(num_emps)) + w_gap == req_total)

        missing_mgr_vars.append(m_gap)
        missing_wrk_vars.append(w_gap)
        shortage_penalties.append(m_gap * 10000 + w_gap * 10000)

    # איסור משמרות רצופות
    for s in range(num_shifts - 1):
        for e in range(num_emps):
            if not (isinstance(X[(s, e)], int) or isinstance(X[(s + 1, e)], int)):
                model.Add(X[(s, e)] + X[(s + 1, e)] <= 1)

    # מזעור חריגה ממכסת המשמרות השבועית
    overtime_penalties = []
    for e in range(num_emps):
        emp_total = sum(X[(s, e)] for s in range(num_shifts))
        overtime = model.NewIntVar(0, num_shifts, f"ot_{e}")
        model.Add(overtime >= emp_total - int(max_shifts[e]))
        overtime_penalties.append(overtime * 100)

    # מזעור שיבוץ למשמרות "מעדיף שלא" משוקלל בחוב היסטורי
    discomfort_penalties = []
    for s in range(num_shifts):
        for e in range(num_emps):
            if effective_cost[s, e] == 2:
                weight = 10 * (1 + int(discomfort_debt[e]))
                discomfort_penalties.append(X[(s, e)] * weight)

    model.Minimize(sum(shortage_penalties) + sum(overtime_penalties) + sum(discomfort_penalties))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 10.0
    status = solver.Solve(model)

    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        schedule = np.zeros((num_shifts, num_emps), dtype=int)
        for s in range(num_shifts):
            for e in range(num_emps):
                schedule[s, e] = X[(s, e)] if isinstance(X[(s, e)], int) else solver.Value(X[(s, e)])

        warnings = []
        default_days = ["ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת"]
        days = days_labels if days_labels else default_days
        shifts_names = ["בוקר", "צהריים", "לילה"]
        for s in range(num_shifts):
            mg = solver.Value(missing_mgr_vars[s])
            wg = solver.Value(missing_wrk_vars[s])
            if mg > 0 or wg > 0:
                day_str = f"{days[s // 3]} {shifts_names[s % 3]}"
                if mg > 0:
                    warnings.append(f"חסר אחמ\"ש ב{day_str}")
                elif wg > 0:
                    warnings.append(f"חסר עובד ב{day_str}")

        new_discomfort = np.sum((schedule == 1) & (effective_cost == 2), axis=0)
        updated_debt = np.maximum(0, discomfort_debt - 1) + new_discomfort

        return schedule, updated_debt, warnings

    return None, discomfort_debt, []