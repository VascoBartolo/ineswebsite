Step-by-step: Service Account setup (no OAuth consent needed)

1. Create the Service Account credential

In the Google Cloud Console, with your project selected:

1. Go to APIs & Services → Credentials
2. Click + Create Credentials (top of page)
3. Choose Service account — NOT "OAuth client ID" (that's what triggers the consent screen prompt)
4. Fill in:
  - Service account name: ib-nutricao-calendar (or anything)
  - Service account ID: auto-fills, leave it
  - Description: optional
5. Click Create and continue
6. On "Grant this service account access to project" — skip this, click Continue
7. On "Grant users access to this service account" — skip this too, click Done

You'll land back on the Credentials page and see your new service account listed.

---
2. Download the JSON key

1. Click the service account email you just created (e.g. ib-nutricao-calendar@your-project.iam.gserviceaccount.com)
2. Go to the Keys tab
3. Click Add Key → Create new key
4. Select JSON → click Create
5. A file downloads automatically — this is your credentials.json
6. Move it to D:\Other\ineswebsite\backend\credentials.json

▎ The .gitignore already excludes this file so it won't be committed accidentally.

---
3. Share the nutritionist's Google Calendar with the service account

This is the key step that grants the backend access to her calendar:

1. Open Google Calendar (calendar.google.com) logged in as the nutritionist (or whoever manages her calendar)
2. On the left sidebar, find her calendar → hover → click the three dots → Settings and sharing
3. Scroll to "Share with specific people or groups"
4. Click + Add people
5. Paste the service account email — it looks like:
ib-nutricao-calendar@your-project-id.iam.gserviceaccount.com
5. You can find this exact email on the Credentials page or inside the downloaded JSON under "client_email"
6. Set permissions to "Make changes to events"
7. Click Send

---
4. Get the Calendar ID

While still in Calendar Settings for her calendar:

1. Scroll down to "Integrate calendar"
2. Copy the Calendar ID — it looks like one of:
  - Her Gmail address: ines@gmail.com (if it's the primary calendar)
  - A long string: abc123xyz@group.calendar.google.com (if it's a secondary calendar)

---
5. Configure backend/.env

GOOGLE_CALENDAR_ID=paste_calendar_id_here
GOOGLE_CREDENTIALS_FILE=/app/credentials.json

For local dev (outside Docker), set the path to the actual file:
GOOGLE_CREDENTIALS_FILE=D:/Other/ineswebsite/backend/credentials.json

---
Step-by-step: Google Meet links for online consultations (OAuth)

The service account above can read and write events, but Google does not let a service account create Meet links on a personal Gmail calendar. To create a unique Meet per online consultation, the backend also logs in as Inês's own Google account. Do this once (about 15 minutes); you need Inês signed in at step 4. Use the same Google Cloud project as the service account.

Until these values are set, everything works as before (events are created, just without a Meet). If the token ever stops working, the backend falls back to the service account on its own.

1. Check that the Calendar API is on

1. Open https://console.cloud.google.com and pick the project in the top bar
2. Menu → APIs & Services → Enabled APIs & services: "Google Calendar API" should be listed
3. If it isn't: Library → search "Google Calendar API" → Enable

---
2. Set up the consent screen

1. Menu → Google Auth Platform (older consoles: APIs & Services → OAuth consent screen)
2. If it shows "Get started", fill in:
  - App name: IB Nutrição Marcações
  - User support email: inesbandarranutricao@gmail.com
  - Audience: External
  - Contact email: yours or hers
  - Accept the policy → Create
3. Open Audience → under Publishing status click Publish app → confirm. It must read "In production".

▎ Don't skip step 3. While the app is in "Testing", Google expires the token after 7 days and Meet links silently stop being created. Google will not verify the app; that's fine, since only Inês's own account ever authorizes it. Ignore any "verification" banner.

4. Nothing needs to be added on the Data Access (scopes) page.

---
3. Create the OAuth client

1. Google Auth Platform → Clients (older consoles: APIs & Services → Credentials → + Create credentials → OAuth client ID)
2. Create client:
  - Application type: Web application
  - Name: IB backend Meet
  - Authorized redirect URIs → + Add URI → https://developers.google.com/oauthplayground
3. Click Create, then copy the Client ID and the Client secret right away (or Download JSON). Newer consoles only show the secret once. Keep both in a password manager.

---
4. Get the refresh token (signed in as Inês)

1. Open https://developers.google.com/oauthplayground
2. Click the ⚙️ gear (top right):
  - Tick "Use your own OAuth credentials" and paste the Client ID and Client secret
  - Leave "Access type" on Offline
  - Close the panel
3. On the left, in "Input your own scopes", type:
https://www.googleapis.com/auth/calendar.events
   then click Authorize APIs
4. Sign in with Inês's account (inesbandarranutricao@gmail.com) — the account that owns the calendar, not yours
5. "Google hasn't verified this app" → Advanced → Go to IB Nutrição Marcações (unsafe) → Continue / Allow. Expected: you are the app's owner.
6. Back in the Playground, Step 2 → Exchange authorization code for tokens → copy the Refresh token (starts with 1//)

▎ The refresh token is as sensitive as a password: never paste it in chat, email or the repo.

---
5. Calendar ID

Keep GOOGLE_CALENDAR_ID as it is: it's still her calendar, now accessed as her.

---
6. Optional: a throwaway calendar for a local test

1. In Inês's Google Calendar: + next to "Other calendars" → Create new calendar → "IB Teste"
2. Its Settings → Integrate calendar → copy the Calendar ID
3. Locally, set GOOGLE_CALENDAR_ID to it so test events never land in her real agenda. Delete the calendar afterwards.

---
7. Configure the values

Locally, in backend/.env (gitignored):
GOOGLE_OAUTH_CLIENT_ID=paste_client_id
GOOGLE_OAUTH_CLIENT_SECRET=paste_client_secret
GOOGLE_OAUTH_REFRESH_TOKEN=paste_refresh_token

In production (Azure Container Apps), store the two secrets and point env vars at them:
az containerapp secret set -n ib-backend -g rg-ibnutricao-prod --secrets google-oauth-secret=<client secret> google-oauth-refresh=<refresh token>
az containerapp update -n ib-backend -g rg-ibnutricao-prod --set-env-vars GOOGLE_OAUTH_CLIENT_ID=<client id> GOOGLE_OAUTH_CLIENT_SECRET=secretref:google-oauth-secret GOOGLE_OAUTH_REFRESH_TOKEN=secretref:google-oauth-refresh

Keep credentials.json and the service account: they stay as the fallback.

---
Good to know

- Free Gmail Meet: 1:1 calls have no time limit; calls with 3+ participants are capped at 60 minutes (a parent and child on one device count as one).
- The client is not a guest on the event, so they click "Ask to join" and Inês admits them. She must be signed in as inesbandarranutricao@gmail.com when she opens the Meet.
- If Meet links stop appearing and the logs show "OAuth refresh failed … invalid_grant", the token was revoked: someone removed "IB Nutrição Marcações" at myaccount.google.com → Security → Third-party apps & services, the app went back to Testing, or it sat unused for 6 months. Repeat step 4 and update the google-oauth-refresh secret. Meanwhile bookings, availability and calendar events keep working through the service account, just without Meet.
