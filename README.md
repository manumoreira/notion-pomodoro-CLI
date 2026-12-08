# 🍅 Notion Pomodoro CLI

A lightweight, beautiful Command Line Interface (CLI) Pomodoro timer built in Python with `typer`, `rich`, and `notion-client`. It tracks your focus sessions with terminal progress bars and automatically logs completed work blocks directly to your Notion database.

---

## ✨ Features

- **Visual Terminal Timer**: Rich live display with real-time countdown, animated progress bar, cycle indicators, and session stats.
- **Automatic Notion Logging**: Prompts for task name/tags upon completion and creates structured entries in your Notion database.
- **Configurable Durations**: Default 25 min work, 5 min short break, 15 min long break, and a long break every 4 pomodoros (all customizable via flags or config).
- **Interactive Controls**: Press `Ctrl+C` at any time to pause, resume, finish early (logging actual time worked), or skip breaks.
- **Audio & Terminal Notifications**: Terminal audio chime and prominent completion alert panels right in the console (optional desktop notifications via `--os-notify`).
- **Direct Logging**: Manually log sessions anytime with `pomodoro log`.
- **Flexible Notion Schema**: Automatically resolves common column names (`Task`/`Name`, `Date`, `Duration`, `Tags`/`Category`, `Status`).

---

## 📋 Notion Database Setup

### Your Database Properties
The CLI is designed to work seamlessly with your existing Notion Task database:

| Property Name | Property Type | Description | Required? |
| :--- | :--- | :--- | :--- |
| **Task** *(or Name)* | `title` | Task description or name | **Yes** |
| **Status** | `status` or `select` | Task status (e.g. `In Progress`, `Done`) | Optional |
| **Project/client** | `select`, `multi_select`, `relation` | Project or client category | Optional |
| **Deadline** | `date` | Target due date (*preserved, never overwritten*) | Optional |
| **Parent item** | `relation` | Sub-item parent relation (*preserved*) | Optional |
| **Pomodoros** *(or 🍅)* | `number` | Counter incremented with every completed Pomodoro (+1) | **Recommended** |
| **Time Spent (min)** | `number` | Total minutes accumulated on this task (+25m) | **Recommended** |
| **Date** | `date` | Optional last worked timestamp (distinct from `Deadline`) | Optional |

---

## 🔒 Security & Credentials (For Users & Contributors)

### ⚠️ Never Commit Secrets
This repository is configured to protect your sensitive credentials:
- All `.env`, `*.env`, `.env.*`, `*.key`, `*.pem`, `token.json`, and `credentials.json` files are **ignored by Git** in `.gitignore`.
- **Never commit your personal Notion API key (`ntn_...` or `secret_...`) or Database ID** to version control.
- Only the sanitized template file [`.env.example`](.env.example) should be committed to Git.

---

## 🚀 Installation & Setup (Using `venv`)

### 1. Activate Virtual Environment
```bash
source venv/bin/activate
# or
source .venv/bin/activate
```

### 2. Configure Credentials

#### Method A: Interactive Wizard (Recommended)
Run the guided setup:
```bash
pomodoro init
```
*Prompts for your Notion API Key and Database ID/URL, validates the connection with Notion, and automatically saves your configuration to a protected local `.env`.*

#### Method B: Manual Configuration with `.env.example`
1. Copy the example template:
   ```bash
   cp .env.example .env
   ```
2. Edit `.env` and fill in your values:
   ```env
   NOTION_API_KEY=secret_your_notion_api_key_here
   NOTION_DATABASE_ID=your_32_character_database_id_here
   ```

#### Method C: Global System Configuration (For Any Directory)
If you want to use the CLI from anywhere on your system without local project files:
```bash
pomodoro init --global
```
*Stores credentials securely in your home directory at `~/.config/notion-pomodoro/.env`.*

#### 🔑 How to Get Your Notion Credentials:
1. Go to [Notion Integrations](https://www.notion.so/profile/integrations) and click **"+ New integration"**.
2. Copy the **Internal Integration Secret** (`secret_...` or `ntn_...`).
3. In Notion, open your database page, click the `...` menu (top right) ➔ **Connections** ➔ add your integration.
4. Copy your **Database ID** (the 32-character string in the database URL before `?v=`).
---

## 💻 CLI Usage

### Start a Focus Session & Select Active Task
```bash
# Start Pomodoro (fetches your active Notion tasks so you can select one from a menu!)
# Runs until you end it: q at the task picker, or Ctrl+C
pomodoro start

# Start directly on a specific task
pomodoro start --task "Prepare Client Proposal" --tag "Acme Corp"

# Custom durations (30 min work, 10 min short break, 20 min long break)
pomodoro start -w 30 -s 10 -l 20

# Long break after every 3rd pomodoro, and stop automatically after 6
pomodoro start --long-break-every 3 -c 6
```

> **Task Validation**: If a task name is entered that doesn't exist in Notion, the CLI prompts you:
> - **[1]** Pick an existing task from Notion
> - **[2]** Create it as a new task in Notion upon completion
> - **[3]** Continue timer untracked (runs locally without logging to Notion)
> - **[q]** End session
>
> Tasks are matched by **exact title** (case-insensitive), so `Auth` never updates `Refactor Auth flow`. Updating an existing task never renames it or overwrites its project/client: multi-select tags are merged, and select/text values are only filled in when empty. If Notion can't be reached, the CLI reports the error instead of creating a duplicate task.


When the timer completes:
1. It chimes and displays a completion alert in your terminal.
2. Prompts: `Did you finish this task? (Mark status as Done in Notion) [y/N]`.
3. Automatically increments **`Pomodoros` (+1)** and adds to **`Time Spent (min)` (+25m)** directly on the task in Notion.
4. Updates **Status**: a task that hasn't been started moves to *In Progress*, and answering *yes* marks it *Done*. Tasks that are already Done, Blocked, In Review, etc. keep their status. Custom status names are matched through Notion's *To-do / In progress / Complete* groups, and a status option is never invented.

#### How a session flows
A session follows the Pomodoro technique and **keeps going until you end it**:

```
🍅 → short break → 🍅 → short break → 🍅 → short break → 🍅 → long break → (next set) 🍅 → ...
```

- Every `--long-break-every` pomodoros (default 4) the short break becomes a long break, and a new set starts.
- After every break the **task picker** comes back: press **Enter** to keep working on the same task, pick a number or type a name to switch, or **`q`** to end the session. The next pomodoro starts as soon as you choose. A task you just marked *Done* isn't offered as the Enter choice.
- `-c N` is an optional cap: stop automatically after N pomodoros. The last one still gets its long break if it lands on one.
- When the session ends (via `q`, Ctrl+C, or the cap), you get a **summary**: pomodoros completed, total focus time, and time per task.

### View Active Tasks from Notion
```bash
pomodoro tasks
# or
pomodoro list
```

### Take an Independent Break
```bash
pomodoro break          # 5-min short break
pomodoro break --long   # 15-min long break
pomodoro break -m 10    # custom 10-min break
```

### Manually Add / Increment Pomodoros
```bash
pomodoro log --task "Refactor Auth" --pomodoros 2 --duration 50 --tag "Engineering" --done
```

### Offline / Failed Saves
If Notion can't be reached when a session ends (network down, rate limit, expired token), the session is **not lost**. It's saved to `~/.config/notion-pomodoro/pending.jsonl` and retried automatically the next time you run `pomodoro start` or `pomodoro log`.
```bash
pomodoro sync                 # retry pending sessions now
pomodoro sync --list          # show what's pending and the last error
pomodoro sync --discard ID    # drop a pending session you don't want to log
```
> If Notion applied an update but the response never came back (for example, a timeout right after the write), retrying adds that session again. Check the task in Notion before syncing if the error was a timeout.

### Inspect Configuration & Notion Database Mapping
```bash
pomodoro status
```

### Help & Options
```bash
pomodoro --help
pomodoro start --help
```

---

## ⌨️ Timer Controls

During a live timer session, you can press **`Ctrl+C`** to pause:
- **`[r]esume`**: Unpauses and continues the countdown.
- **`[f]inish early & log`**: Ends the session immediately and logs the actual minutes elapsed.
- **`[s]kip break`**: Skips the rest of a break timer.
- **`[q]uit/cancel`**: Ends the session without logging the current pomodoro, then shows the session summary.

---

## 🧪 Running Tests

```bash
# Ensure venv is active
pytest
```

---

## 📄 License
MIT
