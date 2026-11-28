# Meshabetzet Calculator (מחשבון משבצת) 📅⚡

An automated weekly shift scheduling web application built with **Python**, **FastAPI**, and **Google OR-Tools**. Designed to turn hours of manual shift-puzzle solving (21 shifts per week) into a one-click mathematical optimization problem.

---

## 💡 The Story & Problem

Managing a 24/7 or multi-shift operational schedule involves juggling dozens of moving parts: 21 weekly shifts, varying employee availability, strict mandatory rest constraints, and fair workload distribution. 

Originally conceptualized by modeling each shift as a binary vector across all employees, the project evolved from brute-force combinatorial thinking into a structured **Constraint Programming (CP-SAT)** model—allowing a solver to prune invalid schedules and find the optimal, fairest assignment in seconds.

---

## 🛠️ Tech Stack & Architecture

* **Optimization Engine:** [Google OR-Tools (CP-SAT Solver)](https://developers.google.com/optimization) – Models decision variables $x_{i,j} \in \{0, 1\}$ (employee $i$ assigned to shift $j$) subject to hard rest constraints and soft fairness/preference objectives.
* **Backend:** [FastAPI](https://fastapi.tiangolo.com/) & Uvicorn – Lightweight, high-performance REST API serving both the scheduling engine and the web interface.
* **Database:** SQLite – Zero-configuration persistent storage for employees, availability, and weekly constraints.
* **Security:** Environment-based access control (`ACCESS_KEY`) protecting administrative endpoints without exposing secrets in source control.
* **Deployment:** Hosted on a Linux VM (`e2-micro`) on **Google Cloud Platform (GCP)** managed as a persistent `systemd` background service.

---

## 📂 Project Structure

```text
meshabetzet_calculator/
├── main.py              # FastAPI routes, authentication middleware & web UI endpoints
├── solver.py            # Google OR-Tools CP-SAT mathematical model & constraints
├── database.py          # SQLite connection, schema initialization & CRUD helpers
└── requirements.txt     # Python dependencies (fastapi, ortools, uvicorn, pandas, etc.)
```

---

## 🚀 Local Setup & Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/harelbitton-a11y/meshabetzet_calculator.git
   cd meshabetzet_calculator
   ```

2. **Create and activate a virtual environment:**
   ```bash
   python3 -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

4. **Run the application with an access key:**
   ```bash
   ACCESS_KEY="your_secret_key_here" uvicorn main:app --host 0.0.0.0 --port 8080
   ```

5. **Open in browser:**
   Navigate to `http://localhost:8080/admin?key=your_secret_key_here`

---

## 📄 License

This project is open-source and available for educational and operational use. Feedback and contributions are always welcome!
