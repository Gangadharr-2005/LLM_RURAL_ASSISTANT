# app.py
"""
Smart Rural Assistant backend (Flask)

Dependencies:
  pip install flask flask-cors deep-translator pytesseract pillow reportlab groq google-generativeai pdf2image python-docx python-dotenv

Notes:
 - tesseract must be installed on the machine and on PATH.
 - For PDF OCR install poppler and make sure it's on PATH so pdf2image works.
 - Set GROQ_API_KEY or GEMINI_API_KEY environment variables (or edit below).
"""

import os
import sqlite3
import tempfile
import traceback
from datetime import datetime, timedelta, timezone
from flask import Flask, request, jsonify, session, redirect, send_from_directory
from flask_cors import CORS
from deep_translator import GoogleTranslator
from reportlab.pdfgen import canvas
from PIL import Image
import pytesseract
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# Optional PDF->image
try:
    from pdf2image import convert_from_path
    PDF2IMAGE_AVAILABLE = True
except Exception:
    PDF2IMAGE_AVAILABLE = False

# ----------------------- CONFIG -----------------------
BASE_DIR = os.path.dirname(__file__)
FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
DB_FILE = os.path.join(BASE_DIR, "users_db.db")

USE_GROQ = bool(os.environ.get("GROQ_API_KEY"))
USE_GEMINI = bool(os.environ.get("GEMINI_API_KEY")) and not USE_GROQ

# ----------------------- APP SETUP -----------------------
app = Flask(__name__, static_folder=FRONTEND_DIR)
app.secret_key = os.environ.get("FLASK_SECRET", "supersecretkey")
CORS(app, supports_credentials=True)

# ----------------------- DB INIT -----------------------
def init_db():
    with sqlite3.connect(DB_FILE, timeout=10, check_same_thread=False) as conn:
        c = conn.cursor()
        c.execute('''CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name TEXT NOT NULL,
                        email TEXT UNIQUE NOT NULL,
                        password TEXT NOT NULL,
                        last_login TEXT
                    )''')
        conn.commit()

init_db()

# ----------------------- HELPERS -----------------------
def translate_text(text: str, target_lang: str = "en") -> str:
    """Translate text using deep_translator GoogleTranslator (fallback to original)."""
    try:
        if not text:
            return ""
        return GoogleTranslator(source="auto", target=target_lang).translate(text)
    except Exception:
        return text


def llm_call(system: str, user_msg: str, temperature: float = 0.2) -> str:
    """Wrapper that calls Groq or Gemini depending on configuration."""
    if USE_GROQ:
        from groq import Groq
        client = Groq(api_key=os.environ["GROQ_API_KEY"])
        resp = client.chat.completions.create(
            model="llama-3.1-8b-instant",
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user_msg}
            ],
            temperature=temperature,
        )
        return resp.choices[0].message.content.strip()

    if USE_GEMINI:
        import google.generativeai as genai
        genai.configure(api_key=os.environ["GEMINI_API_KEY"])
        model = genai.GenerativeModel("gemini-1.5-flash")
        prompt = f"System:\n{system}\n\nUser:\n{user_msg}"
        resp = model.generate_content(prompt)
        return resp.text.strip()

    raise RuntimeError("No LLM API configured. Set GROQ_API_KEY or GEMINI_API_KEY.")


def image_ocr(path: str) -> str:
    """Extract text from image using pytesseract."""
    try:
        img = Image.open(path)
        return pytesseract.image_to_string(img)
    except Exception:
        app.logger.exception("image_ocr error")
        return ""


def pdf_ocr(path: str) -> str:
    """OCR for PDF pages (requires pdf2image + poppler)."""
    if not PDF2IMAGE_AVAILABLE:
        return ""
    try:
        pages = convert_from_path(path, dpi=300)
        return "\n\n".join(pytesseract.image_to_string(p) for p in pages)
    except Exception:
        app.logger.exception("pdf_ocr error")
        return ""

# ----------------------- AUTH -----------------------
@app.route("/register", methods=["POST"])
def register():
    data = request.get_json() or {}
    name, email, password = data.get("name"), data.get("email"), data.get("password")
    if not all([name, email, password]):
        return jsonify({"error": "All fields are required"}), 400

    try:
        with sqlite3.connect(DB_FILE, timeout=10, check_same_thread=False) as conn:
            c = conn.cursor()
            c.execute("INSERT INTO users (name,email,password) VALUES (?,?,?)", (name, email, password))
            conn.commit()
    except sqlite3.IntegrityError:
        return jsonify({"error": "Email already registered"}), 409
    return jsonify({"message": "Registered successfully!"})


@app.route("/login", methods=["POST"])
def login():
    data = request.get_json() or {}
    email, password = data.get("email"), data.get("password")
    if not email or not password:
        return jsonify({"error": "Email and password required"}), 400

    with sqlite3.connect(DB_FILE, timeout=10, check_same_thread=False) as conn:
        c = conn.cursor()
        c.execute("SELECT id,password,name FROM users WHERE email = ?", (email,))
        user = c.fetchone()
        if not user or user[1] != password:
            return jsonify({"error": "Invalid credentials"}), 401

        # update last login (IST)
        ist = timezone(timedelta(hours=5, minutes=30))
        now = datetime.now(ist).strftime("%d-%m-%Y %I:%M:%S %p")
        c.execute("UPDATE users SET last_login = ? WHERE id = ?", (now, user[0]))
        conn.commit()

    session["user_id"] = user[0]
    session["name"] = user[2]
    return jsonify({"message": "Login successful"})


@app.route("/logout", methods=["POST", "GET"])
def logout():
    session.clear()
    return redirect("/login")

# ----------------------- FRONTEND -----------------------
@app.route("/login")
def serve_login():
    return send_from_directory(FRONTEND_DIR, "login.html")

@app.route("/dashboard")
def serve_dashboard():
    return send_from_directory(FRONTEND_DIR, "dashboard.html")

@app.route("/")
def root():
    return redirect("/login")

@app.route("/get_user_info")
def get_user_info():
    if "user_id" not in session:
        return jsonify({"error": "Unauthorized"}), 401
    with sqlite3.connect(DB_FILE, timeout=10, check_same_thread=False) as conn:
        c = conn.cursor()
        c.execute("SELECT name,last_login FROM users WHERE id = ?", (session["user_id"],))
        user = c.fetchone()
    if not user:
        return jsonify({"error": "User not found"}), 404
    return jsonify({"name": user[0], "last_login": user[1]})

# ----------------------- AI ENDPOINT -----------------------
@app.route("/ask_ai", methods=["POST"])
def ask_ai():
    payload = request.get_json() or {}
    question = payload.get("question", "")
    lang = payload.get("lang", "en")

    if not question:
        return jsonify({"error": "No question provided"}), 400

    try:
        # Step 1: Translate question to English
        q_en = translate_text(question, "en")

        # Step 2: Ask LLM
        system_prompt = (
            "You are Smart Rural Assistant. Answer clearly for rural users. "
            "When a user pastes form text, explain what is asked, list missing documents, "
            "ask clarifying questions, and propose government scheme suggestions if applicable. "
            "Keep answers short and simple."
        )
        answer_en = llm_call(system_prompt, q_en, temperature=0.2)

        # Step 3: Translate answer to user-selected language
        answer_local = translate_text(answer_en, lang)

        return jsonify({"response": answer_local, "lang": lang})

    except Exception as e:
        app.logger.exception("ask_ai failed")
        return jsonify({"error": str(e), "trace": traceback.format_exc()[:4000]}), 500

# ----------------------- UPLOAD / OCR -----------------------
@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return jsonify({"error": "No file"}), 400
    f = request.files["file"]
    lang = request.form.get("lang", "en")
    tmp = tempfile.gettempdir()
    save_path = os.path.join(tmp, f.filename)
    f.save(save_path)

    extracted = ""
    if f.filename.lower().endswith((".png", ".jpg", ".jpeg", ".bmp", ".tiff")):
        extracted = image_ocr(save_path)
    elif f.filename.lower().endswith(".pdf"):
        extracted = pdf_ocr(save_path)
        if not extracted:
            try:
                img = Image.open(save_path)
                extracted = pytesseract.image_to_string(img)
            except Exception:
                extracted = ""
    else:
        return jsonify({"error": "Unsupported file type"}), 400

    try:
        short_q = (extracted[:3000] or "").strip()
        if not short_q:
            return jsonify({"extracted_text": "", "explanation": "", "schemes": []})

        system = (
            "You are a helpful assistant: read the form text and respond with: "
            "1) concise explanation, 2) list required documents, "
            "3) suggest up to 4 government schemes if relevant."
        )
        llm_resp = llm_call(system, short_q)

        explanation_local = translate_text(llm_resp, lang)
        return jsonify({"extracted_text": extracted, "explanation": explanation_local, "schemes": []})
    except Exception:
        app.logger.exception("upload -> LLM explanation failed")
        return jsonify({"extracted_text": extracted, "explanation": "", "schemes": []})

# ----------------------- PDF GENERATION -----------------------
@app.route("/generate_pdf", methods=["POST"])
def generate_pdf():
    data = request.get_json() or {}
    user_name = data.get("user_name", "Unknown")
    content = data.get("content", "")
    pdf_path = os.path.join(tempfile.gettempdir(), f"{user_name}_filled_form.pdf")
    try:
        c = canvas.Canvas(pdf_path)
        c.setFont("Helvetica-Bold", 14)
        c.drawString(60, 800, f"Smart Rural Assistant - Filled Form ({user_name})")
        c.setFont("Helvetica", 11)
        y = 770
        for line in (content or "").splitlines():
            if y < 80:
                c.showPage()
                y = 800
                c.setFont("Helvetica", 11)
            c.drawString(60, y, line[:120])
            y -= 16
        c.save()
        return jsonify({"message": "PDF created", "path": pdf_path})
    except Exception:
        app.logger.exception("generate_pdf failed")
        return jsonify({"error": "PDF generation failed"}), 500

# ----------------------- TRANSLATE API -----------------------
@app.route("/translate", methods=["POST"])
def translate_api():
    d = request.json or {}
    text = d.get("text", "")
    lang = d.get("lang", "en")
    out = translate_text(text, lang)
    return jsonify({"translated": out})

# ----------------------- RUN -----------------------
if __name__ == "__main__":
    cert_path = os.path.join(BASE_DIR, "cert.pem")
    key_path = os.path.join(BASE_DIR, "key.pem")
    # If you don't have certs for local development, run with ssl_context=None
    use_ssl = os.path.exists(cert_path) and os.path.exists(key_path)
    if use_ssl:
        app.run(host="127.0.0.1", port=5000, ssl_context=(cert_path, key_path), debug=True)
    else:
        app.run(host="127.0.0.1", port=5000, debug=True)
