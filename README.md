# QuizGenie 🧞

An AI-powered live quiz platform for teachers and students.

## Project Structure

```
quizgenie/
├── app.py                  ← Flask backend (all API routes + SocketIO)
├── requirements.txt        ← Python dependencies
├── templates/
│   ├── index.html          ← Landing page
│   ├── teacher.html        ← Teacher dashboard
│   └── student.html        ← Student quiz interface
└── quizgenie.db            ← SQLite database (auto-created on first run)
```

## Setup Instructions

### 1. Install Python dependencies
```bash
pip install -r requirements.txt
```

### 2. Add your Gemini API Key

Open `app.py` and replace line:
```python
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "YOUR_GEMINI_API_KEY_HERE")
```

Either:
- **Option A** – Set it as an environment variable:
  ```bash
  export GEMINI_API_KEY="your-key-here"
  ```
- **Option B** – Paste it directly in `app.py`:
  ```python
  GEMINI_API_KEY = "your-key-here"
  ```

### 3. Run the server
```bash
python app.py
```

The server starts at **http://localhost:5000**

---

## Pages

| URL | Description |
|-----|-------------|
| `http://localhost:5000/` | Landing page |
| `http://localhost:5000/teacher` | Teacher login & dashboard |
| `http://localhost:5000/student` | Student join screen |

---

## How to Use

### As a Teacher:
1. Go to `/teacher` and register an account (first time) or log in
2. Enter a topic (e.g. "Photosynthesis") and number of questions → click **Generate**
3. Click **Launch Live** to start a session — a 6-character code appears
4. Share the code with students
5. Click **Next / Prev** to control the quiz pace in real time
6. Click **End Session** when done

### As a Student:
1. Go to `/student` (or have teacher share the link)
2. Enter the 6-character join code + your name
3. Wait for the teacher to start — your screen syncs automatically
4. Click options to select your answer for each question

---

## Tech Stack

- **Backend**: Flask + Flask-SocketIO (Python)
- **Database**: SQLite (dev) / PostgreSQL (production via DATABASE_URL env var)
- **AI**: Google Gemini 1.5 Flash
- **Real-time**: WebSockets via Socket.IO
- **Frontend**: Pure HTML, CSS, JavaScript (no build step)

---

## Environment Variables (for deployment)

| Variable | Description |
|----------|-------------|
| `GEMINI_API_KEY` | Your Google Gemini API key |
| `SECRET_KEY` | Flask session secret (change in production!) |
| `DATABASE_URL` | PostgreSQL URL (defaults to SQLite locally) |

---

## Deploying to Render

1. Push this folder to a GitHub repo
2. Create a new **Web Service** on Render
3. Set **Build Command**: `pip install -r requirements.txt`
4. Set **Start Command**: `python app.py`
5. Add environment variables: `GEMINI_API_KEY`, `SECRET_KEY`, `DATABASE_URL`
