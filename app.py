
import os
import time
import hmac
import psycopg

from flask import Flask, request, jsonify, render_template_string
from psycopg.rows import dict_row

app = Flask(__name__)

# ==========================================
# CONFIGURATION
# ==========================================

MOBILE_TOKEN = os.environ.get("MOBILE_TOKEN", "")
DEVICE_TOKEN = os.environ.get("DEVICE_TOKEN", "")

DATABASE_URL = os.environ.get("DATABASE_URL", "")

# Support Render PostgreSQL URL formats
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://", "postgresql://", 1
    )

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is missing in Render environment")

# ==========================================
# DATABASE CONNECTION
# ==========================================

def db():
    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row,
        connect_timeout=10
    )


# ==========================================
# INITIALIZE DATABASE
# ==========================================

def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id BIGSERIAL PRIMARY KEY,
                role VARCHAR(20) NOT NULL,
                message TEXT NOT NULL,
                timestamp DOUBLE PRECISION NOT NULL
            )
        """)

        conn.execute("""
            CREATE INDEX IF NOT EXISTS messages_id_idx
            ON messages(id)
        """)

    print("PostgreSQL initialized successfully!")


init_db()


# ==========================================
# AUTHENTICATION
# ==========================================

def authenticate():

    token = request.headers.get("Authorization", "")

    if not token.startswith("Bearer "):
        return None

    token = token[7:].strip()

    if MOBILE_TOKEN and hmac.compare_digest(
        token, MOBILE_TOKEN
    ):
        return "mobile"

    if DEVICE_TOKEN and hmac.compare_digest(
        token, DEVICE_TOKEN
    ):
        return "device"

    return None


def require_auth():

    if not MOBILE_TOKEN or not DEVICE_TOKEN:
        return None, (
            jsonify({"error": "Authentication not configured"}),
            503
        )

    role = authenticate()

    if role is None:
        return None, (
            jsonify({"error": "Unauthorized"}),
            401
        )

    return role, None


# ==========================================
# SAVE MESSAGE
# ==========================================

def save_message(role, message):

    with db() as conn:

        row = conn.execute("""
            INSERT INTO messages (role, message, timestamp)
            VALUES (%s, %s, %s)
            RETURNING id
        """, (
            role,
            message,
            time.time()
        )).fetchone()

    return row["id"]


# ==========================================
# GET MESSAGES
# ==========================================

def get_messages(after_id=0, role="mobile"):

    with db() as conn:

        if role == "device":

            rows = conn.execute("""
                SELECT id, role, message, timestamp
                FROM messages
                WHERE id > %s
                AND role = 'mobile'
                ORDER BY id ASC
                LIMIT 100
            """, (after_id,)).fetchall()

        else:

            rows = conn.execute("""
                SELECT id, role, message, timestamp
                FROM messages
                WHERE id > %s
                ORDER BY id ASC
                LIMIT 100
            """, (after_id,)).fetchall()

    return rows


# ==========================================
# API: SEND MESSAGE
# ==========================================

@app.route("/api/send", methods=["POST"])
def send_message():

    role, error = require_auth()

    if error:
        return error

    data = request.get_json(silent=True) or {}

    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return jsonify({
            "error": "Message required"
        }), 400

    message = message.strip()

    if len(message) > 2000:
        return jsonify({
            "error": "Message too long"
        }), 400

    message_id = save_message(role, message)

    print(f"New message | {role} | ID: {message_id}")

    return jsonify({
        "success": True,
        "id": message_id,
        "sender": role
    }), 201


# ==========================================
# API: RECEIVE MESSAGES
# ==========================================

@app.route("/api/messages", methods=["GET"])
def receive_messages():

    role, error = require_auth()

    if error:
        return error

    try:
        after_id = int(request.args.get("after", 0))

        if after_id < 0:
            raise ValueError()

    except (ValueError, TypeError):
        return jsonify({
            "error": "Invalid message ID"
        }), 400

    messages = get_messages(after_id, role)

    return jsonify({
        "success": True,
        "messages": messages
    })


# ==========================================
# API: SERVER STATUS
# ==========================================

@app.route("/api/status", methods=["GET"])
def status():

    role, error = require_auth()

    if error:
        return error

    try:
        with db() as conn:
            conn.execute("SELECT 1")

        return jsonify({
            "server": "online",
            "database": "connected",
            "role": role
        })

    except Exception:
        app.logger.exception("Database status check failed")

        return jsonify({
            "server": "online",
            "database": "error"
        }), 503


# ==========================================
# SINGLE PAGE CHAT WEBSITE
# ==========================================

HTML = r"""
<!DOCTYPE html>
<html>
<head>

<meta name="viewport" content="width=device-width, initial-scale=1">

<title>ESP32 C3 Chat</title>

<style>

* {
    box-sizing: border-box;
}

body {
    margin: 0;
    padding: 15px;
    background: #101827;
    color: white;
    font-family: Arial, sans-serif;
}

.container {
    max-width: 650px;
    margin: 25px auto;
}

.panel {
    background: #1d293b;
    padding: 20px;
    border-radius: 14px;
}

h2 {
    margin-top: 0;
}

input, button {
    padding: 13px;
    border: none;
    border-radius: 8px;
    font-size: 15px;
}

input {
    width: 100%;
    background: #344258;
    color: white;
    margin: 7px 0;
}

button {
    background: #2563eb;
    color: white;
    cursor: pointer;
}

button:disabled {
    opacity: .5;
}

#chat {
    height: 420px;
    overflow-y: auto;
    background: #101827;
    border-radius: 10px;
    padding: 12px;
    margin: 15px 0;
}

.msg {
    padding: 12px;
    margin: 10px 0;
    border-radius: 10px;
    max-width: 90%;
    overflow-wrap: anywhere;
    white-space: pre-wrap;
}

.mobile {
    background: #1d4ed8;
    margin-left: auto;
}

.device {
    background: #166534;
    margin-right: auto;
}

.time {
    font-size: 10px;
    opacity: .7;
    margin-top: 5px;
}

.row {
    display: flex;
    gap: 7px;
}

.row input {
    flex: 1;
    min-width: 0;
}

#status {
    color: #4ade80;
    font-size: 13px;
}

.hidden {
    display: none;
}

</style>

</head>

<body>

<div class="container">

    <div class="panel" id="login">

        <h2>ESP32-C3 Chat</h2>

        <p>Enter your mobile / PC token</p>

        <input
            id="token"
            type="password"
            placeholder="Enter MOBILE_TOKEN"
        >

        <button onclick="connect()">Connect</button>

        <p id="loginError"></p>

    </div>


    <div class="panel hidden" id="application">

        <h2>Device Chat</h2>

        <p id="status">Connecting...</p>

        <div id="chat"></div>

        <div class="row">

            <input
                id="message"
                placeholder="Write a message..."
                onkeydown="if(event.key==='Enter') sendMessage()"
            >

            <button id="send" onclick="sendMessage()">
                Send
            </button>

        </div>

        <p>
            <button
                onclick="logout()"
                style="background:#dc2626"
            >
                Logout
            </button>
        </p>

    </div>

</div>


<script>

let token = "";
let lastID = 0;
let polling = false;
let pollTimer = null;

function authHeaders() {

    return {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + token
    };

}


async function connect() {

    token = document.getElementById("token").value.trim();

    if (!token) return;

    try {

        const response = await fetch(
            "/api/messages?after=0",
            { headers: authHeaders() }
        );

        if (!response.ok) {

            const result = await response.json();

            throw new Error(result.error || "Authentication failed");

        }

        const data = await response.json();

        lastID = 0;

        document.getElementById("chat").innerHTML = "";

        document.getElementById("login").classList.add("hidden");

        document.getElementById("application").classList.remove("hidden");

        showMessages(data.messages);

        document.getElementById("status").innerText =
            "Connected | Live chat";

        startPolling();

    } catch(error) {

        document.getElementById("loginError").innerText =
            error.message;

    }

}


function showMessages(messages) {

    const chat = document.getElementById("chat");

    messages.forEach(m => {

        if (m.id <= lastID) return;

        lastID = m.id;

        const div = document.createElement("div");

        div.className = "msg " + m.role;

        const sender = document.createElement("b");

        sender.textContent = m.role.toUpperCase();

        const content = document.createElement("div");

        content.textContent = m.message;

        const timestamp = document.createElement("div");

        timestamp.className = "time";

        timestamp.textContent =
            new Date(m.timestamp * 1000).toLocaleString();

        div.append(sender, content, timestamp);

        chat.appendChild(div);

    });

    chat.scrollTop = chat.scrollHeight;

}


async function sendMessage() {

    const input = document.getElementById("message");

    const message = input.value.trim();

    if (!message) return;

    const button = document.getElementById("send");

    button.disabled = true;

    try {

        const response = await fetch("/api/send", {

            method: "POST",

            headers: authHeaders(),

            body: JSON.stringify({ message })

        });

        if (!response.ok) {

            const result = await response.json();

            throw new Error(result.error || "Send failed");

        }

        input.value = "";

        await pollMessages();

    } catch(error) {

        alert(error.message);

    } finally {

        button.disabled = false;

    }

}


async function pollMessages() {

    if (!token || polling) return;

    polling = true;

    try {

        const response = await fetch(
            "/api/messages?after=" + lastID,
            { headers: authHeaders() }
        );

        if (response.status === 401) {

            logout();

            return;

        }

        if (!response.ok) {

            throw new Error("Connection error");

        }

        const data = await response.json();

        showMessages(data.messages);

        document.getElementById("status").innerText =
            "Connected | Live chat";

    } catch(error) {

        document.getElementById("status").innerText =
            "Connection lost - retrying";

    } finally {

        polling = false;

    }

}


function startPolling() {

    if (pollTimer) clearInterval(pollTimer);

    pollMessages();

    pollTimer = setInterval(pollMessages, 2000);

}


function logout() {

    token = "";

    lastID = 0;

    if (pollTimer) clearInterval(pollTimer);

    location.reload();

}

</script>

</body>
</html>
"""


# ==========================================
# HOME PAGE
# ==========================================

@app.route("/")
def home():

    return render_template_string(HTML)


# ==========================================
# HEALTH CHECK
# ==========================================

@app.route("/health")
def health():

    return jsonify({
        "status": "running"
    })


# ==========================================
# START SERVER
# ==========================================

if __name__ == "__main__":

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000))
    )
