# News Desk

Your news, local → Louisiana → U.S. → world, grouped across left, center and right outlets, plus a **Law Watch**
for employment, construction and insurance law (Louisiana → Federal → Tennessee → Alabama → Mississippi).

* **Morning Briefing** email every day at 6:30 AM Central (the last 24 hours)
* **Week in Review** email every Monday at 7:00 AM Central (the previous 7 days)

There are two ways to run it. Use one, not both, or you'll get every email twice.

## A. On the web with GitHub (works on your phone, PC can be off)

GitHub's free servers update the news about every 30 minutes, send the emails, and publish the dashboard at
`https://YOUR-USERNAME.github.io/news-desk/`. On your phone, open that address and choose **Add to Home Screen**.
It then opens like an app.

1. **Create a free account** at <https://github.com>, if you don't have one.
2. **Create the repository.** Click **+ → New repository**, name it `news-desk`, choose **Public** (needed for free
   hosting), and click **Create repository**.
3. **Upload the files.** On the new repository's page, click **uploading an existing file**. Open the
   `upload-to-github` folder, select everything inside it (Ctrl+A), drag it onto the page, and click **Commit changes**.
   Then check that a `.github` folder appears in the file list. If it doesn't, click **Add file → Create new file**,
   type `.github/workflows/update.yml` as the name, paste in the contents of that file, and commit.
4. **Turn on the website.** Go to **Settings → Pages**, and under *Build and deployment → Source* choose **GitHub Actions**.
5. **Add your email settings as secrets.** These are encrypted, and nobody can see them, not even on the public repository.
   Go to **Settings → Secrets and variables → Actions → New repository secret** and add three:
   | Name | Value |
   |---|---|
   | `SMTP_USER` | the Gmail address that sends the emails |
   | `SMTP_PASSWORD` | the 16-character Google App Password |
   | `EMAIL_TO` | where the emails should go (separate several with commas) |
6. **Run it the first time.** Go to **Actions → Update News Desk → Run workflow**. After about 2 minutes your site is live
   at the address shown in the run, also listed under **Settings → Pages**. After that it updates by itself.

Notes:
* To change settings later, edit `config.json` or `feeds.json` right on GitHub (click the file, then the pencil icon).
* The site is public but unlisted: only people with the address will find it. It shows only public news, and never
  your email address or password.
* GitHub sometimes starts scheduled runs 5–20 minutes late, so an email can arrive a bit after its set time.
* If a run fails, GitHub emails you. Look under the **Actions** tab to see why.

## B. On this PC only

Needs only Python 3 (already on this PC). No extra packages.
The dashboard is at <http://127.0.0.1:8765/> and refreshes every hour.

### Set up email (Gmail), about 3 minutes

1. Turn on 2-Step Verification for your Google account if it isn't on already.
2. Go to <https://myaccount.google.com/apppasswords>, create an app password named "News Desk", and copy the 16 characters.
3. Put them in `config.local.json` (a private file that's never uploaded):
   ```json
   {"email": {"smtp_user": "yourname@gmail.com", "smtp_password": "abcd efgh ijkl mnop", "to": ["yourname@gmail.com"]}}
   ```
4. In the dashboard, open **Email Digests** and click **Send now** to test it.

### Install it so it runs all the time

From this folder, in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

This starts News Desk quietly every time you sign in, adds a **News Desk** shortcut to your Desktop, and opens the
dashboard. The PC has to be on (and awake) for the hourly refresh and the emails. If it's asleep at 6:30, the
briefing goes out when it wakes, up to 6 hours late. For the weekly review the limit is 12 hours.

## Changing things

| Want to… | Edit |
|---|---|
| Change email times or days, or turn a digest off | `config.json` → `daily_digest` / `weekly_digest` |
| Add, remove or re-rate a news source | `feeds.json` → `news` (set `"enabled": false` to mute one) |
| Adjust Law Watch searches or keywords | `feeds.json` → `law` |
| Track official bill status in each legislature | Get a free key at <https://legiscan.com/legiscan>. On GitHub, add it as a `LEGISCAN_API_KEY` secret. On the PC, put it in `config.local.json` → `legiscan_api_key` |

On the PC, changes are picked up within a minute. On GitHub, they apply at the next run.

## How the balance works

Every source has an approximate perspective label (Left, Lean Left, Center, Lean Right, Right, plus Local, Official
and Trade), based on public media-bias ratings. Articles about the same event are grouped into one story, and every
outlet covering it is shown as a colored tag, so you can open the different versions side by side. Stories covered
across the spectrum rank higher. A headline from a Center or wire source is preferred. Stories covered only by one
side get a ⚠ note. The labels are judgment calls, so change them in `feeds.json` if you disagree.

## Where the Law Watch comes from

* **Federal Register API**: official final and proposed federal rules (DOL, OSHA, EEOC, NLRB, and insurance and construction rules), with effective dates and comment deadlines.
* **Trade and legal press**: Insurance Journal, Construction Dive and HR Dive, filtered to legal and regulatory stories and tagged by state.
* **News searches** for each state and topic, filtered so the headline must name the state and the topic.
* **LegiScan** (optional): actual bills and their latest legislative action.

Files: `newsdesk.py` (PC app, scheduler, web server), `build_site.py` (the GitHub run),
`.github/workflows/update.yml` (the GitHub schedule), `fetcher.py`, `analysis.py`, `digest.py`, `storage.py`,
`settings.py`, `static/` (dashboard). Data and logs are in `data/`.
