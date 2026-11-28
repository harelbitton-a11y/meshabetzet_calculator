# מחשבון משבצת (Meshabetzet Calculator)

An automated weekly shift-scheduling engine and web management portal built with **FastAPI**, **Google OR-Tools (CP-SAT)**, and **SQLite**. Designed to generate fair, constraint-compliant weekly schedules across 21 shifts (7 days × 3 shifts/day) while balancing staffing ranges, dynamic roles, Shabbat observance rules, employee preferences, and historical discomfort equity.

---

## Key Features

* **Constraint Programming Optimization (CP-SAT):** Formulates the weekly roster as a $21 \times N$ binary decision matrix solved via Google OR-Tools with Constraint Propagation and Conflict-Driven Clause Learning (CDCL).
* **Dynamic Roles & Staffing Ranges (`min` – `max`):** Define custom operational roles (e.g., Shift Manager, Regular Employee, Dispatcher) and configure per-shift minimum and maximum staffing bounds, complete with a bulk-copy tool to replicate shift templates across weekdays, weekends, or the full week.
* **Shabbat Observance & Motzei Shabbat Priority:** Automatically enforces hard blocks from Friday afternoon through Saturday evening (shifts 16–19) for Shabbat-observant staff, while prioritizing them for Saturday night (Motzei Shabbat, shift 20) and using non-observant staff only to fill remaining gaps.
* **Individual Weekly Quotas & Rest Rules:** Enforces mandatory rest periods between consecutive shifts (including cross-week continuity from Saturday night to Sunday morning) alongside per-employee weekly minimum and maximum shift targets.
* **Historical Discomfort Equity:** Tracks cumulative "discomfort debt" when employees are assigned to shifts marked as *"prefer not to work"* (`2`), dynamically increasing their protection weight in future weeks.
* **Graceful Shortage Handling (Slack Variables):** Prevents solver infeasibility during understaffed weeks by introducing high-penalty slack variables that produce partial schedules with explicit human-readable shortage warnings.
* **Mobile-First Employee Portal & Admin Dashboard:** Tokenized mobile links for individual availability submission, JSON bulk import for AI-agent integration, and full CRUD management for staff, roles, and shift requirements.

---

## Architecture & Tech Stack

| Component | Technology | Role |
| :--- | :--- | :--- |
| **Backend & API** | Python 3, FastAPI, Uvicorn | REST endpoints, access-key authentication, server-rendered UI |
| **Optimization Engine** | Google OR-Tools (`cp_model`), NumPy | Binary integer constraint programming & multi-objective optimization |
| **Database** | SQLite (`shifts.db`) | Persistence for employees, dynamic roles, shift requirement matrices, submissions, and published schedules |
| **Frontend** | HTML5, Tailwind CSS, Vanilla JS | Responsive RTL Hebrew admin dashboard and mobile employee submission grid |

---

## Project Structure

```text
meshabetzet_calculator/
├── main.py            # FastAPI routes, authentication, admin & employee HTML/JS views
├── solver.py          # Google OR-Tools CP-SAT mathematical model & objective function
├── database.py        # SQLite schema initialization, migrations, and default seed data
├── requirements.txt   # Python dependencies
└── shifts.db          # Auto-generated SQLite database (ignored in Git)
