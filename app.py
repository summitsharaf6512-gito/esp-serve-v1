
import os
import time
import hmac
import psycopg
from psycopg.rows import dict_row

from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)

# Configure these in Render environment variables
MOBILE_TOKEN = os.environ.get("MOBILE_TOKEN", "change-mobile-token")
DEVICE_TOKEN = os.environ.get("DEVICE_TOKEN", "change-device-token")

DATABASE_URL = os.environ["DATABASE_URL"]


# ---------------- DATABASE ----------------

def db():
    return psycopg.connect(
        DATABASE_URL,
        row_factory=dict_row
    )


def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id BIGSERIAL PRIMARY KEY,
                role TEXT NOT NULL,
                message TEXT NOT NULL,
                timestamp DOUBLE PRECISION NOT NULL
            )
        """)
    print("PostgreSQL database connected successfully!")


init_db()


# ---------------- AUTHENTICATION ----------------

def authenticate():
    token = request.headers.get("Authorization", "")

    if not token.startswith("Bearer "):
        return None

    token = token[7:]

    if hmac.compare_digest(token, MOBILE_TOKEN):
        return "mobile"

    if hmac.compare_digest(token, DEVICE_TOKEN):
        return "device"

    return None


def require_auth():
    role = authenticate()

    if role is None:
        return None, (jsonify({"error": "Unauthorized"}), 401)

    return role, None


# ---------------- MESSAGE FUNCTIONS ----------------

def save_message(role, message):
    with db() as conn:
        conn.execute(
            "INSERT INTO messages (role, message, timestamp) VALUES (?, ?, ?)",
            (role, message, time.time())
        )


def get_messages(after_id=0, role="mobile"):
    with db() as conn:
        if role == "device":
            rows = conn.execute("""
                SELECT * FROM messages
                WHERE id > ? AND role = 'mobile'
                ORDER BY id ASC LIMIT 100
            """, (after_id,)).fetchall()
        else:
            rows = conn.execute("""
                SELECT * FROM messages
                WHERE id > ?
                ORDER BY id ASC LIMIT 100
            """, (after_id,)).fetchall()

    return [dict(row) for row in rows]


# ---------------- API: SEND MESSAGE ----------------

@app.route("/api/send", methods=["POST"])
def send_message():
    role, error = require_auth()
    if error:
        return error

    data = request.get_json(silent=True) or {}
    message = data.get("message")

    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "Message required"}), 400

    if len(message) > 2000:
        return jsonify({"error": "Message too long"}), 400

    save_message(role, message.strip())

    return jsonify({
        "success": True,
        "sender": role
    })


# ---------------- API: RECEIVE MESSAGES ----------------

@app.route("/api/messages", methods=["GET"])
def receive_messages():
    role, error = require_auth()
    if error:
        return error

    try:
        after_id = max(0, int(request.args.get("after", 0)))
    except ValueError:
        return jsonify({"error": "Invalid message ID"}), 400

    messages = get_messages(after_id, role)

    return jsonify({
        "success": True,
        "messages": messages
    })


# ---------------- WEBSITE ----------------

HTML = r"""
<!DOCTYPE html>
<html>
<head>
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ESP32 Chat</title>

<style>
* { box-sizing: border-box; }

body {
    margin: 0;
    background: #101827;
    color: white;
    font-family: Arial, sans-serif;
}

.container {
    max-width: 650px;
    margin: 30px auto;
    padding: 15px;
}

.panel {
    background: #1d293b;
    padding: 20px;
    border-radius: 14px;
}

input, button {
    padding: 13px;
    border: 0;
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
    background: #3b82f6;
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

.hidden { display: none; }
</style>
</head>

<body>
<div class="container">

<div class="panel" id="login">
    <h2>ESP32 Communication</h2>
    <p>Enter your mobile access token.</p>

    <input id="token" type="password"
           placeholder="Mobile authentication token">

    <button onclick="connect()">Connect</button>
    <p id="loginError"></p>
</div>

<div class="panel hidden" id="application">
    <h2>Device Chat</h2>
    <p id="status">Connecting...</p>

    <div id="chat"></div>

    <div class="row">
        <input id="message" placeholder="Write a message..."
               onkeydown="if(event.key==='Enter') sendMessage()">

        <button id="send" onclick="sendMessage()">Send</button>
    </div>

    <p>
        <button onclick="logout()" style="background:#dc2626">
            Logout
        </button>
    </p>
</div>

</div>

<script>
let token = "";
let lastID = 0;
let polling = false;

function authHeaders() {
    return {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + token
    };
}

function connect() {
    token = document.getElementById("token").value.trim();

    if (!token) return;

    // Check token against the server
    fetch("/api/messages?after=0", {
        headers: authHeaders()
    })
    .then(async r => {
        if (!r.ok) throw new Error("Invalid token");

        const data = await r.json();

        document.getElementById("login").classList.add("hidden");
        document.getElementById("application").classList.remove("hidden");

        document.getElementById("chat").innerHTML = "";
        lastID = 0;

        showMessages(data.messages);
        startPolling();
    })
    .catch(() => {
        document.getElementById("loginError").innerText =
            "Authentication failed";
    });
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

    const btn = document.getElementById("send");
    btn.disabled = true;

    try {
        const response = await fetch("/api/send", {
            method: "POST",
            headers: authHeaders(),
            body: JSON.stringify({message})
        });

        if (!response.ok) throw new Error("Send failed");

        input.value = "";
        await pollMessages();

    } catch(e) {
        alert("Message sending failed");
    }

    btn.disabled = false;
}

async function pollMessages() {
    if (!token || polling) return;

    polling = true;

    try {
        const response = await fetch(
            "/api/messages?after=" + lastID,
            {headers: authHeaders()}
        );

        if (response.status === 401) {
            logout();
            return;
        }

        if (!response.ok) throw new Error("Connection error");

        const data = await response.json();
        showMessages(data.messages);

        document.getElementById("status").innerText =
            "Connected | Live chat";

    } catch(e) {
        document.getElementById("status").innerText =
            "Connection lost - retrying";
    } finally {
        polling = false;
    }
}

function startPolling() {
    pollMessages();
    setInterval(pollMessages, 2000);
}

function logout() {
    token = "";
    lastID = 0;
    location.reload();
}
</script>

</body>
</html>
"""


@app.route("/")
def home():
    return render_template_string(HTML)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
