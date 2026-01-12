import time
import smtplib
import random
import queue
import threading
import uuid
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from flask import Flask, request, render_template_string, jsonify
import os

# ----------------------------------
# CONFIG
# ----------------------------------
SMTP_HOST = "mail.privateemail.com"
SMTP_PORT = 465

DELAY_MIN = 1  # scurt pentru test rapid pe Render Free
DELAY_MAX = 2
MAX_ACTIVE_JOBS = 1  # Render Free, joburi limitate

EMAIL_USER = os.environ.get("EMAIL_USER")
EMAIL_PASS = os.environ.get("EMAIL_PASS")
SECRET_KEY = os.environ.get("SECRET_KEY", "defaultsecret")

if not EMAIL_USER or not EMAIL_PASS:
    raise ValueError("Trebuie setate EMAIL_USER și EMAIL_PASS în Environment Render!")

# ----------------------------------
# FLASK
# ----------------------------------
app = Flask(__name__)
app.secret_key = SECRET_KEY

# ----------------------------------
# HTML TEMPLATE
# ----------------------------------
TEMPLATE = """ 
<!DOCTYPE html>
<html lang="ro">
<head><meta charset="utf-8"><title>SMTP Bulk Sender</title></head>
<body>
<h2>SMTP Bulk Sender</h2>
<form method="POST">
<label>Destinatari (1 per linie)</label><textarea name="recipients"></textarea>
<label>Subiect</label><input name="subject">
<label>Mesaj email</label><textarea name="html_body"></textarea>
<label>Thread-uri</label><input name="workers" value="1" type="number" min="1" max="3">
<button>START CAMPANIE</button>
</form>

{% if job_id %}
<div>✅ Job pornit<br><a href="/status/{{ job_id }}">Vezi status</a></div>
{% endif %}

{% if show_status %}
<h3>Status job {{ job_id }}</h3>
<div>
  Sent: <span id="progressText"></span><br>
  ETA: <span id="eta"></span>
  <div id="log"></div>
</div>
<script>
function update() {
  fetch("/status_json/{{ job_id }}")
  .then(r => r.json())
  .then(d => {
    if(d.error) return;
    document.getElementById("progressText").innerText = d.sent + " / " + d.total;
    document.getElementById("eta").innerText = d.finished ? "✅ Trimis complet" : "⏳";
    let log = document.getElementById("log"); log.innerHTML = "";
    d.results.forEach(r => { log.innerHTML += (r[0]?"✅ ":"❌ ")+r[1]+"<br>"; });
  });
}
setInterval(update, 2000); update();
</script>
{% endif %}
</body></html>
"""

# ----------------------------------
# JOB STATE
# ----------------------------------
jobs = {}
lock = threading.Lock()

# ----------------------------------
# UTILS
# ----------------------------------
def normalize_html(text):
    return "".join(f"<p>{l}</p>" if l.strip() else "<br>" for l in text.splitlines())

def build_msg(to, subject, html):
    msg = MIMEMultipart("alternative")
    msg["From"] = EMAIL_USER
    msg["To"] = to
    msg["Subject"] = subject
    msg.attach(MIMEText(html, "html", "utf-8"))
    return msg

def send_mail(to, subject, html):
    msg = build_msg(to, subject, html)
    try:
        print(f"Connecting to SMTP for {to} ...")
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=20) as s:
            print("Logging in...")
            s.login(EMAIL_USER, EMAIL_PASS)
            print("Sending message...")
            s.send_message(msg)
        print(f"Email trimis OK: {to}")
        return True, "Trimis OK"
    except Exception as e:
        print(f"SMTP ERROR {to}: {e}")
        return False, str(e)

# ----------------------------------
# WORKER
# ----------------------------------
def worker(q, job):
    while True:
        try:
            to = q.get(False)
        except queue.Empty:
            return

        time.sleep(random.randint(DELAY_MIN, DELAY_MAX))
        ok, info = send_mail(to, job["subject"], normalize_html(job["html_body"]))

        with lock:
            job["sent"] += 1
            job["results"].append((ok, f"{to} ➜ {info}"))

        q.task_done()

# ----------------------------------
# JOB RUNNER
# ----------------------------------
def run_job(job):
    try:
        q = queue.Queue()
        for r in job["recipients"]:
            q.put(r)
        for _ in range(job["workers"]):
            threading.Thread(target=worker, args=(q, job), daemon=True).start()
        q.join()
    finally:
        # asigură că jobul se închide chiar dacă apare eroare
        job["finished"] = True

# ----------------------------------
# ROUTES
# ----------------------------------
@app.route("/", methods=["GET","POST"])
def index():
    with lock:
        # curăță joburile terminate
        for k in list(jobs.keys()):
            if jobs[k]["finished"]:
                del jobs[k]

    if request.method == "POST":
        with lock:
            active = [j for j in jobs.values() if not j["finished"]]
            if len(active) >= MAX_ACTIVE_JOBS:
                return "Prea multe joburi active"

        recipients = [x.strip() for l in request.form["recipients"].splitlines() for x in l.split(",") if x.strip()]
        if not recipients:
            return "Trebuie să introduci cel puțin un recipient"

        job_id = str(uuid.uuid4())[:8]
        job = {
            "finished": False,
            "results": [],
            "recipients": recipients,
            "total": len(recipients),
            "sent": 0,
            "start": time.time(),
            "subject": request.form.get("subject","Test Email"),
            "html_body": request.form.get("html_body",""),
            "workers": min(int(request.form.get("workers",1)), 3)
        }
        jobs[job_id] = job
        threading.Thread(target=run_job, args=(job,), daemon=True).start()
        return render_template_string(TEMPLATE, job_id=job_id)

    return render_template_string(TEMPLATE)

@app.route("/status/<job_id>")
def status(job_id):
    return render_template_string(TEMPLATE, job_id=job_id, show_status=True)

@app.route("/status_json/<job_id>")
def status_json(job_id):
    job = jobs.get(job_id)
    if not job:
        return jsonify(error=True)

    elapsed = time.time() - job["start"]
    avg = elapsed / job["sent"] if job["sent"] else 0
    eta = int(avg * (job["total"] - job["sent"]))

    return jsonify(
        sent=job["sent"],
        total=job["total"],
        finished=job["finished"],
        eta=eta,
        results=job["results"][-5:]
    )

# ----------------------------------
# RUN
# ----------------------------------
if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))
