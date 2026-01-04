import io
import base64
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

from flask import Flask, render_template, request, redirect, session
import sqlite3
from flask_bcrypt import Bcrypt

app = Flask(__name__)
app.secret_key = "secretkey"
bcrypt = Bcrypt(app)

# ---------- Database Helper ----------
def get_db():
    conn = sqlite3.connect("student_tracker.db")
    conn.row_factory = sqlite3.Row  # enables dict-like access
    return conn

# ---------- Initialize DB (run automatically if empty) ----------
def init_db():
    conn = get_db()
    cursor = conn.cursor()

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('student','teacher'))
    )
    """)

    cursor.execute("""
    CREATE TABLE IF NOT EXISTS grades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL,
        subject TEXT NOT NULL,
        grade INTEGER NOT NULL,
        feedback TEXT,
        FOREIGN KEY(student_id) REFERENCES users(id)
    )
    """)

    conn.commit()
    conn.close()

# ---------- Routes ----------
@app.route("/")
def home():
    return redirect("/login")

@app.route("/signup", methods=["GET", "POST"])
def signup():
    if request.method == "POST":
        username = request.form["username"]
        email = request.form["email"]
        password = request.form["password"]
        role = request.form.get("role", "student")  # get selected role, default to student

        try:
            hashed_pw = bcrypt.generate_password_hash(password).decode("utf-8")

            conn = get_db()
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO users (username, email, password, role) VALUES (?, ?, ?, ?)",
                (username, email, hashed_pw, role)  # save the selected role
            )
            conn.commit()
            conn.close()
            return redirect("/login")
        except Exception as e:
            print(f"[ERROR] Signup failed: {e}")
            return render_template("signup.html", error="Signup failed, check logs")

    return render_template("signup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"]
        password = request.form["password"]

        try:
            conn = get_db()
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM users WHERE email = ?", (email,))
            user = cursor.fetchone()
            conn.close()

            if user and bcrypt.check_password_hash(user["password"], password):
                session["user_id"] = user["id"]
                session["role"] = user["role"]
                return redirect("/dashboard")
            else:
                return render_template("login.html", error="Invalid email or password")
        except Exception as e:
            print(f"[ERROR] Login failed: {e}")
            return render_template("login.html", error="Something went wrong")

    return render_template("login.html")

@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect("/login")
    return render_template("dashboard.html", role=session["role"])


@app.route("/grades", methods=["GET", "POST"])
def grades():
    if "user_id" not in session:
        return redirect("/login")

    conn = get_db()
    cursor = conn.cursor()

    if session["role"] == "teacher":
        if request.method == "POST":
            student_id = request.form["student_id"]
            subject = request.form["subject"]
            grade = request.form["grade"]
            feedback = request.form["feedback"]

            cursor.execute(
                "INSERT INTO grades(student_id, subject, grade, feedback) VALUES (?, ?, ?, ?)",
                (student_id, subject, grade, feedback)
            )
            conn.commit()

        cursor.execute("SELECT * FROM users WHERE role = 'student'")
        students = cursor.fetchall()
        conn.close()
        return render_template("grades.html", role="teacher", students=students)

    else:  # student
        # Only fetch grades for the logged-in student
        cursor.execute(
            "SELECT subject, grade, feedback FROM grades WHERE student_id = ?",
            (session["user_id"],)
        )
        grades = cursor.fetchall()
        conn.close()
        return render_template("grades.html", role="student", grades=grades)

@app.route("/chart-matplotlib", methods=["GET", "POST"])
def chart_matplotlib():
    if "user_id" not in session:
        return redirect("/login")

    conn = get_db()
    import matplotlib.pyplot as plt
    import pandas as pd
    import io, base64

    chart_url = None
    title = ""

    # ---------- STUDENT VIEW ----------
    if session["role"] == "student":
        df = pd.read_sql(
            "SELECT subject, grade FROM grades WHERE student_id = ?",
            conn,
            params=[session["user_id"]]
        )
        title = "My Progress"

    # ---------- TEACHER VIEW ----------
    elif session["role"] == "teacher":
        # Get list of all students for dropdown
        students = pd.read_sql("SELECT id, username FROM users WHERE role='student'", conn)
        df = pd.DataFrame()
        selected_student = None

        # If teacher selected a student
        if request.method == "POST":
            selected_student = request.form.get("student_id")
            if selected_student:
                selected_student = int(selected_student)
                df = pd.read_sql(
                    "SELECT subject, grade FROM grades WHERE student_id = ?",
                    conn,
                    params=[selected_student]
                )
                # Set title to the selected student
                student_name = students.loc[students['id'] == selected_student, 'username'].values[0]
                title = f"{student_name}'s Progress"

    else:
        conn.close()
        return redirect("/login")

    conn.close()

    # ---------- HANDLE EMPTY DATA ----------
    if not df.empty:
        df['grade'] = pd.to_numeric(df['grade'], errors='coerce')
        df = df.dropna(subset=['grade'])

        if not df.empty:
            fig, ax = plt.subplots(figsize=(6,4))
            df.plot(kind="bar", x="subject", y="grade", legend=False, ax=ax, color="skyblue")
            ax.set_ylabel("Grade")
            ax.set_title(title)
            plt.tight_layout()

            img = io.BytesIO()
            plt.savefig(img, format="png")
            img.seek(0)
            chart_url = base64.b64encode(img.getvalue()).decode()
            plt.close(fig)

    # ---------- RENDER TEMPLATES ----------
    if session["role"] == "teacher":
        return render_template(
            "chart_teacher.html",
            students=students,
            chart_url=chart_url,
            selected_student=selected_student
        )
    else:
        return render_template("chart_matplotlib.html", chart_url=chart_url)

@app.route("/all-grades")
def all_grades():
    if "user_id" not in session or session["role"] != "teacher":
        return redirect("/login")

    conn = get_db()
    import pandas as pd

    # Fetch all grades with student names
    df = pd.read_sql("""
        SELECT g.id, u.username AS student, g.subject, g.grade, g.feedback
        FROM grades g
        JOIN users u ON g.student_id = u.id
    """, conn)

    if df.empty:
        pivot_table = None
        subjects = []
    else:
        # Pivot table: rows = students, columns = subjects
        pivot_table = df.pivot_table(
            index="student", 
            columns="subject", 
            values="grade", 
            aggfunc="last"  # use last entry for reevaluations
        ).reset_index()

        # Fill missing grades with blank
        pivot_table = pivot_table.fillna("")

        # Extract subjects (sorted)
        subjects = sorted(df['subject'].unique())

        # Convert to dict for Jinja2
        pivot_table = pivot_table.to_dict(orient="records")

    return render_template(
        "all_grades.html", 
        pivot_table=pivot_table, 
        subjects=subjects
    )

@app.route("/delete-student/<student>", methods=["POST"])
def delete_student(student):
    if "user_id" not in session or session["role"] != "teacher":
        return redirect("/login")

    conn = get_db()
    cursor = conn.cursor()
    # Delete all grades for the student
    cursor.execute("DELETE FROM grades WHERE student_id = (SELECT id FROM users WHERE username = ?)", (student,))
    # Optionally, delete the student account as well
    # cursor.execute("DELETE FROM users WHERE username = ?", (student,))
    conn.commit()
    conn.close()
    return redirect("/all-grades")


@app.route("/logout")
def logout():
    session.clear()  # remove all session data
    return redirect("/login")

# ---------- Run ----------
if __name__ == "__main__":
    init_db()
    app.run(debug=True)

