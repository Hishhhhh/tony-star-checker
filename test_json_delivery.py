import io
import json
import os
import re
import socket
import sys
import time
from datetime import datetime
import requests
import urllib3.util.connection as urllib3_cn
import yt_dlp

# Force IPv4
def allowed_gai_family():
    return socket.AF_INET

urllib3_cn.allowed_gai_family = allowed_gai_family

DISCORD_WEBHOOK_URL = os.environ.get("TEST_DISCORD_WEBHOOK_URL")

def get_unix_timestamp(time_val):
    if not time_val:
        return int(time.time())
    if isinstance(time_val, (int, float)):
        return int(time_val)
    try:
        dt = datetime.fromisoformat(str(time_val).replace("Z", "+00:00"))
        return int(dt.timestamp())
    except Exception:
        return int(time.time())

def download_reel_with_ytdlp(url, output_filename="reel.mp4"):
    ydl_opts = {
        'format': 'best[ext=mp4]/best',
        'outtmpl': output_filename,
        'quiet': True,
        'no_warnings': True,
        'max_filesize': 24 * 1024 * 1024  # Cap download at 24 MB
    }
    try:
        print(f"Attempting video download via yt-dlp for: {url}")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        if os.path.exists(output_filename) and os.path.getsize(output_filename) > 0:
            return output_filename
    except Exception as e:
        print(f"yt-dlp download failed: {e}")
    return None

def download_soundcloud_with_ytdlp(url, output_base="temp_sc_track"):
    ydl_opts = {
        "format": "bestaudio[ext=m4a]/bestaudio/best",
        "outtmpl": f"{output_base}.%(ext)s",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "max_filesize": 24 * 1024 * 1024,  # Stay under Discord's 25 MB limit
    }
    try:
        print(f"Attempting SoundCloud audio download via yt-dlp for: {url}")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            downloaded_file = ydl.prepare_filename(info)
            title = info.get("title") or "soundcloud_track"
            # Clean filename for Discord attachment
            safe_title = re.sub(r'[\\/*?:"<>|]', "", title).strip() or "soundcloud_track"
            ext = os.path.splitext(downloaded_file)[1] or ".m4a"
            if os.path.exists(downloaded_file) and os.path.getsize(downloaded_file) > 0:
                return downloaded_file, f"{safe_title}{ext}"
    except Exception as e:
        print(f"SoundCloud yt-dlp download failed: {e}")
    return None, None

def fetch_post_image(post_data, post_text, headers):
    media = post_data.get("media") or []
    first_media = media[0] if (isinstance(media, list) and len(media) > 0 and isinstance(media[0], dict)) else {}
    user_data = post_data.get("user") or {}

    candidates = [
        first_media.get("thumbnail"),
        first_media.get("largeUrl"),
        first_media.get("originalUrl"),
        post_data.get("imageUrl"),
        post_data.get("image"),
    ]

    is_pfp_update = "profile picture" in post_text.lower() or "profile photo" in post_text.lower()
    if is_pfp_update:
        candidates.extend([
            user_data.get("profilePic"),
            user_data.get("profile_picture"),
            post_data.get("profilePicture"),
        ])

    image_url = None
    for candidate in candidates:
        if candidate and isinstance(candidate, str):
            candidate_clean = candidate.strip()
            if "fbcdn.net" in candidate_clean or any(ext in candidate_clean.lower() for ext in [".jpg", ".jpeg", ".png", ".webp"]):
                image_url = candidate_clean
                break

    if not image_url:
        return None, None

    download_headers = {
        **headers,
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    }
    urls_to_try = [image_url]
    alt_url = re.sub(r"https://scontent\.[^/]+\.fbcdn\.net", "https://scontent.xx.fbcdn.net", image_url)
    if alt_url != image_url:
        urls_to_try.append(alt_url)

    for attempt_url in urls_to_try:
        try:
            print(f"Downloading image asset: {attempt_url[:60]}...")
            img_res = requests.get(attempt_url, headers=download_headers, timeout=20)
            if img_res.status_code == 200 and len(img_res.content) > 0:
                return img_res.content, urls_to_try[-1]
            else:
                print(f"Image download returned HTTP {img_res.status_code}")
        except Exception as err:
            print(f"Image download error on {attempt_url[:45]}...: {err}")

    return None, urls_to_try[-1]

def is_profile_pic_update(post_data, post_text):
    if "profile picture" in post_text.lower() or "profile photo" in post_text.lower():
        return True

    media = post_data.get("media") or []
    first_media = media[0] if (isinstance(media, list) and len(media) > 0 and isinstance(media[0], dict)) else {}
    thumb_url = str(first_media.get("thumbnail") or "")

    # Meta's CDN tag _nc_sid=6ee11a specifically denotes the Profile Pictures album
    if "_nc_sid=6ee11a" in thumb_url:
        return True

    # Check if the post's image filename matches the user's current profilePic filename
    user_data = post_data.get("user") or {}
    pfp_url = str(user_data.get("profilePic") or "")
    pfp_match = re.search(r"/(\d+_\d+_\d+_n\.)", pfp_url)
    if pfp_match and pfp_match.group(1) in thumb_url:
        return True

    return False

def send_to_discord(post_data):
    if not DISCORD_WEBHOOK_URL:
        print("Error: Webhook URL secret not set.")
        return

    post_time = post_data.get("time") or post_data.get("timestamp")
    unix_time = get_unix_timestamp(post_time)

    post_url = post_data.get("url") or post_data.get("postUrl") or ""
    post_text = post_data.get("text") or post_data.get("postText") or ""

    is_pfp = is_profile_pic_update(post_data, post_text)

    if is_pfp:
        content_lines = [
            "------------------------------------",
            f"**PROFILE PHOTO UPDATED:** <t:{unix_time}:f> (<t:{unix_time}:R>)",
            "",
            f"<{post_url}>",
        ]
        if post_text.strip():
            content_lines.extend(["", post_text])
        content_lines.append("\u200b")
    else:
        content_lines = [
            "------------------------------------",
            f"**POSTED:** <t:{unix_time}:f> (<t:{unix_time}:R>)",
            "",
            f"<{post_url}>",
            "",
            post_text,
            "\u200b",
        ]
    content = "\n".join(content_lines)

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    }

    media = post_data.get("media") or []
    first_media = media[0] if (isinstance(media, list) and len(media) > 0 and isinstance(media[0], dict)) else {}

    is_reel_or_video = (
        "reel" in post_url.lower() 
        or first_media.get("__typename") == "Video"
        or post_data.get("videoUrl")
    )

    sc_match = re.search(r"(https?://(?:www\.|m\.|on\.)?soundcloud\.com/[^\s<>\"')]+)", f"{post_text} {post_url}")
    sc_url = sc_match.group(1) if sc_match else None

    # BRANCH 1: Video / Reel (+ optional SoundCloud audio if combined size < 24 MB)
    if is_reel_or_video and post_url:
        video_file = download_reel_with_ytdlp(post_url, "temp_reel.mp4")
        if video_file:
            audio_file, display_filename = (None, None)
            if sc_url:
                audio_file, display_filename = download_soundcloud_with_ytdlp(sc_url)
            try:
                vid_size = os.path.getsize(video_file)
                aud_size = os.path.getsize(audio_file) if audio_file else 0
                file_size_mb = vid_size / (1024 * 1024)
                print(f"Downloaded video successfully ({file_size_mb:.2f} MB). Uploading to Discord...")
                payload = {"content": content}

                with open(video_file, "rb") as vf:
                    files = {
                        "payload_json": (None, json.dumps(payload), "application/json"),
                        "files[0]": ("reel.mp4", vf, "video/mp4"),
                    }
                    if audio_file and (vid_size + aud_size) < 24 * 1024 * 1024:
                        mime_type = "audio/mp4" if display_filename.endswith(".m4a") else "audio/mpeg"
                        with open(audio_file, "rb") as af:
                            files["files[1]"] = (display_filename, af, mime_type)
                            res = requests.post(DISCORD_WEBHOOK_URL, files=files, timeout=90)
                    else:
                        res = requests.post(DISCORD_WEBHOOK_URL, files=files, timeout=90)

                print(f"Direct Discord upload (playable video): status {res.status_code}")
                if os.path.exists(video_file):
                    os.remove(video_file)
                if audio_file and os.path.exists(audio_file):
                    os.remove(audio_file)
                if res.status_code in [200, 204]:
                    return
            except Exception as err:
                print(f"Discord video upload error: {err}")
                if os.path.exists(video_file):
                    os.remove(video_file)
                if audio_file and os.path.exists(audio_file):
                    os.remove(audio_file)

    # Fetch image bytes (if the post has a photo) so SoundCloud + Photo can share one message
    img_bytes, fallback_img_url = fetch_post_image(post_data, post_text, headers)

    # BRANCH 2: SoundCloud Audio (+ optional Photo in the exact same Discord post)
    if sc_url:
        audio_file, display_filename = download_soundcloud_with_ytdlp(sc_url)
        if audio_file:
            try:
                file_size_mb = os.path.getsize(audio_file) / (1024 * 1024)
                print(f"Downloaded SoundCloud track ({file_size_mb:.2f} MB). Uploading to Discord...")
                mime_type = "audio/mp4" if display_filename.endswith(".m4a") else "audio/mpeg"

                payload = {"content": content}
                if img_bytes:
                    payload["embeds"] = [{"image": {"url": "attachment://post_image.jpg"}}]
                elif fallback_img_url:
                    payload["embeds"] = [{"image": {"url": fallback_img_url}}]

                with open(audio_file, "rb") as af:
                    files = {
                        "payload_json": (None, json.dumps(payload), "application/json"),
                        "files[0]": (display_filename, af, mime_type),
                    }
                    if img_bytes:
                        files["files[1]"] = ("post_image.jpg", io.BytesIO(img_bytes), "image/jpeg")

                    res = requests.post(DISCORD_WEBHOOK_URL, files=files, timeout=90)

                print(f"Direct Discord upload (playable audio{' + image' if img_bytes else ''}): status {res.status_code}")
                if os.path.exists(audio_file):
                    os.remove(audio_file)
                if res.status_code in [200, 204]:
                    return
            except Exception as err:
                print(f"Discord audio upload error: {err}")
                if os.path.exists(audio_file):
                    os.remove(audio_file)

    # BRANCH 3: Photo-only post (or fallback if SoundCloud download failed)
    if img_bytes:
        payload = {
            "content": content,
            "embeds": [{"image": {"url": "attachment://post_image.jpg"}}],
        }
        files = {
            "payload_json": (None, json.dumps(payload), "application/json"),
            "files[0]": ("post_image.jpg", io.BytesIO(img_bytes), "image/jpeg"),
        }
        res = requests.post(DISCORD_WEBHOOK_URL, files=files, timeout=30)
        print(f"Direct Discord upload (image/thumbnail): status {res.status_code}")
        return
    elif fallback_img_url:
        payload = {
            "content": content,
            "embeds": [{"image": {"url": fallback_img_url}}],
        }
        res = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=30)
        print(f"Direct Discord upload (image URL embed): status {res.status_code}")
        return

    # BRANCH 4: Plain text fallback
    payload = {"content": content}
    res = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=30)
    print(f"Direct Discord upload (plain text): status {res.status_code}")

if __name__ == "__main__":
    raw_input = os.environ.get("POST_JSON_DATA", "").strip()
    if not raw_input and len(sys.argv) > 1:
        raw_input = sys.argv[1].strip()

    if not raw_input:
        print("Error: No JSON data provided.")
        sys.exit(1)

    try:
        decoder = json.JSONDecoder()
        pos = 0
        posts = []
        while pos < len(raw_input):
            # Skip whitespace or stray commas between pasted objects
            while pos < len(raw_input) and raw_input[pos] in " \t\r\n,":
                pos += 1
            if pos >= len(raw_input):
                break
            obj, pos = decoder.raw_decode(raw_input, pos)
            if isinstance(obj, list):
                posts.extend(obj)
            else:
                posts.append(obj)

        print(f"Loaded {len(posts)} post(s) to deliver...")
        for i, post in enumerate(posts, 1):
            print(f"--- Delivering post {i}/{len(posts)} ---")
            send_to_discord(post)
            if i < len(posts):
                time.sleep(2)
    except Exception as e:
        print(f"JSON Parsing Error: {e}")
        sys.exit(1)
