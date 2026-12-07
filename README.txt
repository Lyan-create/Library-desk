LIBRARY DESK - FLASK + SUPABASE

SETUP
1. Back up your Supabase project.
2. Run schema.sql in the Supabase SQL Editor (if you already did, skip it).
3. Optional: run schema_patch.sql (unique school ID + faster queries).
4. Keep your existing .env. Required email-link settings and optional email-service settings are listed in .env.example (APP_BASE_URL, EMAIL_SERVICE_URL, EMAIL_SERVICE_SECRET).
5. python -m pip install -r requirements.txt
6. python app.py   ->   http://127.0.0.1:5000
   (For debug mode, set FLASK_DEBUG=1 in .env.)

FOLDERS
app.py, templates/ (all pages), static/style.css, static/app.js (navigation, password controls, and form validation)

WHAT IT DOES
- Admin creates Student and Faculty member accounts and staff accounts. Public self-registration is disabled.
- Members browse/search books, reserve with a pickup date and quantity, and can cancel.
- Librarian approves, then issues the book; the due date is set at issue.
- Dashboard shows borrowed books as due slips with days left, plus overdue/due-soon alerts.
- Reminders are stored automatically as notifications when a member opens the dashboard;
  staff can also send a manual reminder.
- History page lists all loans, returns, reservations, and late fines.
- Late fines are calculated per book per day (not stored).
- QR code per loan; staff look it up on Verify QR (type or scan the code).
- Theme: emerald green and champagne gold are used across login, dashboards, forms, and the Help Center.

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


MPC LOGO AND QR CAMERA SCANNER UPDATE
- The MPC logo is stored at static/images/mpc-logo.png and is used in the site header/sidebar and browser tab icon.
- Staff can open Tools > Verify QR to scan book and equipment loan QR codes using a camera.
- Camera scanning requires browser camera permission and a secure connection (HTTPS, such as the Render website).
- Manual entry and USB QR scanners remain supported.


LATEST WEBSITE IMPROVEMENTS
- MPC logo: static/images/mpc-logo.png is a transparent PNG. The navy canvas is removed; no tile is placed behind the seal.
- Borrower profiles: administrator-created Student and Faculty accounts store department and course_year.
- Existing Supabase database: run profile_fields_patch.sql in the Supabase SQL Editor once. The columns already shown in your users table are reused.
- Borrower details: staff reservation and equipment request pages show department and course/year.
- UI consistency: the theme and accent pickers were removed; all accounts use the same fixed navy-blue palette and three-font typography system.
- Mobile passwords: Show/Hide controls are touch-friendly on login and registration.
- Reservation state: book and equipment cards show the current active request and offer Cancel instead of showing another Reserve/Request button.
- QR: the Verify QR page includes camera scanning, with manual entry still available.


PASSWORD RECOVERY + EMAIL NOTIFICATIONS + REMINDERS
1. Run password_reset_patch.sql in Supabase SQL Editor.
2. Configure MAIL_SERVER, MAIL_PORT, MAIL_USERNAME, MAIL_PASSWORD and MAIL_DEFAULT_SENDER in your local .env and Render Environment. For Gmail, use a Google App Password, not your normal Gmail password. Never send credentials in chat or commit them to GitHub.
3. Configure a long random FLASK_SECRET_KEY and CRON_SECRET in Render Environment. Keep COOKIE_SECURE=1 on HTTPS.
4. Admin/staff notification events already created by the app (approval, rejection, issue, return, etc.) now also email the user's registered users.email address.
5. The /scheduled-reminders endpoint sends due-in-3-days and overdue emails for book and equipment loans. Set an external daily scheduler (for example, a Render Cron Job) to POST to https://YOUR-SERVICE.onrender.com/scheduled-reminders with header Authorization: Bearer YOUR_CRON_SECRET. Do not expose CRON_SECRET in frontend code.
6. Forgot Password sends a single-use reset link that expires after 30 minutes. Reset links are stored as hashes; passwords are stored using Werkzeug password hashing.
7. Login includes an optional 30-day "Keep me signed in" setting. It uses a secure, HttpOnly, SameSite=Lax session cookie; log out to end the session.

BIOMETRIC / PASSKEY LOGIN
This ZIP does not yet activate fingerprint/face sign-in. A true biometric-style website login uses WebAuthn passkeys (Windows Hello, Touch ID, Android biometrics, or a device PIN). It requires a separate credential-enrollment flow, credential storage, and browser-side WebAuthn verification over HTTPS. The 30-day keep-signed-in option is not biometric authentication and should not be described as such. Enable passkeys as a separate tested feature before claiming biometric login is available.


SECURITY NOTE - VALIDATION UPDATE
Set FLASK_SECRET_KEY to a unique random value at least 32 characters long in local .env and Render Environment. Never commit .env or share the secret. Render uses Secure session cookies by default; local HTTP development can keep COOKIE_SECURE=0. See VALIDATION_AUDIT.txt for the validation test checklist and limitations.
\n\nFORGOT PASSWORD SETUP\n1. Run password_reset_patch.sql once in Supabase SQL Editor.\n2. Configure MAIL_USERNAME, MAIL_PASSWORD (Gmail App Password), and MAIL_DEFAULT_SENDER in Render Environment.\n3. Confirm FLASK_SECRET_KEY, SUPABASE_URL, and SUPABASE_SERVICE_ROLE_KEY are configured.\n4. Redeploy and test using a real registered Staff email address.\n\nFULL SCREEN\nAuthenticated dashboard pages now include a Full screen control. Mobile browsers may limit fullscreen mode; use Chrome/Safari directly rather than an in-app browser if the button is blocked.\n

AUDIT FIX UPDATE
- Equipment can be requested again after its previous loan has been returned. The duplicate check now considers Pending/Approved requests and currently Borrowed equipment loans, not old Issued reservation records.
- Manila local date is used for application date calculations.
- Equipment due dates are calculated from the actual issue date plus the configured borrowing period.
- Signed-in accounts are rechecked against Supabase on each request; deactivated or role-changed accounts are signed out.
- CSRF now rejects missing/empty tokens; the scheduled-reminders route uses its own CRON_SECRET bearer check.
- Email links use APP_BASE_URL in production. Configure APP_BASE_URL, EMAIL_SERVICE_URL, and EMAIL_SERVICE_SECRET in Render.
- The root schema.sql now includes the core Library Desk tables plus Help Center/support queue tables.
- Frontend whitespace filtering, mobile navigation focus, flash-message persistence, password reset feedback, and duplicate POST-submit protection were improved.
- Notifications are no longer marked all-read just by opening the page.

IMPORTANT LIMITATIONS
This ZIP has not been connected to or tested against your live Supabase project. Back up the database before applying SQL. Multi-table inventory actions still need PostgreSQL RPC transactions/unique constraints to be fully safe under simultaneous staff actions. Login/Help rate limiting, approved-reservation expiry, stored/paid fines, and some lower-priority accessibility/polish findings still require further work. Test every workflow locally before pushing or deploying.

NOTIFICATION RETENTION
Set NOTIFICATION_RETENTION_DAYS in the environment to change how long notifications are kept. Default: 90 days. Old entries are purged during the scheduled-reminders job and when the Notifications page is opened.


CURRENT UI UPDATE (DECEMBER 2026)
- The current interface uses Admin/Library Personnel and Student/Faculty dashboard categories.
- Help Center navigation and Support account creation are removed from the current interface. Existing support-related database records are retained and are not deleted by this source update.
- The organized user manual is available at docs/USER_MANUAL.md.
- Member registration uses separate first, middle, and surname fields; School ID accepts up to 7 digits only; Department, Course, and Year Level are optional.
- Book and equipment catalogues initially show five records with search and Show more controls.
- Return Reminders and User Accounts provide search and sorting controls.
- Notification retention defaults to 90 days; configure NOTIFICATION_RETENTION_DAYS to change it.
