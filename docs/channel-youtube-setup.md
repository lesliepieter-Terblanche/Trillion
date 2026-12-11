# Channel Studio — one-time Google (YouTube) setup

Everything here is free. You do this once so Trillion can upload and schedule videos on your channel.

## 1. Create a Google Cloud project
- Go to https://console.cloud.google.com and sign in with the Google account that owns your YouTube channel.
- Top bar → project picker → **New Project** → name it (e.g. "Channel Studio") → Create.

## 2. Enable the YouTube Data API v3
- **APIs & Services → Library** → search **YouTube Data API v3** → **Enable**.

## 3. Configure the OAuth consent screen
- **APIs & Services → OAuth consent screen** → User type **External** → Create.
- App name + your email where asked. Save and continue through the steps.
- On **Test users**, add your own Google address. Leaving the app in "Testing" is fine — it means no Google
  verification is needed, and your own account can still use it.

## 4. Create a Desktop OAuth client
- **APIs & Services → Credentials → Create credentials → OAuth client ID**.
- Application type **Desktop app** → Create → **Download JSON**.

## 5. Put the file where Trillion can see it
- Rename the downloaded file to **client_secret.json**.
- Put it in Trillion's **channel** folder (in Trillion: Files → channel). That's it.

## First upload
The first time you confirm an upload, Trillion opens your browser to sign in once and approve access. After
that the token is saved locally (youtube_token.json) and uploads just work — no sign-in again.

## Notes
- Uploads are always **private with a scheduled publish time (publishAt)**, so YouTube posts them at your
  chosen time even if your PC is off. Nothing goes public without your confirmation.
- Free-tier YouTube API quota is about 6 uploads/day — plenty for one channel.
