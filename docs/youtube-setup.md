# YouTube setup

Do steps 1 and 2 once. Do steps 3 to 5 once per channel, one channel at a time. Console and YouTube
pages were checked on December 23, 2026; the sources are at the end.

ContentOS asks for two permissions: upload videos (`youtube.upload`, which also sets thumbnails) and read
your channel (`youtube.readonly`). It cannot edit or publish a video.

## 1. Google Cloud project (once)

Use one project for both channels.

1. Open <https://console.cloud.google.com>, create a project (for example `contentos-prod`).
2. **APIs & Services > Library**: find **YouTube Data API v3** and click **Enable**.
3. Open **Google Auth Platform** and click **Get started**. App name `ContentOS`, your support email,
   audience **External**, your contact email.
   Do **not** use the "Personal mode" quick setup: it only lets the one account that created the app sign in,
   so the second channel could never connect.
4. **Data Access > Add or remove scopes**: add `.../auth/youtube.upload` and `.../auth/youtube.readonly`.
5. **Audience**: click **Publish app** so the status reads **In production**. See "Seven-day expiry" below.
   Do not submit the app for verification. Under 100 users, unverified is allowed.
6. **Clients > Create client**: type **Desktop app**. Download the JSON **now**. Google shows the client
   secret only once; if you lose it, add a new secret on the same client.

## 2. Secrets on the server (once)

```bash
mkdir -p secrets && chmod 700 secrets            # git ignores secrets/
mv ~/Downloads/client_secret_*.json secrets/youtube-client.json
.venv/bin/pip install cryptography
.venv/bin/python -m contentos.youtube keygen > secrets/token.key
chmod 600 secrets/*
export CONTENTOS_YT_CLIENT_SECRETS=$PWD/secrets/youtube-client.json
export CONTENTOS_TOKEN_KEY_FILE=$PWD/secrets/token.key
export DATABASE_URL=...                          # your ContentOS database
.venv/bin/python -m contentos.db migrate
```

Back up `token.key` somewhere that is not the database backup. It encrypts the stored sign-in tokens;
without it every channel has to be connected again. Never paste it or the client JSON into a chat.

## 3. The channel (per channel)

1. Sign in to <https://youtube.com> with that channel's own Google account. Turn on 2-Step Verification.
2. Create the channel: profile picture > **Settings > Add or manage channel(s) > Create a channel**.
   A Brand Account channel (a name other than yours, with more than one manager) works too.
3. Verify it by phone at <https://www.youtube.com/verify>. Without this, custom thumbnails and videos over
   15 minutes are refused. One phone number can verify 2 channels a year.
4. Check Studio opens for the channel: <https://studio.youtube.com>.

## 4. Connect it (per channel)

The command listens on `127.0.0.1:8765` for Google's answer. If ContentOS runs on a server, first open a
tunnel from your computer and run the command inside that SSH session:

```bash
ssh -L 8765:127.0.0.1:8765 you@your-server
```

Then:

```bash
.venv/bin/python -m contentos.youtube connect --channel "Your brand name" --google-account owner@gmail.com
```

1. Open the printed URL in a browser signed in to that Google account only (a separate browser profile
   per channel avoids mistakes).
2. Pick the account, then the channel if Google offers a list.
3. On "Google hasn't verified this app": **Advanced > Go to ContentOS (unsafe)**. It is your own app.
4. Tick **both** permissions and allow.
5. Back in the terminal, check the channel title and ID, then type `y`. This also records your consent to
   automated unlisted uploads and thumbnails.

The command refuses a Google account or YouTube channel that already belongs to another brand, and refuses
to move a brand to a different channel.

`--channel` must match the brand name ContentOS already uses; a new name creates a new channel row.

## 5. Check it

```bash
.venv/bin/python -m contentos.youtube check      # "Your brand name: ok" or RECONNECT
```

A new channel uploads at most one video a day. To get an episode and its Short on the same day, raise it:

```sql
UPDATE channels SET max_uploads_per_day = 2 WHERE brand_name = 'Your brand name';
```

Uploads are also spaced 30 minutes apart across channels (`CONTENTOS_UPLOAD_GAP_MINUTES`).

## Seven-day expiry

While the app's status is **Testing**, Google expires each authorization, including its refresh token,
7 days after consent. The fix is step 1.5: publish the app (**In production**), then run `connect` again for
every channel connected while it was in Testing. Publishing does not extend an old token.

A published app can still lose a token if:

- you remove ContentOS at <https://myaccount.google.com/permissions>;
- the token goes unused for six months (`check` uses it);
- more than 100 tokens are issued for one account and client;
- the OAuth client itself is unused for six months, when Google deletes it (you get a warning email first).

When that happens the channel's uploads wait, an alert is raised, and nothing is lost. Run `connect` again.
Other channels keep going.

## If an upload is held as "unclear"

This means the last part of a file was sent but YouTube's answer was lost and the video cannot be found.
ContentOS will never upload it again on its own. Look in Studio > Content, then run one of:

```bash
.venv/bin/python -m contentos.youtube resolve <video-id> --youtube-id <id-from-studio>
.venv/bin/python -m contentos.youtube resolve <video-id> --not-uploaded
```

Use `--not-uploaded` only if you are sure it is not there, or you will get a duplicate.

## Sources

- [Publishing status, test users, Personal mode](https://support.google.com/cloud/answer/15549945)
- [When verification is not needed](https://support.google.com/cloud/answer/13464323)
- [OAuth clients, one-time secret, inactive clients](https://support.google.com/cloud/answer/15549257)
- [OAuth for desktop apps](https://developers.google.com/identity/protocols/oauth2/native-app)
- [Why refresh tokens stop working](https://developers.google.com/identity/protocols/oauth2#expiration)
- [Create a channel](https://support.google.com/youtube/answer/1646861)
- [Verify your channel](https://support.google.com/youtube/answer/171664)
- [Quota](https://developers.google.com/youtube/v3/determine_quota_cost)
