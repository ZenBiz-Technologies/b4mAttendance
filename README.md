## B4M Attendance

Biometric attendance for ERPNext / Frappe HR v16. It collects punches and writes **Employee Checkin**, and HRMS Auto Attendance marks attendance from those check-ins. ERPNext stays the employee master.

| Proposal requirement | How the app does it |
|---|---|
| Option 1: central attendance application API | **SalaryBox** (`GET /attendance/time-entry`, `Api-Key` auth, 60-day windows, pagination, 429 back-off), or a **Generic REST** API that follows the proposal's contract |
| Webhook from the central app | `POST /api/method/b4mattendance.api.receive_punches` with the header `X-Biometric-Token` |
| Option 2: direct multi-device | **ZKTeco** devices over ZK TCP/UDP (pyzk). Each device has its own IP/port, comm key, In/Out mode, read interval and time zone |
| Method A: push employees to devices | Adds, renames and removes device users when an Employee changes. Existing users keep their UID, so enrolled fingerprints stay attached |
| Method B: push employees to the central app | SalaryBox `POST/PUT /staff/` (the `salarybox_id` is stored on the Employee), or Generic REST create/update/deactivate |
| Duplicate prevention | Every punch is staged as a **Biometric Punch** with a unique `source_key` (device+user+time, or provider id+time+type). The app also checks for an existing Employee Checkin with the same employee and time |
| Mapping validation | Punches with no matching Employee are kept as **Unmapped**. They are retried hourly, so fixing the mapping is enough to get them processed |
| Timezone normalisation | Times with an offset are converted to the site's time zone. Naive times use the device or central-app time zone if one is set |
| Secure credentials | API key, webhook token and device comm keys are stored in Password fields and never written to logs |
| Retry and failed-record queue | Failed punches are retried up to *Max Retries*. A **Reprocess** action is available on the list view and on the form |
| Sync logs | **Biometric Sync Log** records start/end time, fetched, created, duplicate, skipped and failed counts, plus details and errors |
| Manual sync and retry | Sync Now, Process Queue, Back-fill date range, Read Punches Now, Push Employees |
| Device monitoring | Each device shows Online/Offline status, last read, last success, latest punch, last error, serial number and firmware |
| Inactive employees | Their punches are set to Ignored, and they are removed from devices |
| Auto Attendance | **Shift Sources** in Settings move each Shift Type's *Last Sync of Checkin* forward, but only after every source of that shift has synced |

### Desk (Frappe 16.5x)

- Tile on `/desk` / Apps screen: **B4M Attendance**, which opens the **Biometric Attendance** workspace (`/desk/biometric-attendance`), with every list, report and setting pinned as shortcuts and link cards
- Icon rail (Dock) with four sidebars: **Biometric Attendance**, **Biometric Devices**, **Central Attendance** and **Biometric Setup**
- **Biometric Dashboard** page (`/desk/biometric-dashboard`): KPIs, check-ins per day, punches by source, device health, recent runs and unmapped IDs. It refreshes live when a sync finishes
- Reports: *Biometric Daily Punches* (first IN, last OUT, hours) and *Unmapped Biometric Users*

The desk files and the workspace are generated from `scripts/gen_desk.py` (`SPEC` is the source of truth):

```bash
python3 scripts/gen_desk.py && bench --site <site> migrate
```

### Install

```bash
bench get-app <repo-url> --branch version-16
bench --site <site> install-app b4mattendance   # needs erpnext + hrms; pulls in pyzk
```

### Set up

1. **Biometric Integration Settings**
   - Pick a collection mode (Central API / Direct Devices / Both).
   - For SalaryBox, paste the API key from *SalaryBox web → API key management*, then press **Test Central Connection**.
   - Optionally switch on employee push and the webhook.
   - Tick **Enable**.
2. **Biometric Device** (one per machine): enter the IP, port (4370) and In/Out mode, then press **Test Connection**. Tick *Push Employees to This Device* if the device's users should follow ERPNext.
3. **Employee**: set **Attendance Device ID** (the user ID on the device). For SalaryBox, set **SalaryBox ID**, which is filled automatically when the app creates the staff member.
4. **Shift Sources** (in Settings): map each Shift Type to its device(s) or to the Central API, so Auto Attendance runs only on complete data.

The scheduler checks every 5 minutes and queues one collection on the `long` queue. Each source has its own interval. The collection reads every due source before it processes anything, so a person who enters by one door and leaves by another is recorded as one day. Unmapped and failed punches are retried hourly, and old logs and processed punches are purged daily.

**Known SalaryBox limit:** its API cannot deactivate staff. A deactivation is logged as *Skipped*, and the staff member has to be deactivated in the SalaryBox app.

### Tests

```bash
cd apps/b4mattendance && ../../env/bin/python -m unittest b4mattendance.tests.test_logic   # no site needed
bench --site <site> execute b4mattendance.tests.test_integration.run                      # end-to-end, API mocked
```

### License

mit
