import os
import re
import csv
import json
import time
import random
import smtplib
import requests
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

# --- CONFIG ---
YOUTUBE_API_KEY = os.environ["YOUTUBE_API_KEY"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
GMAIL_USER = os.environ["GMAIL_USER"]
GMAIL_APP_PASSWORD = os.environ["GMAIL_APP_PASSWORD"]

DAILY_LIMIT = int(os.getenv("DAILY_LIMIT", "40"))
SPHERE_LINK = "https://syahi.online"
LOG_FILE = "sent_leads.csv"

SEARCH_QUERIES = [
    "finance podcast india",
    "business coach india",
    "tech review hindi",
    "startup founder interview india",
    "fitness transformation hindi",
    "real estate marketing india",
    "documentary storytelling hindi",
    "stock market analysis hindi",
    "video editing tips hindi",
    "content creator growth india",
    "podcast clips india",
    "motivation speaker hindi",
    "digital marketing agency india",
    "edtech founder india",
    "automobile review hindi",
    "food vlog india"
]

EMAIL_REGEX = r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"
BLOCKED_DOMAINS = ("example.com", "youtube.com", "google.com", "wixpress.com", "sentry.io")


def load_sent_emails():
    if not os.path.exists(LOG_FILE):
        return set()
    with open(LOG_FILE, "r", encoding="utf-8") as f:
        return {row[0].strip().lower() for row in csv.reader(f) if row and len(row) >= 1}


def save_sent_email(email, channel_name, subject):
    with open(LOG_FILE, "a", newline="", encoding="utf-8") as f:
        csv.writer(f).writerow([email.lower(), channel_name, subject, time.strftime("%Y-%m-%d")])


def extract_valid_email(text):
    matches = re.findall(EMAIL_REGEX, text or "")
    for m in matches:
        email = m.lower().strip(".")
        if not any(bad in email for bad in BLOCKED_DOMAINS) and not email.endswith((".png", ".jpg")):
            return email
    return None


def find_channels(query, max_results=50):
    url = "https://www.googleapis.com/youtube/v3/search"
    params = {
        "part": "snippet",
        "q": query,
        "type": "channel",
        "regionCode": "IN",
        "maxResults": max_results,
        "key": YOUTUBE_API_KEY,
    }
    resp = requests.get(url, params=params, timeout=15).json()
    return [item["snippet"]["channelId"] for item in resp.get("items", [])]


def get_channel_details(channel_ids):
    if not channel_ids:
        return []
    url = "https://www.googleapis.com/youtube/v3/channels"
    params = {
        "part": "snippet,statistics,contentDetails",
        "id": ",".join(channel_ids),
        "key": YOUTUBE_API_KEY,
    }
    resp = requests.get(url, params=params, timeout=15).json()
    return resp.get("items", [])


def get_recent_video_titles(uploads_playlist_id):
    url = "https://www.googleapis.com/youtube/v3/playlistItems"
    params = {
        "part": "snippet",
        "playlistId": uploads_playlist_id,
        "maxResults": 3,
        "key": YOUTUBE_API_KEY,
    }
    resp = requests.get(url, params=params, timeout=15).json()
    return [item["snippet"]["title"] for item in resp.get("items", [])]


def generate_personalized_email(channel_name, description, recent_videos):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent?key={GEMINI_API_KEY}"

    prompt = f"""
You are writing a short, natural, non-spammy cold email to an Indian YouTube creator/business.

Creator Channel Name: {channel_name}
Channel Bio: {description[:400]}
Recent Videos: {", ".join(recent_videos)}

Task:
1. Identify their exact editing requirement based on their niche & recent videos (e.g., retention pacing, podcast Reels repurposing, clean motion graphics, documentary cuts).
2. Write a warm, concise email (under 100 words) mentioning one of their recent videos naturally.
3. Introduce Sphere ({SPHERE_LINK}) — a platform where they can hire verified Indian video editors directly with 0% middleman commission.
4. End with a soft CTA and a 1-line opt-out ("If you already have an editor, just reply 'no' and I won't follow up.").
5. No buzzwords, no robotic sales tone. Sign off as "Harshit — Founder, Sphere".

Return strictly valid JSON with keys: "subject" and "body".
"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7}
    }
    r = requests.post(url, json=payload, timeout=30)
    data = r.json()
    if "candidates" not in data:
        raise RuntimeError(f"Gemini API error ({r.status_code}): {data.get('error', data)}")
    raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(raw_text)


def send_email(to_email, subject, body):
    msg = MIMEMultipart()
    msg["From"] = f"Harshit from Sphere <{GMAIL_USER}>"
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.attach(MIMEText(body, "plain"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(GMAIL_USER, GMAIL_APP_PASSWORD)
        server.send_message(msg)


def run_daily_outreach():
    sent_emails = load_sent_emails()
    sent_today = 0
    random.shuffle(SEARCH_QUERIES)

    for query in SEARCH_QUERIES:
        if sent_today >= DAILY_LIMIT:
            break

        channel_ids = find_channels(query)
        channels = get_channel_details(channel_ids)

        for ch in channels:
            if sent_today >= DAILY_LIMIT:
                break

            stats = ch.get("statistics", {})
            subs = int(stats.get("subscriberCount", 0))
            if not (1000 <= subs <= 500000):
                continue

            snippet = ch.get("snippet", {})
            email = extract_valid_email(snippet.get("description", ""))
            if not email or email in sent_emails:
                continue

            uploads_id = ch["contentDetails"]["relatedPlaylists"]["uploads"]
            recent_videos = get_recent_video_titles(uploads_id)
            channel_name = snippet.get("title", "Creator")

            try:
                draft = generate_personalized_email(channel_name, snippet.get("description", ""), recent_videos)
                send_email(email, draft["subject"], draft["body"])
                save_sent_email(email, channel_name, draft["subject"])
                sent_emails.add(email)
                sent_today += 1
                print(f"[{sent_today}/{DAILY_LIMIT}] Sent to {channel_name} ({email})")

                if sent_today < DAILY_LIMIT:
                    time.sleep(random.randint(30, 75))

            except Exception as e:
                print(f"Skipped {channel_name}: {e}")


if __name__ == "__main__":
    run_daily_outreach()
