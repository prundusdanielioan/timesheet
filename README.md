# Timesheet App

A local web application to automate timesheet logging with **Azure DevOps** integration, **PDF export**, **OneDrive local synchronization**, **PDF merging**, and **macOS Outlook desktop email integration**.

Built with Flask + SQLite for personal use.

## Features

- **Tasks from git** — "Auto-Fetch for this day" lists the tickets you worked on that day: ticket ids from your own commits (by author date; PR merge commits ignored) and from branches you had checked out for at least 15 minutes, in any worktree of the repos in `GIT_REPO_PATHS`. Titles come from Azure DevOps. It only fills the form; nothing is saved until you click Save. With no git activity today it falls back to your tickets in the "Engineering (PR)" board column.
- **Scheduled publishing** — A ticket with a one-time Claude scheduled task (e.g. `pr-8288-…`, which re-dates, pushes and opens the PR) counts on the day that task runs: earlier days (up to 14) leave it out, and the run day includes it even without a commit that day. Ticket ids are read from the task id. The schedule comes from the Claude desktop app's `scheduled-tasks.json` (override with `SCHEDULED_TASKS_FILE`).
- **Azure DevOps Auth** — Uses `AZURE_PAT_TOKEN`, and when that is missing or expired, a token from `az login` (`az account get-access-token`).
- **Smart Append** — Fetching tasks appends only tickets whose id is not in the text yet, so your edits survive.
- **Daily Logging** — Log hours, tasks, and auto-calculate payment based on a configurable hourly rate.
- **Edit Logs** — Click "Edit" on any entry, or any day in the calendar, to load it into the form with its saved hours, payment and tasks.
- **Missing Days** — Past working days with no entry are highlighted in the calendar; "Completează zile lipsă" fills them with 8h, the rate for that date and the tasks of the previous logged day.
- **PDF Export** — Generate a clean PDF timesheet for the selected month, named `Timesheet {Company} {Month Year}.pdf`. Uses macOS Arial so names like Ć or ș print correctly (falls back to Latin-1 Helvetica elsewhere).
- **Local OneDrive Sync** — Automatically saves copies of generated/merged PDFs to a configured local OneDrive path (which syncs to the cloud in the background).
- **Glue PDFs Together** — Merges multiple PDFs (such as invoices, receipts, or attachments) with or without your monthly timesheet into a single PDF.
- **macOS Outlook Email Integration** — Opens the merged documents as a draft in your local **Microsoft Outlook** desktop client on macOS, ready to review and send (supports multiple recipient addresses). Tick "Trimite direct" to send without the draft.
- **Database Backup** — After every save, delete or fill, a dated copy of `timesheet.db` is written to `BACKUP_DIR` (default `LOCAL_EXPORT_DIR/timesheet-backups`); the last 30 days are kept.
- **Month Navigation** — Browse between months with ◀ / ▶ arrows.
- **Romanian Holidays** — Visual calendar with national holidays (including Orthodox Easter calculation).
- **Working Days Counter** — Counts weekdays as working days, public holidays included unless `COUNT_HOLIDAYS_AS_WORKING_DAYS=false`.
- **Monthly Summary & Progress** — Dashboard banner with color-coded stats: days (blue), hours (purple), total EUR (green), and earnings progress bar.
- **Modern UI** — Glassmorphism dark theme with responsive layout and global top alerts.

## Setup

### 1. Clone & Install

```bash
git clone https://github.com/prundusdanielioan/timesheet.git
cd timesheet
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure Environment

Create a `.env` file in the project root:

```env
AZURE_ORGANIZATION=YourOrg
AZURE_PROJECT=YourProject
AZURE_PAT_TOKEN=your_personal_access_token
AZURE_EMAIL=your.email@company.com
CONSULTANT_NAME=Your Name
HOURLY_RATE=35
COMPANY_NAME=Your Company SRL
LOCAL_EXPORT_DIR="/Users/yourusername"
DEFAULT_RECIPIENT_EMAILS="client1@example.com, accounting@example.com"
```

| Variable | Description |
|----------|-------------|
| `AZURE_ORGANIZATION` | Your Azure DevOps organization name |
| `AZURE_PROJECT` | The project to fetch tasks from |
| `AZURE_PAT_TOKEN` | Personal Access Token ([create one here](https://dev.azure.com/_usersSettings/tokens)) |
| `AZURE_EMAIL` | Your email in Azure DevOps |
| `CONSULTANT_NAME` | Your name (appears on PDF exports and in email bodies) |
| `HOURLY_RATE` | Rate per hour in EUR |
| `COMPANY_NAME` | Company name (used in PDF export filename and email subject) |
| `LOCAL_EXPORT_DIR` | Optional. Path to save copies of your PDFs (e.g. your local OneDrive directory) |
| `DEFAULT_RECIPIENT_EMAILS` | Optional. Comma-separated list of default emails to pre-populate in the UI |
| `GIT_REPO_PATHS` | Optional. Comma-separated git repositories to read your daily ticket activity from, e.g. `~/PhpstormProjects/Ongedo` |
| `SCHEDULED_TASKS_FILE` | Optional. Path to the Claude desktop app's `scheduled-tasks.json` (found automatically under `~/Library/Application Support/Claude`) |
| `HOURLY_RATE_HISTORY` | Optional. JSON map of start date → hourly rate, e.g. `'{"2026-01-01": 35}'` |
| `COUNT_HOLIDAYS_AS_WORKING_DAYS` | Optional, default `true`. Set to `false` to leave Romanian public holidays out of the working days, the estimate and the missing days |
| `BACKUP_DIR` | Optional. Folder for the daily database copies (default `LOCAL_EXPORT_DIR/timesheet-backups`; no backup when neither is set) |
| `TIMESHEET_DB_PATH` | Optional. Use another SQLite file instead of `timesheet.db` (handy for trying things on a copy) |

### 3. Initialize Database

```bash
python init_db.py
```

### 4. Run

#### Option A: Electron Desktop App (Recommended)
```bash
npm install
npm start
```

#### Option B: Web Browser Mode
```bash
python app.py
```
Open **http://127.0.0.1:5000** in your browser.

## Tech Stack

| Component | Technology |
|-----------|------------|
| Backend | Flask (Python) |
| Database | SQLite |
| PDF Export | fpdf2 |
| PDF Merger | pypdf |
| Frontend | HTML / CSS / JS |
| Design | Glassmorphism, Inter font |
| API | Azure DevOps REST API |
| Automation | macOS AppleScript (osascript) for local Outlook |
| Holidays | Custom Orthodox Easter calculator |

## Project Structure

```
timesheet/
├── app.py              # Flask app entry point & routes
├── db.py               # SQLite connection helper
├── pdf_service.py      # Timesheet PDF generation logic (FPDF)
├── outlook_service.py  # macOS Outlook AppleScript sender
├── azure_service.py    # Azure DevOps API integration
├── holidays_ro.py      # Romanian holidays & Easter calc
├── init_db.py          # Database initialization script
├── requirements.txt    # Python dependencies
├── .env                # Config (git-ignored)
├── timesheet.db        # SQLite database (git-ignored)
├── static/
│   └── style.css       # Glassmorphism dark theme
└── templates/
    └── index.html      # Dashboard UI
```

## Notes

- `.env` and `*.db` are excluded from git via `.gitignore`.
- Intended for **local use only** — no authentication implemented.
- Outlook integration runs via AppleScript (`osascript`). The first time you use the email option, macOS will prompt you to authorize Terminal/Python to control Microsoft Outlook.
- PDF export includes all logged days for the selected month with per-task line breaks.
