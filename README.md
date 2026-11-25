# ClipBot — SypherPK campaign Shorts on autopilot

Runs on GitHub Actions, so your PC can stay off. Costs ₹0.

**How it works**
1. **Make clips** (you run it once): downloads the 3 campaign VODs (Nov 15, only the allowed timestamps), finds hype moments (loudness + speech), has Gemini (free) pick the best ~10 per VOD and write titles, then renders vertical 1080×1920 Shorts with captions. Clips are stored in this repo's "clips" Release.
2. **Schedule today's Shorts** (automatic, 00:30 IST daily): uploads 2 clips to YouTube, scheduled for **07:30 IST** plus a **test slot**. For the first ~week it alternates 03:30 and 22:30 IST, compares the 48-hour views, then keeps the winner. It sends the links to your Telegram.

Every upload follows the campaign rules: #fortnitecreative #uefn in the caption, creator names in the title and on-screen text, English only, no logos added, real footage only.

---

## One-time setup (~30 min)

### 1. New GitHub account + repo
Done.

### 2. Gemini API key (free)
- Go to https://aistudio.google.com/apikey → **Create API key** → copy it.

### 3. YouTube upload access
1. Go to https://console.cloud.google.com → create a project named `clipbot`.
2. Under **APIs & Services → Library**, search **YouTube Data API v3** → **Enable**.
3. Under **APIs & Services → OAuth consent screen**: choose External, give the app a name, and use your email. Add yourself as a test user.
   Then click **Publish app → In production**. If you skip this, the login expires every 7 days. You'll see an "unverified app" warning when you log in. That's fine because it's your own app.
4. Under **Credentials → Create credentials → OAuth client ID → Desktop app** → download the JSON and rename it `client_secret.json`.
5. On your PC, in a terminal:
   ```
   pip install google-auth-oauthlib
   python src/get_token.py client_secret.json
   ```
   Log in with the **Google account that owns your YouTube channel**, click Advanced → Continue past the warning, and tick both permissions. It prints 3 values.

### 4. Telegram alerts
- In Telegram, message **@BotFather** → `/newbot` → copy the token.
- Send your new bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a browser and copy the `"chat":{"id": ...}` number.

### 5. Add secrets
In the repo, go to **Settings → Secrets and variables → Actions → New repository secret** and add:

| Name | Value |
|---|---|
| `GEMINI_API_KEY` | from step 2 |
| `YT_CLIENT_ID` | from step 3 |
| `YT_CLIENT_SECRET` | from step 3 |
| `YT_REFRESH_TOKEN` | from step 3 |
| `TG_BOT_TOKEN` | from step 4 |
| `TG_CHAT_ID` | from step 4 |

### 6. Start it
- Open the **Actions** tab → enable workflows.
- Run **Make clips** → **Run workflow**. Do this soon, because Twitch deletes old VODs. It takes 1–3 hours. When it's done, `queue.json` lists about 30 clips.
- Run **Schedule today's Shorts** once by hand to test it. After that it runs every night by itself.

### 7. Remove the "private" lock (do once, takes a few weeks)
Google keeps videos uploaded by new API apps **private** until the app passes an audit. Apply here: https://support.google.com/youtube/contact/yt_api_form (choose the audit / quota extension form and describe it as a "personal tool that uploads my own Shorts to my own channel").
**Until it's approved:** each scheduled video stays private. When the Telegram alert says it's time, open YouTube Studio on your phone and set it to **Public**.

---

## Your daily 1 minute
When a Short goes public, paste its link into **Content Rewards → SypherPK campaign → Submit clip**. Keep submission manual, because auto-submitting can get your account banned.

## Adding another campaign later
Edit `config.json`: change the `sources` to the new VOD links and timestamps, and update the names, hashtags and tags. Then run **Make clips** again. New clips join the end of the queue.

## Tuning
- `clips_per_source`: how many clips per VOD (default 10)
- `fixed_slot` / `candidate_slots`: times in IST
- Clip length: `clip_min_sec` / `clip_max_sec`
