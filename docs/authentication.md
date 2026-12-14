# Authentication

Sending mail and reading Google Sheets both use one OAuth token,
`token.json`, stored in the **project root**. The OAuth client you download
from Google Cloud is `credentials.json`, also in the project root. Neither is
tied to a job folder, and both are found regardless of the directory you run
the command from.

## Step-by-Step: Getting Your `credentials.json`

1. **Go to the Google Cloud Console**
   Visit [console.cloud.google.com](https://console.cloud.google.com) and
   create a new project (or select an existing one).

2. **Enable the required APIs**
   Go to **APIs & Services > Library** and enable both:
   - **Gmail API**
   - **Google Sheets API**

3. **Create an OAuth consent screen**
   Go to **APIs & Services > OAuth consent screen**.
   - Choose **External** user type, click **Create**.
   - Fill in the **App name**, **User support email**, and **Developer contact
     information**.
   - Click **Save and Continue** through the scopes and test users pages (you
     don't need to add any scopes here — they're requested at runtime).
   - You can set the **Publishing status** to **Testing** for personal use.

4. **Create an OAuth client ID**
   Go to **APIs & Services > Credentials**.
   - Click **+ Create Credentials > OAuth client ID**.
   - Choose **Desktop application** as the application type (not "Web
     application").
   - Give it a name and click **Create**.
   - A dialog appears with your client ID and client secret — click
     **Download JSON**.

5. **Place the downloaded file**
   Rename it to `credentials.json` and place it in the project root, next to
   `main.py`. Your file should look like
   [`credentials.example.json`](../credentials.example.json) with the
   `"installed"` key:

   ```json
   {
     "installed": {
       "client_id": "...apps.googleusercontent.com",
       "client_secret": "...",
       "redirect_uris": ["http://localhost", "http://localhost:8080"]
     }
   }
   ```

6. **First run — authorize**
   CSV `--dry-run` and `--preview` need no auth. The browser sign-in appears
   the first time you read a Google Sheet or send mail, for example:

   ```bash
   python main.py jobs/examples/sheets --dry-run
   ```

   Sign in and grant consent. After approval, `token.json` is saved in the
   project root and reused on later runs. `python main.py --check` verifies the
   files and reports any job-specific problems.

## Using a Different Google Account

The code is not tied to the chapter account — the token decides who sends.
To use another account:

1. Delete the existing `token.json` (it is per checkout, not per job).
2. Use that account's OAuth client as `credentials.json`, or reuse the same
   Cloud project and add the account as a test user.
3. Set `sender_email` / `sender_name` (in `defaults.json` or the job config)
   and adjust the org/signature values in `defaults.json`.
4. Run any command that authenticates and sign in as that account.

The From address must be the signed-in account or a "Send as" alias it owns;
otherwise Gmail rejects or rewrites the sender.

## Troubleshooting

- **`redirect_uri_mismatch` (Error 400)**:
  Make sure `credentials.json` uses the **Desktop application** type
  (`"installed"` key, not `"web"`). If you accidentally created a "Web
  application" OAuth client, delete it and create a Desktop one instead, or add
  `http://localhost:8080` to the **Authorized redirect URIs** of your existing
  Web client.

- **Token expired or revoked**:
  Delete `token.json` and rerun — the script will prompt for consent again.

- **Access blocked / app not verified**:
  The app is in **Testing** mode, so only test users you add on the OAuth
  consent screen can sign in. If you get this error, go to **OAuth consent
  screen** and add your email under **Test users**.
