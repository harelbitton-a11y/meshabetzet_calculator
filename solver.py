import numpy as np
from ortools.sat.python import cp_model

def solve_weekly_schedule(
    cost_matrix: np.ndarray,        # 21xN: 0=לא יכול, 1=רוצה, 2=מעדיף שלא
    is_manager: np.ndarray,         # וקטור באורך N: 1=אחמ"ש, 0=עובד רגיל
    emp_extra_roles: list,          # רשימה באורך N של קבוצות מזהי תפקידנים נוספים לכל עובד
    extra_roles_map: dict,          # מילון {role_id: role_name}
    shift_reqs: dict,               # {str(s): {"managers": {min,max}, "total": {min,max}, "extra": {rid: {min,max}}}}
    prev_last_shift: np.ndarray,    # וקטור באורך N: שיבוץ מוצ"ש משבוע שעבר
    min_shifts: np.ndarray,         # וקטור באורך N: מינימום משמרות לעובד
    max_shifts: np.ndarray,         # וקטור באורך N: מקסימום משמרות לעובד
    is_shomer_shabbat: np.ndarray,  # וקטור באורך N: 1=שומר שבת, 0=לא
    discomfort_debt: np.ndarray,    # וקטור באורך N: חוב אי-נוחות צבור
    days_labels: list = None
):
    num_shifts, num_emps = cost_matrix.shape
    model = cp_model.CpModel()

    effective_cost = cost_matrix.copy()
    effective_cost[0, prev_last_shift == 1] = 0

    # חוק שומרי שבת: חסימה קשיחה משישי צהריים (16) ועד מוצ"ש (19)
    for e in range(num_emps):
        if is_shomer_shabbat[e] == 1:
            for s in (16, 17, 18, 19):
                if s < num_shifts:
                    effective_cost[s, e] = 0

    X = {}
    for s in range(num_shifts):
        for e in range(num_emps):
            if effective_cost[s, e] == 0:
                X[(s, e)] = 0
            else:
                X[(s, e)] = model.NewBoolVar(f"x_{s}_{e}")

    managers_idx = np.where(is_manager == 1)[0]
    missing_mgr_vars = {}
    missing_tot_vars = {}
    missing_ext_vars = {}
    shortage_penalties = []

    for s in range(num_shifts):
        s_reqs = shift_reqs.get(str(s), {})

        # 1. אילוץ אחמ"שים במשמרת
        m_bounds = s_reqs.get("managers", {"min": 1, "max": 1})
        m_min = int(m_bounds.get("min", 0))
        m_max = max(m_min, int(m_bounds.get("max", m_min)))
        mgr_sum = sum(X[(s, e)] for e in managers_idx) if len(managers_idx) > 0 else 0
        model.Add(mgr_sum <= m_max)
        if m_min > 0:
            m_gap = model.NewIntVar(0, m_min, f"gap_mgr_{s}")
            model.Add(mgr_sum + m_gap >= m_min)
            missing_mgr_vars[s] = m_gap
            shortage_penalties.append(m_gap * 100000)

        # 2. אילוץ סך העובדים במשמרת (אחמ"שים נספרים כחלק מסך העובדים)
        t_bounds = s_reqs.get("total", {"min": 2, "max": 2})
        t_min = int(t_bounds.get("min", 0))
        t_max = max(t_min, int(t_bounds.get("max", t_min)))
        tot_sum = sum(X[(s, e)] for e in range(num_emps))
        model.Add(tot_sum <= t_max)
        if t_min > 0:
            t_gap = model.NewIntVar(0, t_min, f"gap_tot_{s}")
            model.Add(tot_sum + t_gap >= t_min)
            missing_tot_vars[s] = t_gap
            shortage_penalties.append(t_gap * 100000)

        # 3. אילוצי תפקידנים נוספים
        ext_dict = s_reqs.get("extra", {})
        for r_id, r_name in extra_roles_map.items():
            e_bounds = ext_dict.get(str(r_id), {"min": 0, "max": 5})
            e_min = int(e_bounds.get("min", 0))
            e_max = max(e_min, int(e_bounds.get("max", 5)))

            emps_with_role = [e for e in range(num_emps) if r_id in emp_extra_roles[e]]
            ext_sum = sum(X[(s, e)] for e in emps_with_role) if len(emps_with_role) > 0 else 0

            # תקרת מקסימום נאכפת רק אם הוגדרה דרישה מפורשת לתפקידן (e_min > 0 או e_max > 0)
            if e_min > 0 or e_max > 0:
                model.Add(ext_sum <= e_max)

            if e_min > 0:
                e_gap = model.NewIntVar(0, e_min, f"gap_ext_s{s}_r{r_id}")
                model.Add(ext_sum + e_gap >= e_min)
                missing_ext_vars[(s, r_id)] = e_gap
                shortage_penalties.append(e_gap * 100000)

    # איסור משמרות רצופות
    for s in range(num_shifts - 1):
        for e in range(num_emps):
            if not (isinstance(X[(s, e)], int) or isinstance(X[(s + 1, e)], int)):
                model.Add(X[(s, e)] + X[(s + 1, e)] <= 1)

    # מכסות מינימום ומקסימום שבועיות לעובד
    quota_penalties = []
    for e in range(num_emps):
        emp_total = sum(X[(s, e)] for s in range(num_shifts))
        e_min = int(min_shifts[e])
        e_max = max(e_min, int(max_shifts[e]))

        under = model.NewIntVar(0, num_shifts, f"under_{e}")
        over = model.NewIntVar(0, num_shifts, f"over_{e}")
        model.Add(under >= e_min - emp_total)
        model.Add(over >= emp_total - e_max)

        quota_penalties.append(under * 500 + over * 1000)

    # חוק מוצ"ש (אינדקס 20): שומרי שבת קודמים, לא-שומרי-שבת משלימים חורים בלבד
    motzash_penalties = []
    if num_shifts > 20:
        for e in range(num_emps):
            if is_shomer_shabbat[e] == 0 and not isinstance(X[(20, e)], int):
                motzash_penalties.append(X[(20, e)] * 5000)

    # מזעור שיבוץ למשמרות "מעדיף שלא" משוקלל בחוב היסטורי
    discomfort_penalties = []
    for s in range(num_shifts):
        for e in range(num_emps):
            if effective_cost[s, e] == 2 and not isinstance(X[(s, e)], int):
                weight = 10 * (1 + int(discomfort_debt[e]))
                discomfort_penalties.append(X[(s, e)] * weight)

    model.Minimize(
        sum(shortage_penalties)
        + sum(quota_penalties)
        + sum(motzash_penalties)
        + sum(discomfort_penalties)
    )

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
            day_str = f"{days[s // 3]} {shifts_names[s % 3]}"
            if s in missing_mgr_vars and solver.Value(missing_mgr_vars[s]) > 0:
                warnings.append(f"חסר {solver.Value(missing_mgr_vars[s])} אחמ\"ש ב{day_str}")
            if s in missing_tot_vars and solver.Value(missing_tot_vars[s]) > 0:
                warnings.append(f"חסר {solver.Value(missing_tot_vars[s])} עובד (סה\"כ) ב{day_str}")

        for (s, r_id), gap_var in missing_ext_vars.items():
            g_val = solver.Value(gap_var)
            if g_val > 0:
                day_str = f"{days[s // 3]} {shifts_names[s % 3]}"
                r_name = extra_roles_map.get(r_id, "תפקידן")
                warnings.append(f"חסר {g_val} {r_name} ב{day_str}")

        for e in range(num_emps):
            cnt = int(np.sum(schedule[:, e]))
            if cnt < int(min_shifts[e]):
                warnings.append(f"עובד #{e+1} קיבל {cnt} משמרות (מתחת למינימום {min_shifts[e]})")

        new_discomfort = np.sum((schedule == 1) & (effective_cost == 2), axis=0)
        updated_debt = np.maximum(0, discomfort_debt - 1) + new_discomfort

        return schedule, updated_debt, warnings

    return None, discomfort_debt, []