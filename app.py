
import os
import sqlite3
import random
import hmac
import secrets
import requests
from pathlib import Path
from flask import Flask, render_template, request, redirect, url_for, session, jsonify
from datetime import datetime, timedelta
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from email.mime.text import MIMEText

UPLOAD_FOLDER = 'static/uploads'
Path(UPLOAD_FOLDER).mkdir(parents=True, exist_ok=True)  # папка создастся сама при старте

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "лбьенre34nmk231")

# --- База данных ---
if os.path.isdir("/data") and os.access("/data", os.W_OK):
    DB_PATH = "/data/shop.db"
else:
    DB_PATH = "shop.db"

UPLOAD_FOLDER = "static/uploads"
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "465"))
SMTP_USER = os.environ.get("SMTP_USER", "")
SMTP_PASS = os.environ.get("SMTP_PASS", "")

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'txt', 'docx', 'pdf', 'xlsx', 'tiff', 'svg', 'mp3', 'mp4', 'zip', ''}


def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def init_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender TEXT NOT NULL,
            recipient TEXT NOT NULL,
            text TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS contacts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            owner TEXT NOT NULL,
            contact TEXT NOT NULL,
            UNIQUE(owner, contact)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS email_codes (
            email TEXT NOT NULL,
            code TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            UNIQUE(email)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pending_registrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token TEXT UNIQUE NOT NULL,
            username TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            email TEXT,
            code TEXT,
            code_expires_at TEXT,
            created_at TEXT NOT NULL
        )
    """)
    # Удаляем незавершённые регистрации старше 24 часов.
    cursor.execute(
        "DELETE FROM pending_registrations WHERE created_at < ?",
        ((datetime.now() - timedelta(hours=24)).strftime('%Y-%m-%d %H:%M:%S'),)
    )
    conn.commit()

    # Добавляем колонки, если база существовала раньше
    cursor.execute("PRAGMA table_info(messages)")
    columns = [row[1] for row in cursor.fetchall()]
    if 'photo_path' not in columns:
        cursor.execute("ALTER TABLE messages ADD COLUMN photo_path TEXT")
        conn.commit()

    cursor.execute("PRAGMA table_info(users)")
    columns = [row[1] for row in cursor.fetchall()]
    if 'email' not in columns:
        cursor.execute("ALTER TABLE users ADD COLUMN email TEXT")
        conn.commit()

    conn.close()
    print(f"=== БАЗА ГОТОВА: {DB_PATH} ===")


def get_db():
    return sqlite3.connect(DB_PATH)


import os
import requests

import smtplib
from email.mime.text import MIMEText
from email.header import Header

def send_code_email(to_email, code):
    host = os.environ.get("SMTP_HOST", "smtp.yandex.ru")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ.get("SMTP_USER", "")
    password = os.environ.get("SMTP_PASS", "")

    print(f"=== ПОЧТА: отправка кода на {to_email} через {host} ===")

    if not user or not password:
        print("=== ОШИБКА: SMTP_USER ИЛИ SMTP_PASS НЕ ЗАДАНЫ ===")
        return False

    msg = MIMEText(f"Твой код: {code}\n\nКод действует 10 минут.", "plain", "utf-8")
    msg["Subject"] = Header("Код подтверждения BricksChat", "utf-8")
    msg["From"] = user
    msg["To"] = to_email

    try:
        with smtplib.SMTP_SSL(host, port, timeout=15) as server:
            server.login(user, password)
            server.send_message(msg)
        print(f"=== УСПЕХ: письмо реально отправлено на {to_email} ===")
        return True
    except Exception as e:
        print(f"=== ОШИБКА SMTP: {e} ===")
        return False


init_db()

@app.route('/')
def home():
    if 'username' in session:
        return redirect(url_for('chat'))
    return redirect(url_for('show_login'))


@app.route('/login')
def show_login():
    error = request.args.get('error')
    return render_template('login.html', error=error)


@app.route('/submit-login', methods=['POST'])
def handle_login():
    username = request.form.get('username')
    password = request.form.get('password')

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE username = ?", (username,))
    user = cursor.fetchone()
    conn.close()

    # user — строка таблицы: (id, username, password), пароль под номером 2
    if user and check_password_hash(user[2], password):
        session['username'] = username
        return redirect(url_for('chat'))
    else:
        return redirect(url_for('show_login', error='1'))


@app.route('/register')
def show_register():
    error = request.args.get('error')
    return render_template('register.html', error=error)


@app.route('/submit-register', methods=['POST'])
def handle_register():
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '')

    if not username or not password:
        return redirect(url_for('show_register', error='1'))

    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM users WHERE username = ?", (username,))
        if cursor.fetchone():
            return redirect(url_for('show_register', error='1'))

        cursor.execute("SELECT 1 FROM pending_registrations WHERE username = ?", (username,))
        if cursor.fetchone():
            cursor.execute("DELETE FROM pending_registrations WHERE username = ?", (username,))

        token = secrets.token_urlsafe(32)
        cursor.execute(
            "INSERT INTO pending_registrations (token, username, password_hash, created_at) VALUES (?, ?, ?, ?)",
            (token, username, generate_password_hash(password), datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
        )
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return redirect(url_for('show_register', error='1'))
    finally:
        conn.close()

    print(f"=== REGISTRATION PENDING CREATED: {username} ===", flush=True)
    return redirect(url_for('verify_page', token=token))


@app.route('/verify/<token>')
def verify_page(token):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT email, code FROM pending_registrations WHERE token = ?", (token,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return redirect(url_for('show_register', error='1'))
    email, code = row
    return render_template('verify.html', token=token, sent=bool(code), error=None, email=email or '')


@app.route('/chat')
@app.route('/chat/<username>')
def chat(username=None):
    if 'username' not in session:
        return redirect(url_for('show_login'))

    conn = get_db()
    cursor = conn.cursor()

    if username is None:
        cursor.execute("SELECT contact FROM contacts WHERE owner = ?", (session['username'],))
        all_users = [row[0] for row in cursor.fetchall()]
        conn.close()
        return render_template('chat.html', other=None, me=session['username'], all_users=all_users)

    cursor.execute("SELECT * FROM users WHERE username = ?", (username,))
    if not cursor.fetchone():
        conn.close()
        return redirect(url_for('chat'))

    conn.close()
    return render_template('chat.html', other=username, me=session['username'], all_users=[])


@app.route('/api/search')
def api_search():
    if 'username' not in session:
        return jsonify([])

    query = request.args.get('query', '').strip()
    if not query:
        return jsonify([])

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT username FROM users WHERE username LIKE ? AND username != ? LIMIT 10",
        ('%' + query + '%', session['username'])
    )
    users = [row[0] for row in cursor.fetchall()]
    conn.close()
    return jsonify(users)


@app.route('/add/<username>')
def add_contact(username):
    if 'username' not in session:
        return redirect(url_for('show_login'))

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM users WHERE username = ?", (username,))
    if cursor.fetchone():
        cursor.execute(
            "INSERT OR IGNORE INTO contacts (owner, contact) VALUES (?, ?)",
            (session['username'], username)
        )
        conn.commit()
    conn.close()
    return redirect(url_for('chat'))


@app.route('/send', methods=['POST'])
def send():
    if 'username' not in session:
        return redirect(url_for('show_login'))

    recipient = request.form.get('recipient')
    text = request.form.get('text', '').strip()
    photo = request.files.get('photo')

    photo_path = None
    if photo and photo.filename and allowed_file(photo.filename):
        os.makedirs(UPLOAD_FOLDER, exist_ok=True)
        ext = photo.filename.rsplit('.', 1)[1].lower()
        filename = f"{session['username']}_{os.urandom(4).hex()}.{ext}"
        photo.save(os.path.join(UPLOAD_FOLDER, filename))
        photo_path = f"uploads/{filename}"

    if (text or photo_path) and recipient:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO messages (sender, recipient, text, created_at, photo_path) VALUES (?, ?, ?, ?, ?)",
            (session['username'], recipient, text, datetime.now().strftime('%H:%M'), photo_path)
        )
        conn.commit()
        conn.close()

    return redirect(url_for('chat', username=recipient))


@app.route('/api/messages/<username>')
def api_messages(username):
    if 'username' not in session:
        return jsonify([])

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT sender, text, created_at, photo_path FROM messages
        WHERE (sender = ? AND recipient = ?) OR (sender = ? AND recipient = ?)
        ORDER BY id
    """, (session['username'], username, username, session['username']))
    rows = cursor.fetchall()
    conn.close()

    return jsonify([
        {'sender': r[0], 'text': r[1], 'time': r[2], 'photo': r[3]} for r in rows
    ])


@app.route('/profile')
def profile():
    if 'username' not in session:
        return redirect(url_for('show_login'))

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT email FROM users WHERE username = ?", (session['username'],))
    row = cursor.fetchone()
    conn.close()
    email = row[0] if row else None
    return render_template('profile.html', username=session['username'], email=email)


@app.route('/verify/email', methods=['POST'])
def request_code():
    token = request.form.get('registration_token', '').strip()
    print(f"=== VERIFY EMAIL REQUEST RECEIVED; TOKEN PRESENT: {bool(token)} ===", flush=True)
    if not token:
        return redirect(url_for('show_register'))

    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT username FROM pending_registrations WHERE token = ?", (token,))
    pending = cursor.fetchone()
    if not pending:
        conn.close()
        print("=== VERIFY EMAIL ERROR: PENDING REGISTRATION NOT FOUND ===", flush=True)
        return redirect(url_for('show_register', error='1'))

    email = request.form.get('email', '').strip().lower()
    if not email or '@' not in email:
        conn.close()
        return render_template('verify.html', token=token, email=email, sent=False,
                               error='Введи корректный адрес электронной почты')

    cursor.execute("SELECT 1 FROM users WHERE lower(email) = ?", (email,))
    email_exists = cursor.fetchone()
    if email_exists:
        conn.close()
        return render_template('verify.html', token=token, email=email, sent=False,
                               error='Этот email уже используется другим аккаунтом')

    cursor.execute(
        "SELECT 1 FROM pending_registrations WHERE lower(email) = ? AND token != ?",
        (email, token)
    )
    email_pending = cursor.fetchone()
    if email_pending:
        conn.close()
        return render_template('verify.html', token=token, email=email, sent=False,
                               error='Этот email уже используется в другой незавершённой регистрации')
    conn.close()

    code = str(secrets.randbelow(900000) + 100000)
    if not send_code_email(email, code):
        return render_template('verify.html', token=token, email=email, sent=False,
                               error='Не удалось отправить письмо. Попробуй позже.')

    expires = (datetime.now() + timedelta(minutes=10)).strftime('%Y-%m-%d %H:%M:%S')
    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE pending_registrations SET email = ?, code = ?, code_expires_at = ? WHERE token = ?",
            (email, code, expires, token)
        )
        if cursor.rowcount != 1:
            conn.rollback()
            return redirect(url_for('show_register', error='1'))
        conn.commit()
    finally:
        conn.close()

    print("=== VERIFICATION CODE SENT AND STORED ===", flush=True)
    return render_template('verify.html', token=token, email=email, sent=True, error=None)


@app.route('/verify/check', methods=['POST'])
def check_code():
    token = request.form.get('registration_token', '').strip()
    email = request.form.get('email', '').strip().lower()
    code = request.form.get('code', '').strip()
    print(f"=== VERIFY CHECK RECEIVED; TOKEN PRESENT: {bool(token)} ===", flush=True)

    conn = get_db()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "SELECT username, password_hash, email, code, code_expires_at "
            "FROM pending_registrations WHERE token = ?",
            (token,)
        )
        pending = cursor.fetchone()
        if not pending:
            conn.close()
            return redirect(url_for('show_register', error='1'))

        username, password_hash, saved_email, saved_code, expires_at = pending
        if not saved_email or email != saved_email or not saved_code or not expires_at:
            return render_template('verify.html', token=token, email=saved_email or '', sent=True,
                                   error='Запроси код для этого адреса ещё раз')

        try:
            valid = hmac.compare_digest(saved_code, code) and \
                    datetime.strptime(expires_at, '%Y-%m-%d %H:%M:%S') > datetime.now()
        except (TypeError, ValueError):
            valid = False

        if not valid:
            return render_template('verify.html', token=token, email=saved_email, sent=True,
                                   error='Неверный или устаревший код')

        cursor.execute("SELECT 1 FROM users WHERE username = ? OR lower(email) = ?", (username, saved_email))
        if cursor.fetchone():
            return render_template('verify.html', token=token, email=saved_email, sent=True,
                                   error='Имя пользователя или email уже заняты. Начни регистрацию заново.')

        cursor.execute(
            "INSERT INTO users (username, password, email) VALUES (?, ?, ?)",
            (username, password_hash, saved_email)
        )
        cursor.execute("DELETE FROM pending_registrations WHERE token = ?", (token,))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        return render_template('verify.html', token=token, email=email, sent=True,
                               error='Аккаунт с такими данными уже существует')
    finally:
        conn.close()

    session.clear()
    session['username'] = username
    print(f"=== EMAIL VERIFIED; ACCOUNT CREATED: {username} ===", flush=True)
    return redirect(url_for('profile'))


@app.route('/logout')
def logout():
    session.pop('username', None)
    return redirect(url_for('show_login'))


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)

