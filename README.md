# UniBridge

UniBridge keeps two university campuses in sync. Each campus has its own MongoDB
database with its own data format. One Django project works with both databases and
copies changes in **both directions**: by script, by button, or every week.

CSCI513 - Databases, final project. All data in this project is made up.

| | Campus A | Campus B |
|---|---|---|
| Name | `first_name` + `last_name` | `full_name` |
| Date | `05/03/2004` | `2004-03-05` |
| Grade | `3.7` | `A-` |
| Phone | `03-123456` | `+961 3 123456` |
| Department code | `CS` | `CMPS` |

## Set up on Windows

You need to do this only once.

### 1. Install the tools

- [Git](https://git-scm.com/downloads)
- [Python 3.12 or 3.13](https://www.python.org/downloads/). In the installer, tick **Add python.exe to PATH**.
- [MongoDB Community Server](https://www.mongodb.com/try/download/community) (Windows, `msi` package).
  In the installer, choose **Complete** and keep **Install MongoD as a Service** ticked.

### 2. Get the code

Open **PowerShell** and run:

```powershell
git clone https://github.com/ali-hammoud-dev/unibridge.git
cd unibridge
```

Run all the next commands in this `unibridge` folder.

### 3. Install the Python packages

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

### 4. Check that MongoDB is running

```powershell
Get-Service MongoDB
```

The status should be `Running`. If it is `Stopped`, open PowerShell as administrator and run
`Start-Service MongoDB`. One MongoDB program holds both databases, `campus_a` and `campus_b`.

### 5. Load the sample data

```powershell
.venv\Scripts\python manage.py load_sample_data
```

### 6. Start the website

```powershell
.venv\Scripts\python manage.py runserver
```

Open <http://127.0.0.1:8000>. To stop the website, press `Ctrl+C` in PowerShell.

### Next time

MongoDB starts together with Windows, so you only need this command in the project folder:

```powershell
.\run
```

You can also double-click `run.bat`.

To get the newest code first, run `git pull` and then step 3 of the setup again
(only the `pip install` line).

## Test it

### First sync

Before the first sync, Campus A has 34 students and Campus B has 28. Press **Preview sync** to see
what would be added, updated, deleted and rejected. The preview saves nothing. Then press **Sync now**.
You should see:

| | Campus A | Campus B |
|---|---|---|
| New records added | 78 | 90 |
| Records updated | 2 | 6 |
| Records rejected | 4 | 2 |

It also finds 6 students who are in both campuses, and 1 possible duplicate to check.
Press **Sync now** again: nothing changes, because both campuses are already in sync.

### More things to try

| Test | What to do | Expected result |
|---|---|---|
| Edit | Change a student's address in Campus A, then sync | Campus B has the new address |
| Conflict | Change the same student's address in A, then in B, then sync | B wins, because its change is newer. The old value is in the sync details |
| Delete | Delete a **Fall 2025** enrollment in Campus B, then sync (the Fall 2024 one is a planned bad record) | It is also gone in Campus A |
| Bad data | Open **Problems**, press **Fix** on "Wrong Date", enter `28/02/2004`, then sync | The student is copied to Campus B |
| Possible duplicate | In **Problems**, press **Two different people** for Rami and Rana, then sync | Both campuses have both students |

### Dashboard

Open **Dashboard** in the menu. It has three charts: active records per campus, open problems by
type, and the changes made by each of the last 15 syncs. Press **Show as a table** under a chart to
see its numbers. The chart library ([Chart.js](https://www.chartjs.org)) is saved in
`web/static/web/vendor`, so the page also works without internet.

### Export to CSV and Excel

- **Students and enrollments:** open the list of a campus and press **CSV** or **Excel**. The file has
  all active records, also when you searched for something.
- **Sync reports:** press **CSV** or **Excel** in **Sync history** (one row per sync), or in the
  details of one sync (its changes and conflicts).

A text that starts with `=`, `+`, `-` or `@` could run as a formula in a spreadsheet. In CSV files,
such a text gets a `'` in front, so a Campus B phone looks like `'+961 3 123456`. In Excel files,
it is saved as text and does not change.

### Transcript and GPA

In the student list of a campus, press **Transcript**. It shows the courses of both campuses, if the
sync linked the student. Press **Download PDF** to save it.

- An enrollment that is in both campuses is counted once. If the two copies are different, the newest is used.
- Letter grades of Campus B become points with the grade scale in `field_mapping` (`A-` is `3.7`).
- GPA = sum of (points x credits) / sum of credits. Courses without a valid grade do not count.
- A course that was taken again in another semester counts both times.

### Automatic tests

```powershell
.venv\Scripts\python manage.py test
```

The tests use their own temporary databases, so your data is safe. The last lines should say `OK`.

### Start again with fresh data

This deletes **all** data in both databases:

```powershell
.venv\Scripts\python manage.py load_sample_data --reset
```

## Manual sync script

```powershell
.venv\Scripts\python manage.py sync_campuses
.venv\Scripts\python manage.py sync_campuses --dry-run
```

`--dry-run` shows what would change, but does not save anything.

## Weekly sync

Create the scheduled task. It runs every Sunday at 02:00:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_weekly_job.ps1
```

If Windows says "Access is denied", open PowerShell as administrator and try again.

Test it now, without waiting for Sunday:

```powershell
Start-ScheduledTask -TaskName "UniBridge weekly sync"
```

After a few seconds, **Sync history** shows a new "Weekly" sync. The output is saved in
`logs\weekly_sync.log`. MongoDB must be running when the task starts.

Only one person needs this task, and only on their own computer. To remove it:

```powershell
Unregister-ScheduledTask -TaskName "UniBridge weekly sync"
```

On Linux, use cron instead:

```
0 2 * * 0 cd /path/to/unibridge && mkdir -p logs && .venv/bin/python manage.py sync_campuses --trigger weekly >> logs/weekly_sync.log 2>&1
```

## How the sync works

1. **Extract:** read the records that changed since the last completed sync.
2. **Match:** find the same record in both campuses. Students need the same birth date and
   a similar name. A score of 85 or more links them. From 70 to 84, a person decides.
3. **Resolve:** the newest change wins. On equal times, Campus A wins. The old values are saved in `sync_run`.
4. **Map, clean and validate:** change the format with the rules in `field_mapping`. Bad records go to `data_quality_error`.
5. **Load and log:** write to the other database, then save the link and the counts.

Deleted records are marked with `is_deleted`, so the delete can reach the other campus.
A failed sync can run again without making duplicates.

## Where things are

| Folder | What is inside |
|---|---|
| `campus_a`, `campus_b` | The five collections of each campus |
| `sync` | The five control collections, the rules, the sync engine and the commands |
| `web` | The web pages |
| `scripts` | The weekly job for Windows |
| `tests` | The automatic tests |
| `config` | Django settings |

Each campus has `department`, `instructor`, `course`, `student` and `enrollment`.
Campus A also has `source_system`, `field_mapping`, `sync_run`, `data_quality_error` and
`record_link`. Django adds one small collection to each database, `django_migrations`.

## If something does not work

| Problem | Fix |
|---|---|
| `Cannot use the databases` | Open PowerShell as administrator and run `Start-Service MongoDB` |
| `python` is not found | Install Python again and tick **Add python.exe to PATH**, then open a new PowerShell |
| Port 8000 is busy | Run `.venv\Scripts\python manage.py runserver 8001` |

There is no login, so the website only works on your own computer. Do not put it online as it is.

You can look inside the databases with [MongoDB Compass](https://www.mongodb.com/products/tools/compass):
connect to `mongodb://127.0.0.1:27017` and open `campus_a` or `campus_b`.

## Optional: use Docker instead

Use this only if you do not want to install MongoDB. Docker then runs two separate MongoDB servers.

1. Copy `.env.example` to `.env`. In `.env`, change the port to `27117` for Campus A and `27118` for Campus B.
2. Run `docker compose up -d`
