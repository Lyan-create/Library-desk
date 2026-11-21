LIBRARY DESK - FLASK + SUPABASE

SETUP
1. Back up your Supabase project.
2. Run schema.sql in the Supabase SQL Editor (if you already did, skip it).
3. Optional: run schema_patch.sql (unique school ID + faster queries).
4. Keep your existing .env. New optional settings are listed in .env.example
   (FINE_PER_DAY, CURRENCY_SYMBOL, MAX_ACTIVE_BOOKS, COOKIE_SECURE, FLASK_DEBUG).
5. python -m pip install -r requirements.txt
6. python app.py   ->   http://127.0.0.1:5000
   (For debug mode, set FLASK_DEBUG=1 in .env.)

FOLDERS
app.py, templates/ (all pages), static/style.css, static/app.js (dark mode toggle)

WHAT IT DOES
- Students and faculty register and log in. Admin creates Librarian/Admin accounts.
- Members browse/search books, reserve with a pickup date and quantity, and can cancel.
- Librarian approves, then issues the book; the due date is set at issue.
- Dashboard shows borrowed books as due slips with days left, plus overdue/due-soon alerts.
- Reminders are stored automatically as notifications when a member opens the dashboard;
  staff can also send a manual reminder.
- History page lists all loans, returns, reservations, and late fines.
- Late fines are calculated per book per day (not stored).
- QR code per loan; staff look it up on Verify QR (type or scan the code).
- Dark mode: follows the device setting, and the button in the top bar overrides it.

SECURITY NOTES
- Keep .env private; the Supabase service-role key must never reach the browser or GitHub.
- CSRF protection is included. Set COOKIE_SECURE=1 once the site uses HTTPS.
- Still recommended before real deployment: atomic inventory updates (database function),
  audit logs, automated tests, and email/SMS reminders via a scheduled job.


LIBRARY DESK REDESIGN + LAPTOP/EQUIPMENT MODULE
1. Back up your current project folder before replacing files.
2. Extract this ZIP and copy the updated files into your project, replacing matching files.
3. In Supabase, open SQL Editor and run schema_patch.sql. This creates the equipment tables required by the existing equipment routes.
4. Keep your existing .env file private and copy it into the project folder if needed. Do not share it.
5. Install dependencies if needed: pip install -r requirements.txt
6. Start the app: python app.py
7. Open http://127.0.0.1:5000
8. Staff/Admin: use Equipment inventory to register laptops, then Equipment requests to approve, issue, remind, and record returns.
9. Students/Faculty: use Laptops & equipment to browse and request a device; Equipment history shows request and loan status.

The redesign updates the shared layout and stylesheet so the visual style is consistent across all existing pages.


RENDER ERROR-HANDLING PATCH
- This version keeps the error page working even if Render cannot locate templates/error.html.
- After copying the files, commit and push the changes to the GitHub branch connected to Render.
- In Render, confirm the Start Command is: gunicorn app:app --workers 2 --bind 0.0.0.0:$PORT
- Confirm SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are set in Render Environment.
- After deployment, inspect the newest Application Logs. If a 500 remains, use the FIRST traceback above the TemplateNotFound message: it identifies the original route/database error.
