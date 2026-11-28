import numpy as np
from ortools.sat.python import cp_model

def solve_weekly_schedule(
    cost_matrix: np.ndarray,        # 21xN: 0=לא יכול, 1=רוצה, 2=מעדיף שלא
    role_ids: np.ndarray,           # וקטור באורך N: מזהה התפקיד של כל עובד
    roles_map: dict,                # מילון {role_id: role_name}
    shift_reqs: dict,               # מילון {str(s): {str(role_id): {"min": int, "max": int}}}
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
    # חוק מנוחה ממוצ"ש של שבוע קודם לראשון בוקר
    effective_cost[0, prev_last_shift == 1] = 0

    # חוק שומרי שבת: חסימה קשיחה משישי צהריים (16) ועד מוצ"ש (19)
    shabbat_blocked_shifts = [16, 17, 18, 19]
    for e in range(num_emps):
        if is_shomer_shabbat[e] == 1:
            for s in shabbat_blocked_shifts:
                if s < num_shifts:
                    effective_cost[s, e] = 0

    X = {}
    for s in range(num_shifts):
        for e in range(num_emps):
            if effective_cost[s, e] == 0:
                X[(s, e)] = 0
            else:
                X[(s, e)] = model.NewBoolVar(f"x_{s}_{e}")

    # אילוצי מינימום ומקסימום לכל תפקיד בכל משמרת (עם Slack לגיבוי)
    missing_role_vars = {}
    shortage_penalties = []

    for s in range(num_shifts):
        s_reqs = shift_reqs.get(str(s), {})
        for r_id, r_name in roles_map.items():
            bounds = s_reqs.get(str(r_id), {"min": 0, "max": 0})
            req_min = int(bounds.get("min", 0))
            req_max = max(req_min, int(bounds.get("max", req_min)))

            emps_in_role = np.where(role_ids == r_id)[0]
            role_sum = sum(X[(s, e)] for e in emps_in_role) if len(emps_in_role) > 0 else 0

            # תקרת מקסימום קשיחה
            model.Add(role_sum <= req_max)

            # רצפת מינימום עם משתנה גיבוי למניעת קריסה במקרה חוסר כ"א
            if req_min > 0:
                gap = model.NewIntVar(0, req_min, f"gap_s{s}_r{r_id}")
                model.Add(role_sum + gap >= req_min)
                missing_role_vars[(s, r_id)] = gap
                shortage_penalties.append(gap * 100000)

    # איסור משמרות רצופות
    for s in range(num_shifts - 1):
        for e in range(num_emps):
            if not (isinstance(X[(s, e)], int) or isinstance(X[(s + 1, e)], int)):
                model.Add(X[(s, e)] + X[(s + 1, e)] <= 1)

    # מכסות מינימום ומקסימום שבועיות לעובד (רכות עם קנס כדי לא לחסום שיבוץ חלקי)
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

        for (s, r_id), gap_var in missing_role_vars.items():
            g_val = solver.Value(gap_var)
            if g_val > 0:
                day_str = f"{days[s // 3]} {shifts_names[s % 3]}"
                r_name = roles_map.get(r_id, "תפקיד")
                warnings.append(f"חסר {g_val} {r_name} ב{day_str}")

        for e in range(num_emps):
            cnt = int(np.sum(schedule[:, e]))
            if cnt < int(min_shifts[e]):
                warnings.append(f"עובד #{e+1} קיבל {cnt} משמרות (מתחת למינימום {min_shifts[e]})")

        new_discomfort = np.sum((schedule == 1) & (effective_cost == 2), axis=0)
        updated_debt = np.maximum(0, discomfort_debt - 1) + new_discomfort

        return schedule, updated_debt, warnings

    return None, discomfort_debt, []