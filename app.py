import os
import json
import random
import string
from flask import Flask, request, jsonify, render_template, session
from flask_sqlalchemy import SQLAlchemy
from flask_cors import CORS
from flask_socketio import SocketIO, join_room, leave_room, emit
from groq import Groq
from dotenv import load_dotenv

load_dotenv()  # loads .env file automatically

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "quizgenie-secret-2024")
app.config["SQLALCHEMY_DATABASE_URI"] = os.environ.get("DATABASE_URL", "sqlite:///quizgenie.db")
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

CORS(app, supports_credentials=True)
db = SQLAlchemy(app)
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "")
groq_client = Groq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None

# ─────────────────────────────────────────────
# MODELS
# ─────────────────────────────────────────────
class Teacher(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(200), nullable=False)
    quizzes = db.relationship("Quiz", backref="teacher", lazy=True)

class Quiz(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    topic = db.Column(db.String(200), nullable=False)
    difficulty = db.Column(db.String(20), default="medium")
    teacher_id = db.Column(db.Integer, db.ForeignKey("teacher.id"), nullable=False)
    questions = db.Column(db.Text, nullable=False)
    join_code = db.Column(db.String(8), unique=True, nullable=True)
    is_live = db.Column(db.Boolean, default=False)
    current_question = db.Column(db.Integer, default=-1)  # -1 = waiting lobby

class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    quiz_id = db.Column(db.Integer, db.ForeignKey("quiz.id"), nullable=False)
    answers = db.Column(db.Text, default="{}")   # JSON {q_index: option_index}
    score = db.Column(db.Integer, default=0)
    joined_at = db.Column(db.DateTime, server_default=db.func.now())

# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def generate_join_code():
    while True:
        code = "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        if not Quiz.query.filter_by(join_code=code).first():
            return code

def teacher_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if "teacher_id" not in session:
            return jsonify({"error": "Unauthorized"}), 401
        return f(*args, **kwargs)
    return decorated

POINTS_PER_CORRECT = 10

# ─────────────────────────────────────────────
# PAGE ROUTES
# ─────────────────────────────────────────────
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/teacher")
def teacher_page():
    return render_template("teacher.html")

@app.route("/student")
def student_page():
    return render_template("student.html")

# ─────────────────────────────────────────────
# AUTH
# ─────────────────────────────────────────────
@app.route("/api/register", methods=["POST"])
def register():
    data = request.get_json()
    username = data.get("username", "").strip()
    password = data.get("password", "").strip()
    if not username or not password:
        return jsonify({"error": "Username and password required"}), 400
    if Teacher.query.filter_by(username=username).first():
        return jsonify({"error": "Username already taken"}), 409
    teacher = Teacher(username=username, password=password)
    db.session.add(teacher)
    db.session.commit()
    session["teacher_id"] = teacher.id
    session["teacher_name"] = teacher.username
    return jsonify({"message": "Registered successfully", "username": username})

@app.route("/api/login", methods=["POST"])
def login():
    data = request.get_json()
    username = data.get("username", "").strip()
    password = data.get("password", "").strip()
    teacher = Teacher.query.filter_by(username=username, password=password).first()
    if not teacher:
        return jsonify({"error": "Invalid credentials"}), 401
    session["teacher_id"] = teacher.id
    session["teacher_name"] = teacher.username
    return jsonify({"message": "Logged in", "username": username})

@app.route("/api/logout", methods=["POST"])
def logout():
    session.clear()
    return jsonify({"message": "Logged out"})

@app.route("/api/me")
def me():
    if "teacher_id" in session:
        return jsonify({"logged_in": True, "username": session.get("teacher_name")})
    return jsonify({"logged_in": False})

# ─────────────────────────────────────────────
# QUIZ GENERATION
# ─────────────────────────────────────────────
@app.route("/api/generate", methods=["POST"])
@teacher_required
def generate_quiz():
    if not groq_client:
        return jsonify({"error": "GROQ_API_KEY not set in .env file"}), 500

    data = request.get_json()
    topic = data.get("topic", "").strip()
    num_questions = min(int(data.get("num_questions", 5)), 15)
    difficulty = data.get("difficulty", "medium").lower()
    if difficulty not in ("easy", "medium", "hard"):
        difficulty = "medium"
    if not topic:
        return jsonify({"error": "Topic is required"}), 400

    difficulty_hints = {
        "easy": "Use simple language, basic concepts, suitable for beginners or young students.",
        "medium": "Use moderate complexity, mix of conceptual and factual questions.",
        "hard": "Use advanced concepts, nuanced distractors, require deep understanding.",
    }

    prompt = f"""Generate exactly {num_questions} multiple-choice quiz questions about "{topic}".
Difficulty level: {difficulty.upper()} — {difficulty_hints[difficulty]}

Return ONLY a valid JSON array in this exact format:
[
  {{
    "question": "Question text here?",
    "options": ["Option A", "Option B", "Option C", "Option D"],
    "correct": 0
  }}
]

Rules:
- "correct" is the 0-based index of the correct answer (0, 1, 2, or 3)
- All 4 options must be distinct and plausible
- Questions must match the {difficulty} difficulty level
- Return ONLY the JSON array, no markdown, no explanation"""

    GROQ_MODELS = [
        "llama-3.1-8b-instant",
        "llama3-8b-8192",
        "mixtral-8x7b-32768",
        "llama3-70b-8192",
    ]

    raw = None
    last_error = None
    for model_name in GROQ_MODELS:
        try:
            chat = groq_client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": "You are a quiz generator. Return ONLY valid JSON arrays. No markdown, no explanation."},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.7,
                max_tokens=2000,
            )
            raw = chat.choices[0].message.content.strip()
            break
        except Exception as e:
            last_error = str(e)
            continue

    if raw is None:
        return jsonify({"error": f"AI generation failed: {last_error}"}), 500

    try:
        if "```" in raw:
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        start = raw.find("[")
        end = raw.rfind("]") + 1
        if start != -1 and end > start:
            raw = raw[start:end]
        questions = json.loads(raw.strip())
        quiz_title = f"{topic} Quiz ({difficulty.capitalize()})"
        quiz = Quiz(
            title=quiz_title, topic=topic, difficulty=difficulty,
            teacher_id=session["teacher_id"],
            questions=json.dumps(questions),
            current_question=-1,
        )
        db.session.add(quiz)
        db.session.commit()
        return jsonify({"quiz_id": quiz.id, "title": quiz_title, "questions": questions, "difficulty": difficulty})
    except Exception as e:
        return jsonify({"error": f"Failed to parse AI response: {str(e)}"}), 500

# ─────────────────────────────────────────────
# QUIZ CRUD
# ─────────────────────────────────────────────
@app.route("/api/quizzes")
@teacher_required
def get_quizzes():
    quizzes = Quiz.query.filter_by(teacher_id=session["teacher_id"]).all()
    result = []
    for q in quizzes:
        questions = json.loads(q.questions)
        result.append({
            "id": q.id, "title": q.title, "topic": q.topic,
            "difficulty": q.difficulty,
            "num_questions": len(questions),
            "join_code": q.join_code, "is_live": q.is_live,
        })
    return jsonify(result)

@app.route("/api/quiz/<int:quiz_id>")
@teacher_required
def get_quiz(quiz_id):
    quiz = Quiz.query.filter_by(id=quiz_id, teacher_id=session["teacher_id"]).first_or_404()
    students = Student.query.filter_by(quiz_id=quiz_id).all()
    student_list = [{"id": s.id, "name": s.name, "score": s.score, "answers": json.loads(s.answers)} for s in students]
    return jsonify({
        "id": quiz.id, "title": quiz.title, "topic": quiz.topic,
        "difficulty": quiz.difficulty,
        "questions": json.loads(quiz.questions),
        "join_code": quiz.join_code, "is_live": quiz.is_live,
        "current_question": quiz.current_question,
        "students": student_list,
    })

@app.route("/api/quiz/<int:quiz_id>", methods=["DELETE"])
@teacher_required
def delete_quiz(quiz_id):
    quiz = Quiz.query.filter_by(id=quiz_id, teacher_id=session["teacher_id"]).first_or_404()
    Student.query.filter_by(quiz_id=quiz_id).delete()
    db.session.delete(quiz)
    db.session.commit()
    return jsonify({"message": "Deleted"})

# ─────────────────────────────────────────────
# LIVE SESSION
# ─────────────────────────────────────────────
@app.route("/api/session/start/<int:quiz_id>", methods=["POST"])
@teacher_required
def start_session(quiz_id):
    quiz = Quiz.query.filter_by(id=quiz_id, teacher_id=session["teacher_id"]).first_or_404()
    if not quiz.join_code:
        quiz.join_code = generate_join_code()
    quiz.is_live = True
    quiz.current_question = -1   # -1 = lobby, students wait
    # Clear old student records for fresh session
    Student.query.filter_by(quiz_id=quiz_id).delete()
    db.session.commit()
    socketio.emit("session_started", {"quiz_id": quiz.id}, room=quiz.join_code)
    return jsonify({"join_code": quiz.join_code})

@app.route("/api/session/stop/<int:quiz_id>", methods=["POST"])
@teacher_required
def stop_session(quiz_id):
    quiz = Quiz.query.filter_by(id=quiz_id, teacher_id=session["teacher_id"]).first_or_404()
    quiz.is_live = False
    db.session.commit()
    # Send final leaderboard
    students = Student.query.filter_by(quiz_id=quiz_id).order_by(Student.score.desc()).all()
    leaderboard = [{"name": s.name, "score": s.score} for s in students]
    socketio.emit("session_ended", {"leaderboard": leaderboard}, room=quiz.join_code)
    return jsonify({"message": "Session ended", "leaderboard": leaderboard})

@app.route("/api/session/next/<int:quiz_id>", methods=["POST"])
@teacher_required
def next_question(quiz_id):
    quiz = Quiz.query.filter_by(id=quiz_id, teacher_id=session["teacher_id"]).first_or_404()
    questions = json.loads(quiz.questions)
    if quiz.current_question < len(questions) - 1:
        quiz.current_question += 1
        db.session.commit()
        socketio.emit("question_changed", {"index": quiz.current_question}, room=quiz.join_code)
    return jsonify({"current_question": quiz.current_question})

@app.route("/api/session/prev/<int:quiz_id>", methods=["POST"])
@teacher_required
def prev_question(quiz_id):
    quiz = Quiz.query.filter_by(id=quiz_id, teacher_id=session["teacher_id"]).first_or_404()
    if quiz.current_question > 0:
        quiz.current_question -= 1
        db.session.commit()
        socketio.emit("question_changed", {"index": quiz.current_question}, room=quiz.join_code)
    return jsonify({"current_question": quiz.current_question})

# ─────────────────────────────────────────────
# STUDENT ROUTES
# ─────────────────────────────────────────────
@app.route("/api/join/<code>", methods=["POST"])
def join_session(code):
    data = request.get_json()
    name = data.get("name", "").strip()
    if not name:
        return jsonify({"error": "Name is required"}), 400

    quiz = Quiz.query.filter_by(join_code=code.upper(), is_live=True).first()
    if not quiz:
        return jsonify({"error": "No active session with that code"}), 404

    questions = json.loads(quiz.questions)
    student_questions = [{"question": q["question"], "options": q["options"]} for q in questions]

    # Save student to DB
    student = Student(name=name, quiz_id=quiz.id, answers="{}", score=0)
    db.session.add(student)
    db.session.commit()

    # Notify teacher of new student
    socketio.emit("student_joined", {"name": name, "student_id": student.id}, room=quiz.join_code)

    return jsonify({
        "student_id": student.id,
        "quiz_id": quiz.id,
        "title": quiz.title,
        "topic": quiz.topic,
        "difficulty": quiz.difficulty,
        "join_code": quiz.join_code,
        "current_question": quiz.current_question,   # -1 means lobby
        "total_questions": len(questions),
        "questions": student_questions,
        "points_per_correct": POINTS_PER_CORRECT,
    })

@app.route("/api/answer", methods=["POST"])
def submit_answer():
    data = request.get_json()
    student_id = data.get("student_id")
    q_index = data.get("question_index")
    chosen = data.get("chosen_option")

    student = Student.query.get(student_id)
    if not student:
        return jsonify({"error": "Student not found"}), 404

    quiz = Quiz.query.get(student.quiz_id)
    questions = json.loads(quiz.questions)
    answers = json.loads(student.answers)

    # Don't allow re-answering
    if str(q_index) in answers:
        return jsonify({"already_answered": True})

    correct = questions[q_index]["correct"]
    is_correct = (chosen == correct)
    answers[str(q_index)] = {"chosen": chosen, "correct": correct, "is_correct": is_correct}

    if is_correct:
        student.score += POINTS_PER_CORRECT

    student.answers = json.dumps(answers)
    db.session.commit()

    return jsonify({
        "is_correct": is_correct,
        "correct_option": correct,
        "score": student.score,
        "attempted": len(answers),
    })

@app.route("/api/student/<int:student_id>/results")
def student_results(student_id):
    student = Student.query.get_or_404(student_id)
    quiz = Quiz.query.get(student.quiz_id)
    questions = json.loads(quiz.questions)
    answers = json.loads(student.answers)
    return jsonify({
        "name": student.name,
        "score": student.score,
        "attempted": len(answers),
        "total": len(questions),
        "answers": answers,
        "points_per_correct": POINTS_PER_CORRECT,
    })

# ─────────────────────────────────────────────
# SOCKET.IO
# ─────────────────────────────────────────────
@socketio.on("join_room")
def handle_join(data):
    code = data.get("code", "").upper()
    join_room(code)
    emit("joined", {"code": code})

@socketio.on("leave_room")
def handle_leave(data):
    code = data.get("code", "").upper()
    leave_room(code)

# ─────────────────────────────────────────────
# INIT
# ─────────────────────────────────────────────
with app.app_context():
    db.create_all()

if __name__ == "__main__":
    socketio.run(app, debug=True, host="0.0.0.0", port=5000)
