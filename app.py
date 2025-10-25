import os
import uuid
import datetime
from pymongo import MongoClient
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import smtplib
from dotenv import load_dotenv

load_dotenv()

# ---------- MongoDB Setup ----------
MONGO_URI = os.getenv("MONGO_URI")
client = MongoClient(MONGO_URI)
db = client.get_default_database()

# ---------- Telegram Bot Token ----------
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
JITSI_BASE = "https://meet.jit.si/"

# ---------- Email Config ----------
SENDER_EMAIL = os.getenv("EMAIL_SENDER")
SENDER_PASSWORD = os.getenv("EMAIL_PASSWORD")

# ---------- Helper to send Telegram messages ----------
def send_telegram_message(chat_id, text):
    from telegram import Bot
    bot = Bot(token=BOT_TOKEN)
    bot.send_message(chat_id=chat_id, text=text)

# ---------- Helper to send Email ----------
def send_email(to_email, subject, body):
    if not SENDER_EMAIL or not SENDER_PASSWORD:
        print("⚠️ Email credentials not set. Skipping email send.")
        return

    msg = MIMEMultipart()
    msg["From"] = SENDER_EMAIL
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))

    try:
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls()
            server.login(SENDER_EMAIL, SENDER_PASSWORD)
            server.send_message(msg)
        print(f"📧 Email sent to {to_email}")
    except Exception as e:
        print(f"⚠️ Failed to send email to {to_email}: {e}")

# ---------- /start ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Welcome! Please enter your registered email to verify your account:"
    )

# ---------- Verify Email ----------
async def verify_email(update: Update, context: ContextTypes.DEFAULT_TYPE):
    email = update.message.text.strip()
    telegram_id = update.effective_chat.id

    user = db.users.find_one({"email": email})
    if not user:
        await update.message.reply_text(
            "❌ Email not found. Please register on the website first."
        )
        return

    # Store telegram_id in MongoDB
    db.users.update_one({"email": email}, {"$set": {"telegram_id": telegram_id}})
    context.user_data["email"] = email
    context.user_data["role"] = user["role"]

    if user["role"] == "patient":
        await update.message.reply_text(
            f"✅ Verified as Patient {user['name']}. Use /book to schedule a doctor."
        )
    else:
        await update.message.reply_text(
            f"👨‍⚕️ Verified as Doctor {user['name']}. You will receive appointment notifications here."
        )

# ---------- /book ----------
async def book(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "email" not in context.user_data or context.user_data["role"] != "patient":
        await update.message.reply_text("Please verify your email first.")
        return

    doctors = list(db.doctors.find())
    if not doctors:
        await update.message.reply_text("No doctors available at the moment.")
        return

    buttons = [
        [InlineKeyboardButton(f"Dr. {doc['name']} ({doc['specialization']})", callback_data=doc["email"])]
        for doc in doctors
    ]
    await update.message.reply_text(
        "Select a doctor:", reply_markup=InlineKeyboardMarkup(buttons)
    )

# ---------- Doctor Selection ----------
async def select_doctor(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    doctor_email = query.data
    context.user_data["doctor_email"] = doctor_email

    doctor = db.doctors.find_one({"email": doctor_email})
    slots = doctor.get("slots", [])
    buttons = [[InlineKeyboardButton(slot, callback_data=f"slot:{slot}")] for slot in slots]

    await query.edit_message_text(
        f"Available slots for Dr. {doctor['name']} ({doctor['specialization']}):",
        reply_markup=InlineKeyboardMarkup(buttons)
    )

# ---------- Slot Selection ----------
async def select_slot(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    slot = query.data.split(":")[1]

    doctor_email = context.user_data["doctor_email"]
    patient_email = context.user_data["email"]

    # Check if slot already booked
    if db.bookings.find_one({"doctor_email": doctor_email, "slot": slot}):
        await query.edit_message_text("❌ Slot already booked. Please choose another.")
        return

    doctor = db.doctors.find_one({"email": doctor_email})
    patient = db.users.find_one({"email": patient_email})

    room_name = f"consult-{uuid.uuid4().hex}"
    jitsi_link = f"{JITSI_BASE}{room_name}"
    booking_time = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")

    # Insert booking into MongoDB
    db.bookings.insert_one({
        "doctor_email": doctor_email,
        "patient_email": patient_email,
        "patient_name": patient["name"],
        "doctor_name": doctor["name"],
        "slot": slot,
        "jitsi_link": jitsi_link,
        "status": "confirmed",
        "created_at": booking_time
    })

    # Notify patient via Telegram
    await query.edit_message_text(
        f"✅ Appointment confirmed!\n🕒 {slot}\n🔗 {jitsi_link}"
    )

    # Notify doctor via email
    email_subject = f"New Appointment with {patient['name']}"
    email_body = f"""
Hello Dr. {doctor['name']},

You have a new appointment scheduled.

👤 Patient: {patient['name']}
🕒 Slot: {slot}
🔗 Jitsi Meeting Link: {jitsi_link}

Please join the meeting at the scheduled time.

Best regards,
Telemedicine Support
"""
    send_email(doctor_email, email_subject, email_body)

# ---------- Main ----------
def main():
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("book", book))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, verify_email))
    app.add_handler(CallbackQueryHandler(select_doctor, pattern="^[^:]+$"))
    app.add_handler(CallbackQueryHandler(select_slot, pattern="^slot:"))

    print("🤖 Telegram bot running...")
    app.run_polling()

if __name__ == "__main__":
    main()
