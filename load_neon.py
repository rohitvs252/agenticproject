"""Create the university tables in a PostgreSQL database (e.g. Neon) and fill them with fake data.

Setup:
    pip install faker "psycopg[binary]" python-dotenv
    # .env must contain:  DATABASE_URL=postgresql://user:pass@host/dbname?sslmode=require

Run:
    python load_neon.py                  # refuses to run if the tables already exist
    python load_neon.py --reset          # DROPS the 13 university tables first, then reloads
    python load_neon.py --students 3000  # smaller dataset
"""
import argparse
import os
import random
import sys
from datetime import date, timedelta

import psycopg
from dotenv import find_dotenv, load_dotenv
from faker import Faker

TABLE_ORDER = ["departments", "instructors", "courses", "prerequisites", "classrooms", "time_slots",
               "terms", "sections", "students", "enrollments", "payments", "clubs", "club_memberships"]

SCHEMA = """
CREATE TABLE departments (
    dept_id     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    code        TEXT NOT NULL UNIQUE,
    building    TEXT NOT NULL,
    budget      INTEGER NOT NULL
);
CREATE TABLE instructors (
    instructor_id INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE,
    dept_id       INTEGER NOT NULL REFERENCES departments(dept_id),
    salary        INTEGER NOT NULL,
    hire_date     DATE NOT NULL
);
CREATE TABLE courses (
    course_id   INTEGER PRIMARY KEY,
    code        TEXT NOT NULL UNIQUE,
    title       TEXT NOT NULL,
    dept_id     INTEGER NOT NULL REFERENCES departments(dept_id),
    credits     INTEGER NOT NULL,
    level       INTEGER NOT NULL
);
CREATE TABLE prerequisites (
    course_id  INTEGER NOT NULL REFERENCES courses(course_id),
    prereq_id  INTEGER NOT NULL REFERENCES courses(course_id),
    PRIMARY KEY (course_id, prereq_id)
);
CREATE TABLE classrooms (
    classroom_id INTEGER PRIMARY KEY,
    building     TEXT NOT NULL,
    room_number  TEXT NOT NULL,
    capacity     INTEGER NOT NULL
);
CREATE TABLE time_slots (
    time_slot_id INTEGER PRIMARY KEY,
    days         TEXT NOT NULL,
    start_time   TIME NOT NULL,
    end_time     TIME NOT NULL
);
CREATE TABLE terms (
    term_id    INTEGER PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    season     TEXT NOT NULL,
    year       INTEGER NOT NULL,
    start_date DATE NOT NULL,
    end_date   DATE NOT NULL
);
CREATE TABLE sections (
    section_id    INTEGER PRIMARY KEY,
    course_id     INTEGER NOT NULL REFERENCES courses(course_id),
    term_id       INTEGER NOT NULL REFERENCES terms(term_id),
    instructor_id INTEGER NOT NULL REFERENCES instructors(instructor_id),
    classroom_id  INTEGER NOT NULL REFERENCES classrooms(classroom_id),
    time_slot_id  INTEGER NOT NULL REFERENCES time_slots(time_slot_id),
    capacity      INTEGER NOT NULL
);
CREATE TABLE students (
    student_id      INTEGER PRIMARY KEY,
    name            TEXT NOT NULL,
    email           TEXT NOT NULL UNIQUE,
    phone           TEXT,
    date_of_birth   DATE NOT NULL,
    dept_id         INTEGER NOT NULL REFERENCES departments(dept_id),
    declared_major  TEXT,               -- free text, intentionally messy
    enroll_year     INTEGER NOT NULL,
    advisor_id      INTEGER REFERENCES instructors(instructor_id)
);
CREATE TABLE enrollments (
    enrollment_id INTEGER PRIMARY KEY,
    student_id    INTEGER NOT NULL REFERENCES students(student_id),
    section_id    INTEGER NOT NULL REFERENCES sections(section_id),
    grade         TEXT,                 -- NULL while the term is in progress
    status        TEXT NOT NULL,        -- enrolled / completed / withdrawn
    UNIQUE (student_id, section_id)
);
CREATE TABLE payments (
    payment_id INTEGER PRIMARY KEY,
    student_id INTEGER NOT NULL REFERENCES students(student_id),
    term_id    INTEGER NOT NULL REFERENCES terms(term_id),
    amount     INTEGER NOT NULL,
    paid_date  DATE,
    method     TEXT,
    status     TEXT NOT NULL            -- paid / pending
);
CREATE TABLE clubs (
    club_id  INTEGER PRIMARY KEY,
    name     TEXT NOT NULL UNIQUE,
    dept_id  INTEGER REFERENCES departments(dept_id)
);
CREATE TABLE club_memberships (
    student_id  INTEGER NOT NULL REFERENCES students(student_id),
    club_id     INTEGER NOT NULL REFERENCES clubs(club_id),
    joined_year INTEGER NOT NULL,
    role        TEXT NOT NULL,
    PRIMARY KEY (student_id, club_id)
);
CREATE INDEX idx_enroll_student ON enrollments(student_id);
CREATE INDEX idx_enroll_section ON enrollments(section_id);
CREATE INDEX idx_sections_term  ON sections(term_id);
CREATE INDEX idx_students_dept  ON students(dept_id);
"""

DEPTS = [
    ("Computer Science", "CS", "Turing Hall", ["Programming", "Algorithms", "Databases", "Operating Systems", "Machine Learning"]),
    ("Mathematics", "MATH", "Euler Hall", ["Calculus", "Linear Algebra", "Statistics", "Discrete Math", "Topology"]),
    ("Physics", "PHYS", "Newton Hall", ["Mechanics", "Electromagnetism", "Optics", "Thermodynamics", "Quantum Physics"]),
    ("Chemistry", "CHEM", "Curie Hall", ["General Chemistry", "Organic Chemistry", "Biochemistry", "Analytical Chemistry", "Physical Chemistry"]),
    ("Biology", "BIO", "Darwin Hall", ["Cell Biology", "Genetics", "Ecology", "Microbiology", "Neuroscience"]),
    ("Economics", "ECON", "Smith Hall", ["Microeconomics", "Macroeconomics", "Econometrics", "Game Theory", "Labor Economics"]),
    ("Psychology", "PSYC", "Freud Hall", ["Cognition", "Development", "Social Psychology", "Abnormal Psychology", "Research Methods"]),
    ("History", "HIST", "Herodotus Hall", ["Ancient History", "Medieval Europe", "Modern Asia", "American History", "Historiography"]),
    ("English", "ENGL", "Austen Hall", ["Poetry", "The Novel", "Shakespeare", "Creative Writing", "Rhetoric"]),
    ("Mechanical Engineering", "ME", "Watt Hall", ["Statics", "Dynamics", "Fluid Mechanics", "Heat Transfer", "Machine Design"]),
    ("Electrical Engineering", "EE", "Tesla Hall", ["Circuits", "Signals", "Electronics", "Control Systems", "Power Systems"]),
    ("Business Administration", "BUS", "Drucker Hall", ["Accounting", "Marketing", "Finance", "Operations", "Management"]),
]
LEVELS = [("Introduction to", 100), ("Intermediate", 200), ("Advanced", 300), ("Seminar in", 400)]
GRADES = ["A", "A-", "B+", "B", "B-", "C+", "C", "D", "F"]
GRADE_WEIGHTS = [18, 14, 16, 18, 12, 8, 7, 4, 3]
CLUBS = ["Robotics Club", "Chess Club", "Debate Society", "Film Society", "Hiking Club",
         "Entrepreneurship Club", "Data Science Club", "Drama Club", "Cricket Club",
         "Photography Club", "Music Ensemble", "Volunteer Corps", "Astronomy Club", "Model UN"]
TIME_SLOTS = [
    ("MWF", "09:00", "09:50"), ("MWF", "10:00", "10:50"), ("MWF", "11:00", "11:50"),
    ("MWF", "13:00", "13:50"), ("TR", "09:30", "10:45"), ("TR", "11:00", "12:15"),
    ("TR", "13:00", "14:15"), ("TR", "14:30", "15:45"), ("W", "17:00", "19:30"),
]


def messy_major(rng, name, code):
    """Return the department name, usually clean but sometimes inconsistent."""
    if rng.random() < 0.80:
        return name
    return rng.choice([code, name.lower(), name.upper(), name.replace("Science", "Sci"), " " + name])


def generate(n_students, n_instructors, seed):
    """Build every table's rows in memory. Returns {table_name: [row tuples]}."""
    rng = random.Random(seed)
    Faker.seed(seed)
    fake = Faker()
    T = {}

    T["departments"] = [(i + 1, n, c, b, rng.randint(2, 12) * 1_000_000) for i, (n, c, b, _) in enumerate(DEPTS)]
    dept_name = {r[0]: r[1] for r in T["departments"]}
    dept_code = {r[0]: r[2] for r in T["departments"]}
    dept_ids = list(dept_name)

    instr_by_dept = {d: [] for d in dept_ids}
    T["instructors"] = []
    for i in range(1, n_instructors + 1):
        d = dept_ids[(i - 1) % len(dept_ids)] if i <= len(dept_ids) else rng.choice(dept_ids)  # every dept gets one
        name = fake.name()
        email = f"{name.lower().replace(' ', '.')}{i}@university.edu"
        hire = fake.date_between(start_date=date(1995, 1, 1), end_date=date(2025, 8, 1))
        T["instructors"].append((i, name, email, d, rng.randint(70, 190) * 1000, hire))
        instr_by_dept[d].append(i)

    T["courses"], T["prerequisites"] = [], []
    course_dept, course_idx = {}, {}
    cid = 0
    for d, (_, code, _, topics) in zip(dept_ids, DEPTS):
        for ti, topic in enumerate(topics):
            for lvl_name, lvl in LEVELS:
                cid += 1
                T["courses"].append((cid, f"{code}{lvl + ti + 1}", f"{lvl_name} {topic}", d, rng.choice([3, 3, 4]), lvl))
                course_dept[cid] = d
                course_idx[(d, ti, lvl)] = cid
    for (d, ti, lvl), c in course_idx.items():
        if lvl > 100:
            T["prerequisites"].append((c, course_idx[(d, ti, lvl - 100)]))

    buildings = [b for _, _, b, _ in DEPTS][:8]
    T["classrooms"] = [(i + 1, rng.choice(buildings), str(rng.randint(1, 4) * 100 + rng.randint(1, 30)),
                        rng.choice([30, 40, 60, 80, 120])) for i in range(45)]
    T["time_slots"] = [(i + 1, *t) for i, t in enumerate(TIME_SLOTS)]

    T["terms"], term_year = [], {}
    tid = 0
    for year in range(2023, 2027):
        for season, (sm, sd, em, ed) in (("Spring", (1, 16, 5, 12)), ("Fall", (8, 28, 12, 15))):
            tid += 1
            T["terms"].append((tid, f"{season} {year}", season, year, date(year, sm, sd), date(year, em, ed)))
            term_year[tid] = year
    current_term = tid  # Fall 2026 is in progress

    T["sections"], by_term, by_term_dept = [], {}, {}
    sid = 0
    for t in term_year:
        by_term[t] = []
        for c, d in course_dept.items():
            if rng.random() < 0.55:
                sid += 1
                T["sections"].append((sid, c, t, rng.choice(instr_by_dept[d]), rng.randint(1, len(T["classrooms"])),
                                      rng.randint(1, len(TIME_SLOTS)), rng.choice([25, 30, 40, 60, 100])))
                by_term[t].append(sid)
                by_term_dept.setdefault((t, d), []).append(sid)

    T["students"], T["enrollments"], T["payments"] = [], [], []
    eid = pid = 0
    for s in range(1, n_students + 1):
        d = rng.choice(dept_ids)
        name = fake.name()
        email = f"{name.lower().replace(' ', '.')}{s}@student.university.edu"
        year = rng.randint(2022, 2026)
        T["students"].append((s, name, email, fake.numerify("###-###-####"),
                              fake.date_of_birth(minimum_age=18, maximum_age=26), d,
                              messy_major(rng, dept_name[d], dept_code[d]), year, rng.choice(instr_by_dept[d])))
        for t, ty in term_year.items():
            if not (year <= ty <= year + 3):
                continue
            n = rng.choice([4, 4, 5, 5, 6])
            own = by_term_dept.get((t, d), [])
            chosen = set(rng.sample(own, min(len(own), round(n * 0.6))))
            while len(chosen) < n:
                chosen.add(rng.choice(by_term[t]))
            for sec in sorted(chosen):
                eid += 1
                if t == current_term:
                    grade, status = None, "enrolled"
                elif rng.random() < 0.03:
                    grade, status = "W", "withdrawn"
                else:
                    grade, status = rng.choices(GRADES, GRADE_WEIGHTS)[0], "completed"
                T["enrollments"].append((eid, s, sec, grade, status))
            pid += 1
            pending = t == current_term and rng.random() < 0.25
            start = T["terms"][t - 1][4]
            T["payments"].append((pid, s, t, rng.randint(30, 90) * 100,
                                  None if pending else start + timedelta(days=rng.randint(-20, 25)),
                                  None if pending else rng.choice(["card", "bank transfer", "scholarship", "cash"]),
                                  "pending" if pending else "paid"))

    T["clubs"] = [(i + 1, n, rng.choice(dept_ids + [None])) for i, n in enumerate(CLUBS)]
    members = set()
    for row in T["students"]:
        if rng.random() < 0.35:
            for c in rng.sample(range(1, len(CLUBS) + 1), rng.choice([1, 2])):
                members.add((row[0], c))
    year_of = {r[0]: r[7] for r in T["students"]}
    T["club_memberships"] = [(s, c, min(2026, year_of[s] + rng.randint(0, 2)),
                              rng.choice(["member"] * 6 + ["officer", "president"])) for s, c in sorted(members)]
    return T


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--students", type=int, default=3500)
    ap.add_argument("--instructors", type=int, default=300)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--reset", action="store_true", help="drop the 13 university tables first")
    args = ap.parse_args()

    load_dotenv(find_dotenv(usecwd=True))
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set. Put it in your .env file.")

    print("Generating data in memory...")
    data = generate(args.students, args.instructors, args.seed)

    with psycopg.connect(url, connect_timeout=30) as conn:
        with conn.cursor() as cur:
            existing = [r[0] for r in cur.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema = 'public' AND table_name = ANY(%s)", (TABLE_ORDER,)).fetchall()]
            if existing and not args.reset:
                sys.exit(f"These tables already exist: {existing}\nNothing was changed. "
                         "Use --reset only if you are sure you want to drop and recreate them.")
            if existing:
                print("Dropping existing university tables...")
                cur.execute("DROP TABLE IF EXISTS " + ", ".join(TABLE_ORDER) + " CASCADE")

            print("Creating tables...")
            cur.execute(SCHEMA)

            total = 0
            for tbl in TABLE_ORDER:
                rows = data[tbl]
                with cur.copy(f"COPY {tbl} FROM STDIN") as copy:
                    for row in rows:
                        copy.write_row(row)
                total += len(rows)
                print(f"  {tbl:18s} {len(rows):>8,}")
            print(f"  {'TOTAL':18s} {total:>8,}")
        conn.commit()
    print("Done.")


if __name__ == "__main__":
    main()