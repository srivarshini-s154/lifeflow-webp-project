#app.py
from flask import Flask, render_template, request, redirect, url_for, session, flash
import sqlite3, hashlib, os
from datetime import date, datetime, timedelta
from dotenv import load_dotenv
load_dotenv()

app = Flask(__name__)
app.secret_key = 'lifeflow_secret_2024'
DATABASE = 'lifeflow.db'

SMS_PROVIDER   = os.environ.get('SMS_PROVIDER', 'twilio')
TWILIO_SID     = os.environ.get('TWILIO_ACCOUNT_SID', '')
TWILIO_TOKEN   = os.environ.get('TWILIO_AUTH_TOKEN', '')
TWILIO_FROM    = os.environ.get('TWILIO_FROM_NUMBER', '')
FAST2SMS_KEY   = os.environ.get('FAST2SMS_API_KEY', '')

# 6 slots per weekend day — 12PM/1PM excluded for lunch
TIME_SLOTS = ['9:00 AM', '10:00 AM', '11:00 AM', '2:00 PM', '3:00 PM', '4:00 PM']

CHRONIC_CONDITIONS = [
    'None', 'Hypertension', 'Diabetes Type 1', 'Diabetes Type 2',
    'Heart Disease', 'Asthma', 'Thyroid Disorder', 'Kidney Disease',
    'Liver Disease', 'Epilepsy', 'Cancer (in remission)', 'Other'
]

MEDICATIONS_LIST = [
    'None', 'Blood Thinners (Warfarin, Aspirin)', 'Insulin',
    'Antihypertensives', 'Antibiotics', 'Steroids',
    'Antidepressants', 'Antivirals', 'Immunosuppressants', 'Other'
]

def send_sms(phone: str, message: str) -> bool:
    if not phone:
        return False
    if SMS_PROVIDER == 'twilio' and TWILIO_SID:
        try:
            from twilio.rest import Client
            client = Client(TWILIO_SID, TWILIO_TOKEN)
            client.messages.create(body=message, from_=TWILIO_FROM, to=phone)
            return True
        except Exception as e:
            print(f"[SMS-Twilio] Error: {e}")
            return False
    if SMS_PROVIDER == 'fast2sms' and FAST2SMS_KEY:
        try:
            import requests as req_lib
            resp = req_lib.post(
                'https://www.fast2sms.com/dev/bulkV2',
                headers={'authorization': FAST2SMS_KEY},
                data={'route': 'q', 'message': message, 'numbers': phone}
            )
            return resp.json().get('return', False)
        except Exception as e:
            print(f"[SMS-Fast2SMS] Error: {e}")
            return False
    print(f"[SMS-MOCK] To: {phone}\n  Msg: {message}\n")
    return True

def notify_sms_donors(matched_donors, hospital_name, blood_group, urgency, pin_code, city, limit=4):
    urgency_label = {
        'Critical': 'CRITICAL — Immediate action required',
        'Urgent':   'URGENT — Needed within a few hours',
        'Normal':   'Same-day donation needed',
    }.get(urgency, urgency)
    message = (
        f"[LifeFlow] {urgency_label}\n"
        f"Blood Group: {blood_group}\n"
        f"Hospital: {hospital_name}\n"
        f"Location: {city} — PIN {pin_code}\n"
        f"Log in to LifeFlow to respond."
    )
    sent = 0
    for donor in matched_donors[:limit]:
        if donor['phone']:
            if send_sms(donor['phone'], message):
                sent += 1
    return sent

# ═══════════════════════════════════════════════════════════
#  DATABASE HELPERS
# ═══════════════════════════════════════════════════════════

def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()
    c.executescript('''
        CREATE TABLE IF NOT EXISTS User (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            username    TEXT UNIQUE NOT NULL,
            password    TEXT NOT NULL,
            email       TEXT UNIQUE NOT NULL,
            role        TEXT NOT NULL CHECK(role IN ('donor','hospital','admin')),
            created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS Location (
            id       INTEGER PRIMARY KEY AUTOINCREMENT,
            city     TEXT NOT NULL,
            state    TEXT NOT NULL,
            pin_code TEXT NOT NULL,
            country  TEXT DEFAULT 'India'
        );

        CREATE TABLE IF NOT EXISTS Donor (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id             INTEGER UNIQUE NOT NULL,
            full_name           TEXT NOT NULL,
            blood_group         TEXT NOT NULL,
            age                 INTEGER,
            gender              TEXT,
            phone               TEXT,
            city                TEXT NOT NULL,
            state               TEXT,
            pin_code            TEXT NOT NULL,
            last_donation_date  DATE,
            is_available        INTEGER DEFAULT 1,
            is_verified         INTEGER DEFAULT 0,
            medical_updated_at  DATE,
            cooldown_until      DATE,
            status              TEXT DEFAULT 'Unverified'
                CHECK(status IN ('Unverified','Active','Inactive')),
            FOREIGN KEY (user_id) REFERENCES User(id)
        );

        CREATE TABLE IF NOT EXISTS MedicalHistory (
            id                  INTEGER PRIMARY KEY AUTOINCREMENT,
            donor_id            INTEGER UNIQUE NOT NULL,
            weight_kg           REAL,
            blood_pressure      TEXT,
            heart_rate          INTEGER,
            chronic_conditions  TEXT,
            chronic_other       TEXT,
            medications         TEXT,
            medications_other   TEXT,
            recent_illness      INTEGER DEFAULT 0,
            hemoglobin          REAL,
            sugar_level         REAL,
            doctor_notes        TEXT,
            verified_by_hosp    INTEGER,
            verified_at         TIMESTAMP,
            next_update_due     DATE,
            eligibility_status  TEXT DEFAULT 'Pending',
            FOREIGN KEY (donor_id)         REFERENCES Donor(id),
            FOREIGN KEY (verified_by_hosp) REFERENCES Hospital(id)
        );

        CREATE TABLE IF NOT EXISTS Hospital (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id        INTEGER UNIQUE NOT NULL,
            hospital_name  TEXT NOT NULL,
            contact_person TEXT,
            phone          TEXT,
            license_no     TEXT,
            city           TEXT NOT NULL,
            state          TEXT,
            pin_code       TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES User(id)
        );

        CREATE TABLE IF NOT EXISTS BloodRequest (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            hospital_id INTEGER NOT NULL,
            blood_group TEXT NOT NULL,
            city        TEXT NOT NULL,
            pin_code    TEXT NOT NULL,
            urgency     TEXT DEFAULT 'Normal' CHECK(urgency IN ('Critical','Urgent','Normal')),
            status      TEXT DEFAULT 'Open'  CHECK(status  IN ('Open','Fulfilled','Closed')),
            created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (hospital_id) REFERENCES Hospital(id)
        );

        CREATE TABLE IF NOT EXISTS BloodInventory (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            hospital_id     INTEGER NOT NULL,
            blood_group     TEXT NOT NULL,
            units_available INTEGER DEFAULT 0,
            last_updated    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (hospital_id) REFERENCES Hospital(id)
        );

        CREATE TABLE IF NOT EXISTS Appointment (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            donor_id         INTEGER NOT NULL,
            hospital_id      INTEGER NOT NULL,
            appt_date        DATE,
            time_slot        TEXT,
            urgency          TEXT DEFAULT 'Immediate'
                CHECK(urgency IN ('Immediate','Within Few Hours','Same Day')),
            status           TEXT DEFAULT 'Pending'
                CHECK(status IN ('Pending','Confirmed','Completed','Cancelled')),
            cancelled_at     TIMESTAMP,
            created_at       TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (donor_id)    REFERENCES Donor(id),
            FOREIGN KEY (hospital_id) REFERENCES Hospital(id)
        );

        CREATE TABLE IF NOT EXISTS DonationHistory (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            donor_id       INTEGER NOT NULL,
            hospital_id    INTEGER NOT NULL,
            donation_date  DATE NOT NULL,
            blood_group    TEXT NOT NULL,
            units_donated  INTEGER DEFAULT 1,
            certificate_no TEXT,
            FOREIGN KEY (donor_id)    REFERENCES Donor(id),
            FOREIGN KEY (hospital_id) REFERENCES Hospital(id)
        );

        CREATE TABLE IF NOT EXISTS Notification (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            title      TEXT NOT NULL,
            message    TEXT NOT NULL,
            is_read    INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES User(id)
        );

        CREATE TABLE IF NOT EXISTS Feedback (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id    INTEGER NOT NULL,
            subject    TEXT NOT NULL,
            message    TEXT NOT NULL,
            rating     INTEGER CHECK(rating BETWEEN 1 AND 5),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES User(id)
        );
    ''')

    # Migrate existing DBs
    migrations = [
        "ALTER TABLE Donor ADD COLUMN is_verified INTEGER DEFAULT 0",
        "ALTER TABLE Donor ADD COLUMN medical_updated_at DATE",
        "ALTER TABLE Donor ADD COLUMN status TEXT DEFAULT 'Unverified'",
        "ALTER TABLE Donor ADD COLUMN cooldown_until DATE",
        "ALTER TABLE Appointment ADD COLUMN appt_date DATE",
        "ALTER TABLE Appointment ADD COLUMN time_slot TEXT",
        "ALTER TABLE Appointment ADD COLUMN cancelled_at TIMESTAMP",
        "ALTER TABLE MedicalHistory ADD COLUMN heart_rate INTEGER",
        "ALTER TABLE MedicalHistory ADD COLUMN sugar_level REAL",
        "ALTER TABLE MedicalHistory ADD COLUMN doctor_notes TEXT",
        "ALTER TABLE MedicalHistory ADD COLUMN eligibility_status TEXT DEFAULT 'Pending'",
        "ALTER TABLE MedicalHistory ADD COLUMN chronic_other TEXT",
        "ALTER TABLE MedicalHistory ADD COLUMN medications_other TEXT",
        "ALTER TABLE MedicalHistory ADD COLUMN verified_at TIMESTAMP",
    ]
    for sql in migrations:
        try:
            c.execute(sql)
            conn.commit()
        except Exception:
            pass

    admin_pw = hashlib.sha256('admin123'.encode()).hexdigest()
    c.execute("INSERT OR IGNORE INTO User (username,password,email,role) VALUES (?,?,?,?)",
              ('admin', admin_pw, 'admin@lifeflow.com', 'admin'))
    conn.commit()
    conn.close()

def hash_pw(pw):
    return hashlib.sha256(pw.encode()).hexdigest()

def notify(user_id, title, message, conn=None):
    close_after = conn is None
    if conn is None:
        conn = get_db()
    conn.execute(
        "INSERT INTO Notification (user_id,title,message) VALUES (?,?,?)",
        (user_id, title, message)
    )
    if close_after:
        conn.commit()
        conn.close()

def get_unread(user_id):
    conn = get_db()
    count = conn.execute(
        "SELECT COUNT(*) FROM Notification WHERE user_id=? AND is_read=0", (user_id,)
    ).fetchone()[0]
    conn.close()
    return count

def check_medical_eligibility(donor_id):
    conn = get_db()
    mh = conn.execute("SELECT * FROM MedicalHistory WHERE donor_id=?", (donor_id,)).fetchone()
    conn.close()
    if not mh:
        return False, "No medical history on file. Please complete your medical profile."
    if mh['recent_illness']:
        return False, "You have flagged a recent illness. Please update after recovery."
    due = mh['next_update_due']
    if due:
        due_date = datetime.strptime(due, '%Y-%m-%d').date()
        if date.today() > due_date:
            conn = get_db()
            conn.execute("UPDATE Donor SET status='Inactive', is_available=0 WHERE id=?", (donor_id,))
            conn.commit()
            conn.close()
            return False, "Your medical history is overdue (required every 3 months). Please update."
    if not mh['verified_by_hosp']:
        return False, "Your medical profile has not yet been verified by a hospital."
    if mh['eligibility_status'] == 'Ineligible':
        return False, "You have been marked temporarily ineligible by a hospital. Please consult your doctor."
    return True, "Eligible"

def get_weekend_dates(weeks=6):
    """Return upcoming weekend dates for the next `weeks` weeks."""
    today = date.today()
    dates = []
    current = today
    while len(dates) < weeks * 2:
        if current.weekday() in (5, 6):  # Saturday=5, Sunday=6
            if current >= today:
                dates.append(current)
        current += timedelta(days=1)
    return dates[:weeks * 2]

def get_booked_slots(hospital_id, appt_date):
    """Return list of booked time slots for a hospital on a given date."""
    conn = get_db()
    rows = conn.execute('''
        SELECT time_slot FROM Appointment
        WHERE hospital_id=? AND appt_date=? AND status NOT IN ('Cancelled')
    ''', (hospital_id, appt_date)).fetchall()
    conn.close()
    return [r['time_slot'] for r in rows]

def login_required(role=None):
    def decorator(f):
        from functools import wraps
        @wraps(f)
        def wrapper(*args, **kwargs):
            if 'user_id' not in session:
                flash('Please log in first.', 'warning')
                return redirect(url_for('login'))
            if role and session.get('role') != role:
                flash('Unauthorized access.', 'danger')
                return redirect(url_for('dashboard'))
            return f(*args, **kwargs)
        return wrapper
    return decorator

BLOOD_GROUPS = ['A+','A-','B+','B-','AB+','AB-','O+','O-']

# ═══════════════════════════════════════════════════════════
#  PUBLIC ROUTES
# ═══════════════════════════════════════════════════════════

@app.route('/')
def index():
    conn  = get_db()
    stats = {
        'donors':    conn.execute("SELECT COUNT(*) FROM Donor").fetchone()[0],
        'hospitals': conn.execute("SELECT COUNT(*) FROM Hospital").fetchone()[0],
        'donations': conn.execute("SELECT COUNT(*) FROM DonationHistory").fetchone()[0],
        'requests':  conn.execute("SELECT COUNT(*) FROM BloodRequest WHERE status='Open'").fetchone()[0],
    }
    conn.close()
    return render_template('index.html', stats=stats)

@app.route('/guidelines')
def guidelines():
    return render_template('guidelines.html')

@app.route('/signup', methods=['GET','POST'])
def signup():
    if request.method == 'POST':
        username = request.form['username'].strip()
        email    = request.form['email'].strip()
        password = request.form['password']
        role     = request.form['role']
        conn     = get_db()
        if conn.execute("SELECT id FROM User WHERE username=? OR email=?",
                        (username, email)).fetchone():
            flash('Username or email already exists.', 'danger')
            conn.close()
            return redirect(url_for('signup'))
        conn.execute("INSERT INTO User (username,password,email,role) VALUES (?,?,?,?)",
                     (username, hash_pw(password), email, role))
        conn.commit()
        conn.close()
        flash('Account created. Please log in.', 'success')
        return redirect(url_for('login'))
    return render_template('auth/signup.html')

@app.route('/login', methods=['GET','POST'])
def login():
    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password']
        conn     = get_db()
        user     = conn.execute(
            "SELECT * FROM User WHERE username=? AND password=?",
            (username, hash_pw(password))
        ).fetchone()
        conn.close()
        if user:
            session['user_id']  = user['id']
            session['username'] = user['username']
            session['role']     = user['role']
            return redirect(url_for('dashboard'))
        flash('Invalid credentials.', 'danger')
    return render_template('auth/login.html')

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('login'))
    role = session['role']
    if role == 'donor':    return redirect(url_for('donor_dashboard'))
    if role == 'hospital': return redirect(url_for('hospital_dashboard'))
    return redirect(url_for('admin_dashboard'))

# ═══════════════════════════════════════════════════════════
#  DONOR ROUTES
# ═══════════════════════════════════════════════════════════

@app.route('/donor/dashboard')
@login_required('donor')
def donor_dashboard():
    conn   = get_db()
    uid    = session['user_id']
    donor  = conn.execute("SELECT * FROM Donor WHERE user_id=?", (uid,)).fetchone()
    notifs = conn.execute(
        "SELECT * FROM Notification WHERE user_id=? ORDER BY created_at DESC LIMIT 5", (uid,)
    ).fetchall()
    unread = get_unread(uid)

    matched_requests = []
    appointments     = []
    history          = []
    medical          = None
    eligibility_msg  = None

    if donor:
        eligible, eligibility_msg = check_medical_eligibility(donor['id'])
        medical = conn.execute("SELECT * FROM MedicalHistory WHERE donor_id=?", (donor['id'],)).fetchone()

        matched_requests = conn.execute('''
            SELECT br.*, h.hospital_name, h.id as hospital_id
            FROM   BloodRequest br
            JOIN   Hospital h ON br.hospital_id = h.id
            WHERE  br.status='Open' AND br.blood_group=? AND br.city=? AND br.pin_code=?
            ORDER  BY CASE br.urgency WHEN 'Critical' THEN 1 WHEN 'Urgent' THEN 2 ELSE 3 END,
                      br.created_at DESC LIMIT 5
        ''', (donor['blood_group'], donor['city'], donor['pin_code'])).fetchall()

        appointments = conn.execute('''
            SELECT a.*, h.hospital_name
            FROM   Appointment a JOIN Hospital h ON a.hospital_id=h.id
            WHERE  a.donor_id=? ORDER BY a.created_at DESC LIMIT 5
        ''', (donor['id'],)).fetchall()

        history = conn.execute('''
            SELECT dh.*, h.hospital_name
            FROM   DonationHistory dh JOIN Hospital h ON dh.hospital_id=h.id
            WHERE  dh.donor_id=? ORDER BY dh.donation_date DESC LIMIT 5
        ''', (donor['id'],)).fetchall()

    conn.close()
    on_cooldown = False
    if donor and donor['cooldown_until']:
        on_cooldown = date.today() <= datetime.strptime(donor['cooldown_until'], '%Y-%m-%d').date()

    return render_template('donor/dashboard.html',
                           donor=donor, notifs=notifs, unread=unread,
                           matched_requests=matched_requests,
                           appointments=appointments, history=history,
                           medical=medical, eligibility_msg=eligibility_msg,
                           on_cooldown=on_cooldown)


@app.route('/donor/cancel_appointment/<int:appt_id>', methods=['POST'])
@login_required('donor')
def cancel_appointment(appt_id):
    conn  = get_db()
    uid   = session['user_id']
    donor = conn.execute("SELECT * FROM Donor WHERE user_id=?", (uid,)).fetchone()
    appt  = conn.execute(
        "SELECT * FROM Appointment WHERE id=? AND donor_id=?", (appt_id, donor['id'])
    ).fetchone()

    if not appt or appt['status'] not in ('Pending', 'Confirmed'):
        flash('Cannot cancel this appointment.', 'danger')
        conn.close()
        return redirect(url_for('donor_dashboard'))

    now      = datetime.now().isoformat()
    cooldown = (date.today() + timedelta(days=7)).isoformat()

    conn.execute("UPDATE Appointment SET status='Cancelled', cancelled_at=? WHERE id=?", (now, appt_id))
    conn.execute("UPDATE Donor SET cooldown_until=? WHERE id=?", (cooldown, donor['id']))

    hosp_uid = conn.execute("SELECT user_id FROM Hospital WHERE id=?", (appt['hospital_id'],)).fetchone()
    if hosp_uid:
        notify(hosp_uid['user_id'], 'Appointment Cancelled',
               f"Donor {donor['full_name']} has cancelled their appointment "
               f"on {appt['appt_date']} at {appt['time_slot']}.", conn)

    conn.commit()
    conn.close()
    flash('Appointment cancelled. You will not be able to book again for 7 days.', 'warning')
    return redirect(url_for('donor_dashboard'))


@app.route('/donor/book-verification', methods=['GET', 'POST'])
@login_required('donor')
def book_verification():
    conn  = get_db()
    uid   = session['user_id']
    donor = conn.execute("SELECT * FROM Donor WHERE user_id=?", (uid,)).fetchone()

    if not donor:
        flash('Please complete your basic profile first.', 'warning')
        conn.close()
        return redirect(url_for('donor_profile'))

    if donor['cooldown_until']:
        cooldown_date = datetime.strptime(donor['cooldown_until'], '%Y-%m-%d').date()
        if date.today() <= cooldown_date:
            flash(f'You cancelled a recent appointment. You can book again after {donor["cooldown_until"]}.', 'danger')
            conn.close()
            return redirect(url_for('donor_dashboard'))

    existing = conn.execute('''
        SELECT * FROM Appointment WHERE donor_id=? AND status IN ('Pending','Confirmed')
    ''', (donor['id'],)).fetchone()
    if existing:
        flash('You already have an active appointment. Please cancel it before booking another.', 'warning')
        conn.close()
        return redirect(url_for('donor_dashboard'))

    hospitals     = conn.execute("SELECT * FROM Hospital ORDER BY hospital_name").fetchall()
    weekend_dates = get_weekend_dates(weeks=6)

    if request.method == 'POST':
        hospital_id = request.form.get('hospital_id')
        appt_date   = request.form.get('appt_date')
        time_slot   = request.form.get('time_slot')

        if not hospital_id or not appt_date or not time_slot:
            flash('Please select a hospital, date, and time slot.', 'warning')
            conn.close()
            return redirect(url_for('book_verification'))

        booked = get_booked_slots(hospital_id, appt_date)
        if time_slot in booked:
            flash('That time slot was just taken. Please choose another.', 'danger')
            conn.close()
            return redirect(url_for('book_verification'))

        conn.execute('''
            INSERT INTO Appointment (donor_id, hospital_id, appt_date, time_slot, urgency, status)
            VALUES (?, ?, ?, ?, 'Same Day', 'Pending')
        ''', (donor['id'], hospital_id, appt_date, time_slot))

        hosp = conn.execute("SELECT * FROM Hospital WHERE id=?", (hospital_id,)).fetchone()
        notify(hosp['user_id'], 'New Verification Appointment',
               f"{donor['full_name']} ({donor['blood_group']}) has booked a verification "
               f"appointment on {appt_date} at {time_slot}.", conn)

        conn.commit()
        conn.close()
        flash(f'Verification appointment booked for {appt_date} at {time_slot}.', 'success')
        return redirect(url_for('donor_dashboard'))

    slot_map = {}
    for h in hospitals:
        for d in weekend_dates:
            key    = f"{h['id']}|{d.isoformat()}"
            booked = get_booked_slots(h['id'], d.isoformat())
            slot_map[key] = booked

    conn.close()
    return render_template('donor/book_verification.html',
                           hospitals=hospitals,
                           weekend_dates=weekend_dates,
                           time_slots=TIME_SLOTS,
                           slot_map=slot_map)


@app.route('/donor/profile', methods=['GET','POST'])
@login_required('donor')
def donor_profile():
    conn = get_db()
    uid  = session['user_id']
    if request.method == 'POST':
        data = (
            request.form['full_name'],
            request.form['blood_group'],
            request.form['age'],
            request.form['gender'],
            request.form['phone'],
            request.form['city'].strip(),
            request.form['state'].strip(),
            request.form['pin_code'].strip(),
            uid
        )
        if conn.execute("SELECT id FROM Donor WHERE user_id=?", (uid,)).fetchone():
            conn.execute('''UPDATE Donor
                SET full_name=?,blood_group=?,age=?,gender=?,phone=?,city=?,state=?,pin_code=?
                WHERE user_id=?''', data)
        else:
            conn.execute('''INSERT INTO Donor
                (full_name,blood_group,age,gender,phone,city,state,pin_code,user_id)
                VALUES (?,?,?,?,?,?,?,?,?)''', data)
        conn.commit()
        conn.close()
        flash('Profile updated.', 'success')
        return redirect(url_for('donor_dashboard'))

    donor = conn.execute("SELECT * FROM Donor WHERE user_id=?", (uid,)).fetchone()
    conn.close()
    return render_template('donor/profile.html', donor=donor, blood_groups=BLOOD_GROUPS)


@app.route('/donor/medical', methods=['GET','POST'])
@login_required('donor')
def donor_medical():
    conn  = get_db()
    uid   = session['user_id']
    donor = conn.execute("SELECT * FROM Donor WHERE user_id=?", (uid,)).fetchone()

    if not donor:
        flash('Please complete your basic profile first.', 'warning')
        conn.close()
        return redirect(url_for('donor_profile'))

    if request.method == 'POST':
        weight       = request.form.get('weight_kg') or None
        bp           = request.form.get('blood_pressure','').strip() or None
        chronic      = request.form.get('chronic_conditions','')
        chronic_oth  = request.form.get('chronic_other','').strip() or None
        meds         = request.form.get('medications','')
        meds_oth     = request.form.get('medications_other','').strip() or None
        recent_ill   = 1 if request.form.get('recent_illness') else 0
        today_str    = date.today().isoformat()
        due_str      = (date.today() + timedelta(days=90)).isoformat()

        existing = conn.execute("SELECT id FROM MedicalHistory WHERE donor_id=?", (donor['id'],)).fetchone()

        if existing:
            conn.execute('''UPDATE MedicalHistory
                SET weight_kg=?,blood_pressure=?,chronic_conditions=?,chronic_other=?,
                    medications=?,medications_other=?,recent_illness=?,next_update_due=?,
                    verified_by_hosp=NULL, verified_at=NULL, eligibility_status='Pending',
                    hemoglobin=NULL, sugar_level=NULL, heart_rate=NULL, doctor_notes=NULL
                WHERE donor_id=?''',
                (weight, bp, chronic, chronic_oth, meds, meds_oth, recent_ill, due_str, donor['id']))
        else:
            conn.execute('''INSERT INTO MedicalHistory
                (donor_id,weight_kg,blood_pressure,chronic_conditions,chronic_other,
                 medications,medications_other,recent_illness,next_update_due,eligibility_status)
                VALUES (?,?,?,?,?,?,?,?,?,'Pending')''',
                (donor['id'], weight, bp, chronic, chronic_oth, meds, meds_oth, recent_ill, due_str))

        conn.execute("UPDATE Donor SET is_verified=0, status='Unverified', medical_updated_at=? WHERE id=?",
                     (today_str, donor['id']))
        conn.commit()
        conn.close()
        flash('Medical profile saved. Please book a hospital appointment to get verified.', 'success')
        return redirect(url_for('book_verification'))

    medical = conn.execute("SELECT * FROM MedicalHistory WHERE donor_id=?", (donor['id'],)).fetchone()
    conn.close()
    return render_template('donor/medical.html',
                           donor=donor, medical=medical,
                           chronic_conditions=CHRONIC_CONDITIONS,
                           medications_list=MEDICATIONS_LIST)


@app.route('/donor/requests')
@login_required('donor')
def donor_requests():
    conn  = get_db()
    uid   = session['user_id']
    donor = conn.execute("SELECT * FROM Donor WHERE user_id=?", (uid,)).fetchone()
    requests = []
    if donor:
        requests = conn.execute('''
            SELECT br.*, h.hospital_name, h.id as hospital_id
            FROM BloodRequest br JOIN Hospital h ON br.hospital_id=h.id
            WHERE br.status='Open' AND br.blood_group=? AND br.city=? AND br.pin_code=?
            ORDER BY CASE br.urgency WHEN 'Critical' THEN 1 WHEN 'Urgent' THEN 2 ELSE 3 END,
                     br.created_at DESC
        ''', (donor['blood_group'], donor['city'], donor['pin_code'])).fetchall()
    conn.close()
    return render_template('donor/requests.html', requests=requests, donor=donor)


# ── UPDATED book_appointment route ──────────────────────────
@app.route('/donor/book/<int:hospital_id>', methods=['GET','POST'])
@login_required('donor')
def book_appointment(hospital_id):
    conn     = get_db()
    uid      = session['user_id']
    donor    = conn.execute("SELECT * FROM Donor WHERE user_id=?", (uid,)).fetchone()
    hospital = conn.execute("SELECT * FROM Hospital WHERE id=?", (hospital_id,)).fetchone()

    if not donor:
        flash('Complete your profile first.', 'warning')
        conn.close()
        return redirect(url_for('donor_profile'))

    eligible, reason = check_medical_eligibility(donor['id'])
    if not eligible:
        flash(f'Cannot book appointment: {reason}', 'danger')
        conn.close()
        return redirect(url_for('donor_medical'))

    if donor['cooldown_until']:
        cooldown_date = datetime.strptime(donor['cooldown_until'], '%Y-%m-%d').date()
        if date.today() <= cooldown_date:
            flash(f'You cancelled a recent appointment. You can book again after {donor["cooldown_until"]}.', 'danger')
            conn.close()
            return redirect(url_for('donor_dashboard'))

    if request.method == 'POST':
        arrival_window = request.form.get('arrival_window')
        contact_phone  = request.form.get('contact_phone', '').strip()
        donor_note     = request.form.get('donor_note', '').strip()

        if not arrival_window:
            flash('Please select how soon you can arrive.', 'warning')
            conn.close()
            return redirect(url_for('book_appointment', hospital_id=hospital_id))

        # Map arrival window to the urgency enum stored in DB
        urgency_map = {
            'within_30min': 'Immediate',
            'within_1hr':   'Immediate',
            'within_2hr':   'Within Few Hours',
            'within_4hr':   'Within Few Hours',
            'within_24hr':  'Same Day',
        }
        appt_urgency = urgency_map.get(arrival_window, 'Immediate')

        # Store today as appt_date; arrival_window goes in time_slot column
        conn.execute('''
            INSERT INTO Appointment (donor_id, hospital_id, appt_date, time_slot, urgency)
            VALUES (?,?,?,?,?)
        ''', (donor['id'], hospital_id, date.today().isoformat(), arrival_window, appt_urgency))

        hosp_uid = conn.execute("SELECT user_id FROM Hospital WHERE id=?", (hospital_id,)).fetchone()
        eta_label = arrival_window.replace('_', ' ')
        note_suffix = f" Note: {donor_note}" if donor_note else ""
        notify(
            hosp_uid['user_id'],
            f'🩸 Donor Responding — ETA {eta_label}',
            f"Donor {donor['full_name']} ({donor['blood_group']}) is coming to donate. "
            f"Arrival: {eta_label}. "
            f"Contact: {contact_phone or donor['phone'] or 'N/A'}."
            f"{note_suffix}",
            conn
        )

        conn.commit()
        conn.close()
        flash(f'Response confirmed! The hospital has been notified. ETA: {eta_label}.', 'success')
        return redirect(url_for('donor_dashboard'))

    # GET — fetch the most recent open request for this hospital so the
    # template knows the urgency level and can show the right ETA options
    request_data = conn.execute(
        "SELECT * FROM BloodRequest WHERE hospital_id=? AND status='Open' ORDER BY created_at DESC LIMIT 1",
        (hospital_id,)
    ).fetchone()

    conn.close()
    return render_template('donor/book_appointment.html',
                           hospital=hospital,
                           donor=donor,
                           request_data=request_data)


@app.route('/donor/notifications')
@login_required('donor')
def donor_notifications():
    conn = get_db()
    uid  = session['user_id']
    conn.execute("UPDATE Notification SET is_read=1 WHERE user_id=?", (uid,))
    conn.commit()
    notifs = conn.execute(
        "SELECT * FROM Notification WHERE user_id=? ORDER BY created_at DESC", (uid,)
    ).fetchall()
    conn.close()
    return render_template('donor/notifications.html', notifs=notifs)


@app.route('/donor/history')
@login_required('donor')
def donor_history():
    conn  = get_db()
    uid   = session['user_id']
    donor = conn.execute("SELECT * FROM Donor WHERE user_id=?", (uid,)).fetchone()
    history = []
    if donor:
        history = conn.execute('''
            SELECT dh.*, h.hospital_name
            FROM DonationHistory dh JOIN Hospital h ON dh.hospital_id=h.id
            WHERE dh.donor_id=? ORDER BY dh.donation_date DESC
        ''', (donor['id'],)).fetchall()
    conn.close()
    return render_template('donor/history.html', history=history)


@app.route('/donor/feedback', methods=['GET','POST'])
@login_required('donor')
def donor_feedback():
    if request.method == 'POST':
        conn = get_db()
        conn.execute("INSERT INTO Feedback (user_id,subject,message,rating) VALUES (?,?,?,?)",
                     (session['user_id'], request.form['subject'],
                      request.form['message'], request.form['rating']))
        conn.commit()
        conn.close()
        flash('Thank you for your feedback.', 'success')
        return redirect(url_for('donor_dashboard'))
    return render_template('donor/feedback.html')

# ═══════════════════════════════════════════════════════════
#  HOSPITAL ROUTES
# ═══════════════════════════════════════════════════════════

@app.route('/hospital/dashboard')
@login_required('hospital')
def hospital_dashboard():
    conn     = get_db()
    uid      = session['user_id']
    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()
    unread   = get_unread(uid)

    requests       = []
    inventory      = []
    appointments   = []
    matched_donors = []

    if hospital:
        requests = conn.execute(
            "SELECT * FROM BloodRequest WHERE hospital_id=? ORDER BY created_at DESC LIMIT 6",
            (hospital['id'],)).fetchall()
        inventory = conn.execute(
            "SELECT * FROM BloodInventory WHERE hospital_id=? ORDER BY blood_group",
            (hospital['id'],)).fetchall()
        appointments = conn.execute('''
            SELECT a.*, d.full_name, d.blood_group, d.phone
            FROM Appointment a JOIN Donor d ON a.donor_id=d.id
            WHERE a.hospital_id=? ORDER BY a.appt_date ASC, a.time_slot ASC LIMIT 5
        ''', (hospital['id'],)).fetchall()
        matched_donors = conn.execute('''
            SELECT d.*, u.email FROM Donor d JOIN User u ON d.user_id=u.id
            WHERE d.is_available=1 AND d.city=? AND d.pin_code=?
            ORDER BY d.full_name
        ''', (hospital['city'], hospital['pin_code'])).fetchall()

    conn.close()
    return render_template('hospital/dashboard.html',
                           hospital=hospital, unread=unread,
                           requests=requests, inventory=inventory,
                           appointments=appointments, matched_donors=matched_donors)


@app.route('/hospital/profile', methods=['GET','POST'])
@login_required('hospital')
def hospital_profile():
    conn = get_db()
    uid  = session['user_id']
    if request.method == 'POST':
        data = (
            request.form['hospital_name'], request.form['contact_person'],
            request.form['phone'], request.form['license_no'],
            request.form['city'].strip(), request.form['state'].strip(),
            request.form['pin_code'].strip(), uid
        )
        if conn.execute("SELECT id FROM Hospital WHERE user_id=?", (uid,)).fetchone():
            conn.execute('''UPDATE Hospital
                SET hospital_name=?,contact_person=?,phone=?,license_no=?,city=?,state=?,pin_code=?
                WHERE user_id=?''', data)
        else:
            conn.execute('''INSERT INTO Hospital
                (hospital_name,contact_person,phone,license_no,city,state,pin_code,user_id)
                VALUES (?,?,?,?,?,?,?,?)''', data)
        conn.commit()
        conn.close()
        flash('Hospital profile saved.', 'success')
        return redirect(url_for('hospital_dashboard'))

    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()
    conn.close()
    return render_template('hospital/profile.html', hospital=hospital)


@app.route('/hospital/create_request', methods=['GET','POST'])
@login_required('hospital')
def create_blood_request():
    conn     = get_db()
    uid      = session['user_id']
    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()

    if not hospital:
        flash('Complete your hospital profile first.', 'warning')
        conn.close()
        return redirect(url_for('hospital_profile'))

    if request.method == 'POST':
        blood_group = request.form['blood_group']
        urgency     = request.form['urgency']
        city        = request.form.get('city', hospital['city']).strip()
        pin_code    = request.form.get('pin_code', hospital['pin_code']).strip()

        conn.execute('''
            INSERT INTO BloodRequest (hospital_id, blood_group, city, pin_code, urgency)
            VALUES (?,?,?,?,?)
        ''', (hospital['id'], blood_group, city, pin_code, urgency))
        conn.commit()

        matched = conn.execute('''
            SELECT d.user_id, d.phone, d.full_name FROM Donor d
            WHERE d.blood_group=? AND d.city=? AND d.pin_code=? AND d.is_available=1
            ORDER BY d.last_donation_date ASC LIMIT 4
        ''', (blood_group, city, pin_code)).fetchall()

        if len(matched) < 4:
            existing_ids = [d['user_id'] for d in matched]
            placeholders = ','.join('?' * len(existing_ids)) if existing_ids else 'NULL'
            extra = conn.execute(f'''
                SELECT d.user_id, d.phone, d.full_name FROM Donor d
                WHERE d.blood_group=? AND d.city=? AND d.pin_code!=? AND d.is_available=1 AND d.status='Active'
                {'AND d.user_id NOT IN (' + placeholders + ')' if existing_ids else ''}
                ORDER BY d.last_donation_date ASC LIMIT ?
            ''', [blood_group, city, pin_code] + existing_ids + [4 - len(matched)]).fetchall()
            matched = list(matched) + list(extra)

        sms_count = notify_sms_donors(matched, hospital['hospital_name'], blood_group, urgency, pin_code, city)

        for d in matched:
            notify(d['user_id'],
                   f'{urgency} Blood Request — {blood_group}',
                   f"{hospital['hospital_name']} in {city} (PIN: {pin_code}) needs {blood_group} blood.",
                   conn)

        conn.commit()
        conn.close()
        flash(f'Request posted. {sms_count} donor(s) notified via SMS.', 'success')
        return redirect(url_for('hospital_dashboard'))

    conn.close()
    return render_template('hospital/create_request.html', hospital=hospital, blood_groups=BLOOD_GROUPS)


@app.route('/hospital/inventory', methods=['GET','POST'])
@login_required('hospital')
def manage_inventory():
    conn     = get_db()
    uid      = session['user_id']
    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()

    if not hospital:
        flash('Complete your profile first.', 'warning')
        conn.close()
        return redirect(url_for('hospital_profile'))

    if request.method == 'POST':
        bg    = request.form['blood_group']
        units = int(request.form['units'])
        action= request.form['action']
        exist = conn.execute(
            "SELECT * FROM BloodInventory WHERE hospital_id=? AND blood_group=?",
            (hospital['id'], bg)).fetchone()
        if exist:
            new_u = exist['units_available'] + units if action=='add' \
                    else max(0, exist['units_available'] - units)
            conn.execute("UPDATE BloodInventory SET units_available=?,last_updated=CURRENT_TIMESTAMP WHERE id=?",
                         (new_u, exist['id']))
        else:
            conn.execute("INSERT INTO BloodInventory (hospital_id,blood_group,units_available) VALUES (?,?,?)",
                         (hospital['id'], bg, units))
        conn.commit()
        flash('Inventory updated.', 'success')

    inventory = conn.execute(
        "SELECT * FROM BloodInventory WHERE hospital_id=? ORDER BY blood_group",
        (hospital['id'],)).fetchall()
    conn.close()
    return render_template('hospital/inventory.html', inventory=inventory, blood_groups=BLOOD_GROUPS)


@app.route('/hospital/matching_donors')
@login_required('hospital')
def matching_donors():
    conn     = get_db()
    uid      = session['user_id']
    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()
    bg       = request.args.get('blood_group','')
    donors   = []
    if hospital:
        query  = '''
            SELECT d.*, u.email FROM Donor d JOIN User u ON d.user_id=u.id
            WHERE d.is_available=1 AND d.city=? AND d.pin_code=?
        '''
        params = [hospital['city'], hospital['pin_code']]
        if bg:
            query += ' AND d.blood_group=?'
            params.append(bg)
        query += ' ORDER BY d.blood_group, d.full_name'
        donors = conn.execute(query, params).fetchall()
    conn.close()
    return render_template('hospital/matching_donors.html',
                           donors=donors, hospital=hospital,
                           blood_groups=BLOOD_GROUPS, selected_bg=bg)


@app.route('/hospital/appointments')
@login_required('hospital')
def hospital_appointments():
    conn     = get_db()
    uid      = session['user_id']
    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()
    appts    = []
    if hospital:
        appts = conn.execute('''
            SELECT a.*, d.full_name, d.blood_group, d.phone, d.id as donor_table_id
            FROM Appointment a JOIN Donor d ON a.donor_id=d.id
            WHERE a.hospital_id=?
            ORDER BY
                CASE a.status WHEN 'Pending' THEN 1 WHEN 'Confirmed' THEN 2 ELSE 3 END,
                a.appt_date ASC, a.time_slot ASC
        ''', (hospital['id'],)).fetchall()
    conn.close()
    return render_template('hospital/appointments.html', appointments=appts)


@app.route('/hospital/verify_form/<int:appt_id>', methods=['GET','POST'])
@login_required('hospital')
def verify_donor_form(appt_id):
    conn     = get_db()
    uid      = session['user_id']
    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()

    if not hospital:
        flash('Hospital profile not found.', 'danger')
        conn.close()
        return redirect(url_for('hospital_dashboard'))

    appt = conn.execute('''
        SELECT a.*, d.full_name, d.blood_group, d.phone, d.age, d.gender,
               d.id as donor_table_id, d.user_id as donor_user_id
        FROM Appointment a JOIN Donor d ON a.donor_id=d.id
        WHERE a.id=? AND a.hospital_id=?
    ''', (appt_id, hospital['id'])).fetchone()

    if not appt:
        flash('Appointment not found.', 'danger')
        conn.close()
        return redirect(url_for('hospital_appointments'))

    medical = conn.execute(
        "SELECT * FROM MedicalHistory WHERE donor_id=?", (appt['donor_table_id'],)
    ).fetchone()

    if request.method == 'POST':
        hemoglobin   = request.form.get('hemoglobin') or None
        bp           = request.form.get('blood_pressure','').strip() or None
        heart_rate   = request.form.get('heart_rate') or None
        sugar_level  = request.form.get('sugar_level') or None
        doctor_notes = request.form.get('doctor_notes','').strip() or None
        eligibility  = request.form.get('eligibility_status', 'Verified')
        now_str      = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        due_str      = (date.today() + timedelta(days=90)).isoformat()

        if medical:
            conn.execute('''
                UPDATE MedicalHistory
                SET hemoglobin=?, blood_pressure=?, heart_rate=?, sugar_level=?,
                    doctor_notes=?, verified_by_hosp=?, verified_at=?, next_update_due=?,
                    eligibility_status=?
                WHERE donor_id=?
            ''', (hemoglobin, bp, heart_rate, sugar_level, doctor_notes,
                  hospital['id'], now_str, due_str, eligibility, appt['donor_table_id']))
        else:
            conn.execute('''
                INSERT INTO MedicalHistory
                    (donor_id, hemoglobin, blood_pressure, heart_rate, sugar_level,
                     doctor_notes, verified_by_hosp, verified_at, next_update_due, eligibility_status)
                VALUES (?,?,?,?,?,?,?,?,?,?)
            ''', (appt['donor_table_id'], hemoglobin, bp, heart_rate, sugar_level,
                  doctor_notes, hospital['id'], now_str, due_str, eligibility))

        if eligibility == 'Verified':
            conn.execute("UPDATE Donor SET is_verified=1, status='Active', is_available=1 WHERE id=?",
                         (appt['donor_table_id'],))
            conn.execute("UPDATE Appointment SET status='Completed' WHERE id=?", (appt_id,))
            notify(appt['donor_user_id'], '✅ Medical Verification Complete',
                   f"Your medical profile has been verified by {hospital['hospital_name']}. "
                   f"You are now an Active Donor. Valid until {due_str}.", conn)
        else:
            conn.execute("UPDATE Donor SET is_verified=0, status='Inactive', is_available=0 WHERE id=?",
                         (appt['donor_table_id'],))
            conn.execute("UPDATE Appointment SET status='Completed' WHERE id=?", (appt_id,))
            notify(appt['donor_user_id'], '⚠️ Verification — Temporarily Ineligible',
                   f"After your checkup at {hospital['hospital_name']}, you have been marked "
                   f"temporarily ineligible to donate. Please consult a doctor. "
                   f"Notes: {doctor_notes or 'N/A'}", conn)

        conn.commit()
        conn.close()
        flash(f'Donor verification submitted — marked as {eligibility}.', 'success')
        return redirect(url_for('hospital_appointments'))

    conn.close()
    return render_template('hospital/verify_donor_form.html',
                           appt=appt, medical=medical, hospital=hospital)


@app.route('/hospital/verify_donor/<int:donor_id>')
@login_required('hospital')
def verify_donor(donor_id):
    """Legacy quick-verify — kept for backwards compat, redirects to form."""
    conn     = get_db()
    uid      = session['user_id']
    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()
    appt     = conn.execute('''
        SELECT id FROM Appointment WHERE donor_id=? AND hospital_id=?
        AND status IN ('Pending','Confirmed') ORDER BY created_at DESC LIMIT 1
    ''', (donor_id, hospital['id'] if hospital else 0)).fetchone()
    conn.close()
    if appt:
        return redirect(url_for('verify_donor_form', appt_id=appt['id']))
    flash('No active appointment found for this donor.', 'warning')
    return redirect(url_for('hospital_appointments'))


@app.route('/hospital/update_appointment/<int:appt_id>/<string:status>')
@login_required('hospital')
def update_appointment(appt_id, status):
    conn = get_db()
    appt = conn.execute('''
        SELECT a.*, d.user_id as donor_uid, d.blood_group as donor_bg
        FROM Appointment a JOIN Donor d ON a.donor_id=d.id
        WHERE a.id=?
    ''', (appt_id,)).fetchone()

    conn.execute("UPDATE Appointment SET status=? WHERE id=?", (status, appt_id))

    if status == 'Completed':
        hospital = conn.execute("SELECT * FROM Hospital WHERE id=?", (appt['hospital_id'],)).fetchone()
        cert = f"CERT-{appt_id}-{date.today().strftime('%Y%m%d')}"
        conn.execute('''
            INSERT INTO DonationHistory (donor_id, hospital_id, donation_date, blood_group, certificate_no)
            VALUES (?,?,?,?,?)
        ''', (appt['donor_id'], appt['hospital_id'], date.today().isoformat(), appt['donor_bg'], cert))
        conn.execute("UPDATE Donor SET last_donation_date=? WHERE id=?",
                     (date.today().isoformat(), appt['donor_id']))
        notify(appt['donor_uid'], 'Donation Recorded',
               f"Your donation at {hospital['hospital_name']} has been recorded. Certificate: {cert}",
               conn)

    conn.commit()
    conn.close()
    flash(f'Appointment marked as {status}.', 'success')
    return redirect(url_for('hospital_appointments'))


@app.route('/hospital/requests')
@login_required('hospital')
def hospital_requests():
    conn     = get_db()
    uid      = session['user_id']
    hospital = conn.execute("SELECT * FROM Hospital WHERE user_id=?", (uid,)).fetchone()
    reqs     = []
    if hospital:
        reqs = conn.execute(
            "SELECT * FROM BloodRequest WHERE hospital_id=? ORDER BY created_at DESC",
            (hospital['id'],)).fetchall()
    conn.close()
    return render_template('hospital/requests.html', requests=reqs)


@app.route('/hospital/close_request/<int:req_id>')
@login_required('hospital')
def close_request(req_id):
    conn = get_db()
    conn.execute("UPDATE BloodRequest SET status='Closed' WHERE id=?", (req_id,))
    conn.commit()
    conn.close()
    flash('Request closed.', 'info')
    return redirect(url_for('hospital_requests'))


@app.route('/hospital/notifications')
@login_required('hospital')
def hospital_notifications():
    conn = get_db()
    uid  = session['user_id']
    conn.execute("UPDATE Notification SET is_read=1 WHERE user_id=?", (uid,))
    conn.commit()
    notifs = conn.execute(
        "SELECT * FROM Notification WHERE user_id=? ORDER BY created_at DESC", (uid,)
    ).fetchall()
    conn.close()
    return render_template('hospital/notifications.html', notifs=notifs)

# ═══════════════════════════════════════════════════════════
#  ADMIN ROUTES
# ═══════════════════════════════════════════════════════════

@app.route('/admin/dashboard')
@login_required('admin')
def admin_dashboard():
    conn = get_db()
    stats = {
        'donors':        conn.execute("SELECT COUNT(*) FROM Donor").fetchone()[0],
        'hospitals':     conn.execute("SELECT COUNT(*) FROM Hospital").fetchone()[0],
        'requests':      conn.execute("SELECT COUNT(*) FROM BloodRequest").fetchone()[0],
        'donations':     conn.execute("SELECT COUNT(*) FROM DonationHistory").fetchone()[0],
        'open_requests': conn.execute("SELECT COUNT(*) FROM BloodRequest WHERE status='Open'").fetchone()[0],
        'pending_appts': conn.execute("SELECT COUNT(*) FROM Appointment WHERE status='Pending'").fetchone()[0],
    }
    recent = conn.execute('''
        SELECT br.*, h.hospital_name FROM BloodRequest br
        JOIN Hospital h ON br.hospital_id=h.id
        ORDER BY br.created_at DESC LIMIT 8
    ''').fetchall()
    conn.close()
    return render_template('admin/dashboard.html', stats=stats, recent=recent)


@app.route('/admin/donors')
@login_required('admin')
def admin_donors():
    conn   = get_db()
    search = request.args.get('search','').strip()
    bg     = request.args.get('blood_group','')
    query  = 'SELECT d.*, u.email, u.username FROM Donor d JOIN User u ON d.user_id=u.id WHERE 1=1'
    params = []
    if search:
        query += " AND (d.full_name LIKE ? OR d.city LIKE ? OR d.pin_code LIKE ?)"
        params += [f'%{search}%', f'%{search}%', f'%{search}%']
    if bg:
        query += " AND d.blood_group=?"
        params.append(bg)
    query += " ORDER BY d.id DESC"
    donors = conn.execute(query, params).fetchall()
    conn.close()
    return render_template('admin/donors.html', donors=donors,
                           blood_groups=BLOOD_GROUPS, search=search, selected_bg=bg)


@app.route('/admin/hospitals')
@login_required('admin')
def admin_hospitals():
    conn      = get_db()
    hospitals = conn.execute('''
        SELECT h.*, u.email, u.username FROM Hospital h JOIN User u ON h.user_id=u.id
        ORDER BY h.id DESC
    ''').fetchall()
    conn.close()
    return render_template('admin/hospitals.html', hospitals=hospitals)


@app.route('/admin/requests')
@login_required('admin')
def admin_requests():
    conn = get_db()
    reqs = conn.execute('''
        SELECT br.*, h.hospital_name FROM BloodRequest br
        JOIN Hospital h ON br.hospital_id=h.id ORDER BY br.created_at DESC
    ''').fetchall()
    conn.close()
    return render_template('admin/requests.html', requests=reqs)


@app.route('/admin/update_request/<int:req_id>/<string:status>')
@login_required('admin')
def admin_update_request(req_id, status):
    conn = get_db()
    conn.execute("UPDATE BloodRequest SET status=? WHERE id=?", (status, req_id))
    conn.commit()
    conn.close()
    flash(f'Request updated to {status}.', 'success')
    return redirect(url_for('admin_requests'))


@app.route('/admin/feedbacks')
@login_required('admin')
def admin_feedbacks():
    conn = get_db()
    fbs  = conn.execute('''
        SELECT f.*, u.username, u.role FROM Feedback f JOIN User u ON f.user_id=u.id
        ORDER BY f.created_at DESC
    ''').fetchall()
    conn.close()
    return render_template('admin/feedbacks.html', feedbacks=fbs)


@app.route('/admin/delete_user/<int:user_id>')
@login_required('admin')
def admin_delete_user(user_id):
    conn = get_db()
    conn.execute("DELETE FROM User WHERE id=? AND role!='admin'", (user_id,))
    conn.commit()
    conn.close()
    flash('User deleted.', 'info')
    return redirect(url_for('admin_donors'))


# ═══════════════════════════════════════════════════════════

if __name__ == '__main__':
    init_db()
    app.run(debug=True)