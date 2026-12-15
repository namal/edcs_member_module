# EDCS — Member Management

A complete Django, HTML and Tailwind CSS application backed by PostgreSQL. Includes a responsive dashboard, member registration and profiles, district, zonal office, subdivision, department and lager masters, search, filters, CSV exports, print profiles and authenticated access.

## Local application

PostgreSQL connection settings are stored in `.env`, which is excluded from version control. Set `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST` and `DB_PORT` for the target database. Set `DB_SSLMODE=require` for the AWS PostgreSQL connection. Run `python manage.py migrate` to create or update its tables before starting the application.

```bash
source .venv/bin/activate
python manage.py runserver
```

Open **http://127.0.0.1:8000/**. Sign in with the initial administrator credentials saved in the local `.admin-credentials` file. Administrators land in the custom Tailwind control center at `/admin/`; other users land in their workspace. The panel uses the EDCS logo, burgundy and gold palette, and responsive navigation. Advanced Django administration is available at `/admin/django/`, including password changes at `/admin/django/password_change/`.

Sessions expire after 15 minutes of inactivity and use cookies that expire when the browser closes. Set `SESSION_IDLE_TIMEOUT` in `.env` to change the inactivity limit in seconds, then restart Django. Keyboard, pointer, touch and scroll activity across open tabs keeps the session alive, including while filling in a form. Idle pages return to sign-in automatically; the server also rejects expired sessions when JavaScript is unavailable. Authenticated responses are marked as non-cacheable. Browsers configured to restore their previous session may restore session cookies after closing; the inactivity limit still applies. Closing a single tab does not sign out other open tabs. Sign-out is confirmed by the server before other tabs are notified. Stale browser logout markers and CSRF-token changes do not sign out a live session. Background status checks and API polling do not reset the server-owned idle deadline.

## Legacy member CSV migration

Administrators can use **Administration → CSV imports** (`/admin/csv-imports/`) to
select a member or master table, download its CSV template, preview an uploaded file
and confirm the import. Supported master tables are branches, zonal offices,
subdivisions, departments, lagers, genders, subaccounts, child deposit types and
Fix Deposit rules. Financial posting tables use their normal validated posting forms.
Uploads accept CSV and Excel `.xlsx` files, up to 5 MB and 10,000 rows. CSV supports
UTF-8 and BOM-marked UTF-16 with comma, semicolon or tab separators. Excel uses the
active worksheet and preserves native date cells, numeric identifiers and formatted
leading zeros. Paste formulas as calculated values before uploading; formula cells
are reported rather than silently imported as blanks. Reference columns such as
`district_id` use existing database row IDs.

**Add new records** rejects conflicting identifiers. **Add or update matching
records** matches member numbers, master codes or type/rule names; an existing `id`
can also identify a master record. Omitted columns preserve existing values when
updating; explicit blank values clear the corresponding field. Master imports use
the same validation as their normal entry forms. A failing row rolls back the entire
import. Preview results and confirmed imports are retained in import history, and
confirming the same import twice does not duplicate its records.

For members, **Replace incomplete members** replaces only unregistered migration
records and retains a downloadable JSON backup including draft progress. Registered
members, financial records, master data and users are preserved. Member dates accept
ISO dates/timestamps, `YYYY/MM/DD`, `YYYY.MM.DD` and day-first slash/hyphen dates;
invalid dates remain empty for correction. Original source values are retained.
Incomplete member rows are accepted even when location, birth date, title or other
required profile information is missing. Only member number and full name are needed
to identify a member for import. Empty spreadsheet cells and omitted trailing CSV
cells remain blank while all supplied values are saved. Import previews and results
show field-by-field coverage. The current member table displays saved birth dates,
admission dates, mobile numbers and office addresses, with links to finish each
profile. Dashboard reminders persist until normal registration succeeds.

Import a CSV with database column headers (including `member_no` and `full_name`):

```bash
python manage.py migrate
python manage.py import_member_csv members_member_fields.csv --dry-run
python manage.py import_member_csv members_member_fields.csv
```

Partial profiles are stored in `members_membermigrationrecord`. Administrators see
**Members with missing information** on the dashboard and at `/members/migration/`.
Open **Complete information**, fill the available details, and choose **Save incomplete
details** to save progress. Choose **Complete registration** once
the required registration fields are ready. This creates the member in
`members_member`, initializes its ledger and activates membership
atomically. The row leaves the incomplete list only after successful registration.
Optional fields such as salary, subdivision, office/home phone and
pension date do not block completion. Members without known branch/ledger assignments
are visible only to administrators.

The importer skips completely blank rows, normalizes gender/NIC case and title
spelling (for example, `Mr` → `Mr.`), restores the
leading zero on nine-digit phone numbers and treats phone `0` as missing. Invalid
dates are left empty for correction; original CSV values and review notes are retained
on each record. Duplicate NIC/computer values are flagged for review and the regular
registration form enforces uniqueness. No birth dates, locations or active statuses
are invented. IDs, generated fields, timestamps and workflow flags are not imported.
Repeating the same import preserves saved progress; conflicting imports or member
numbers that already exist abort the entire import without changing records.

## Users, roles and permissions

Only active superusers can open the control center, **Users & access**, and **Roles & permissions**. Staff status alone does not grant workspace access. Existing users, passwords and assigned permissions are retained.

In **Users & access**, create or edit accounts, reset passwords, activate/deactivate users, assign roles, select districts and multiple zonal offices, and select direct permissions. Each module exposes its supported **View**, **Add**, **Edit** and **Delete** checkboxes, including Payment Plan. Debit / Credit has no Delete action; Audit Logs is read-only. Edit uses Django's `change` permission. Server checks apply to both page visits and submitted requests; unavailable navigation and actions are hidden. Registration users can use location lookups without gaining access to master-data management. Member viewing also includes the dashboard, CSV export and profile printing.

District, zonal office and ledger assignments jointly restrict the records a user can work with. In **District and zonal office access**, the administrator selects districts, then checks one or more of their zonal offices. Offices in unselected districts are hidden and unchecked; server validation rejects mismatched submissions. Member and financial records additionally require a **Lager assignment linked to the user's valid EPF**. Selecting a zonal office does not grant access to another officer's ledger. Roles and direct permissions grant actions; they never expand location or ledger ownership. With no assigned district, zonal office or ledger, an ordinary user has no member/financial access. Administrators retain access to all districts, offices and ledgers. Only administrators can manage these user assignments.

In **Users & access → Shared lager access**, administrators can assign the same lager to several system users while retaining its maintenance officer. Each user still needs an EPF number, the matching branch and zonal office assignments, and the relevant module permissions. Removing a shared assignment revokes that user's access on their next request. Maintenance officers retain access to their own lagers. Migration `0057_shared_lager_access` adds these explicit grants without granting access automatically to other users in the same branch.

Migration `0028_multiple_user_zonal_offices` replaces the former single ledger-officer office with multiple profile office assignments. It preserves the former office and known assigned-master/active-ledger offices. Legacy users with district assignments and no known office receive the offices in those districts, preserving their previous district configuration until an administrator narrows it. New accounts receive no office access automatically. EPFs, passwords, roles, ledger responsibility snapshots and financial history remain intact. Active individual ledger responsibilities must be handed over before removing their office. Changes to office access take effect in existing sessions.

District restrictions cover members, districts, zonal offices, subdivisions, departments, lagers and member payment plans, including forms, embedded dropdown data, searches, dashboard totals, CSV exports and location lookups. Out-of-district record URLs and forged submissions cannot bypass the restriction. Assignment changes take effect on the next request in an existing session.

Active superusers have all actions in every district, including future districts, without assignments. Only administrators can create new districts or change the Account Types and branch Subaccounts masters. Advanced Django administration at `/admin/django/` is also reserved for administrators, preventing staff accounts from bypassing district restrictions or changing their own access.

For the `edcs` account, select its authorized districts and keep only **Members → View** and **Members → Add** selected, with no additional grants from roles. This allows browsing and registration in those districts while blocking editing, deletion, master modules and administration.

To share this access, create a **Member registration** role with the same two permissions, then assign it to users. Roles use Django groups, and effective access combines all roles with direct permissions. Remove a permission from every source to revoke it. Saved changes apply on the next request; inactive accounts lose access even with an existing session. The user editor shows current effective access beside the direct-permission matrix.

User and role changes are recorded in the control center's activity feed. Deletion requires confirmation and a POST request. The panel prevents deleting superusers, deactivating superusers and deleting your own account. New accounts are ordinary workspace users; staff/superuser flags and advanced permissions are preserved and managed through Django administration.

New users receive a welcome email after the account and permissions are saved when an email address is provided. Blank email addresses skip delivery. This applies to both **Users & access** and the advanced Django user administration. The message contains the username and sign-in link; provide passwords separately. Editing an existing account does not send another welcome email. Delivery failures show a warning while preserving the saved account.

Configure `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` and `DEFAULT_FROM_EMAIL` in `.env` using your SMTP provider's settings. Use `EMAIL_USE_TLS=true` for STARTTLS (typically port 587), or `EMAIL_USE_SSL=true` for implicit TLS (typically port 465); enable only the option your provider requires. `.env.example` lists all supported settings. Restart Django after changing them. For local email previews without delivery, set `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend` to print messages to the server console.

For Gmail, use `EMAIL_HOST=smtp.gmail.com`, `EMAIL_PORT=587`, `EMAIL_USE_TLS=true` and `EMAIL_USE_SSL=false`. Set `EMAIL_HOST_USER` to the full Gmail address and use the same address in `DEFAULT_FROM_EMAIL`. Enable Google 2-Step Verification and [create an app password](https://support.google.com/accounts/answer/185833), then enter that app password in `EMAIL_HOST_PASSWORD` in the private `.env` file. Use the app password without its display spaces. A blank SMTP password cannot authenticate to Gmail. Keep the normal Google account password out of the application configuration.

`DJANGO_SECRET_KEY` must be set in `.env` or the process environment. Django refuses to start if the value is missing or blank; the settings file does not provide a hardcoded fallback. Process environment values take precedence over `.env`.

## Workspace setup

All 25 Sri Lankan districts are provided as editable master records with provinces. Run `python manage.py migrate` after updating to apply the location hierarchy migration; it preserves existing districts, offices and members.

1. In **Districts**, create or edit each district with its required full province name and a separate editable province short name (for example, Western and WP).
2. Open **Zonal offices → Add zonal office** and select its district. Add optional subdivisions under **Subdivisions**.
3. Open **Departments** to add a department code and name, district, zonal office and optional subdivision. Filter departments by district or search by name/code. The District master links to department counts per district.
4. Open **Lagers** and select a district, then one of its zonal offices. Add a lager name and unique code. A zonal office can have many lagers; each lager shows its registered member count with a link to those members. Zonal offices also link to their lager lists and the Add lager form.
5. Open **Member directory → Register member**. Department and lager are mandatory. Type a department name or code directly in the **Department** combo to filter its alphabetical dropdown, then click a result or use the arrow keys and Enter to select it. Choosing a district narrows departments to that district; choosing a zonal office narrows them further. Clear the text or location selections to broaden the list. You can also select a department first to fill its district, full province name, short name, zonal office and optional subdivision from the saved relationships. Ledger assignment takes place in Member Ledgers after Board Approval. Department labels include the department name, full province name with its short name in parentheses, district, zonal office and subdivision when present.
6. Enter the member information, including the required office address. Search and filter the directory, export records, or open a profile to edit and print it.

## Member registration, Board submission and ledger assignment

Run `python manage.py migrate` to apply `0047_staged_member_lifecycle`. Install the
updated requirements: applicant PDF downloads use WeasyPrint and the host's Pango
and font libraries. Sinhala fonts are supported when installed on the host.

The lifecycle is **Registration → Applicant → Board Approval → Approved – Pending
Ledger Assignment → Ledger Assignment → Fully Active Member**. No additional
member-activation approval process is introduced.

Registration and Member Edit do not expose a ledger master, ledger number,
maintenance officer or officer EPF assignment. New applicants have no ledger page
and no Board Admission Date. Department and zonal-office registration access
continues to follow the user's assigned branches and offices.

**Board Approvals** (`/board-approvals/`) immediately shows all undated applicants
across departments and zonal offices. Filters are optional. Board **View** grants
central visibility and printing; Board **Add** (`members.record_board_approval`)
grants approval. Other member and financial access restrictions remain in place.

Before approval, choose **Print / PDF applicant list**. Print all pending members,
selected members, one zonal office or multiple zonal offices. **Print selected
applicants** and **Download selected PDF** use the current selection or the
all-matching checkbox. Printing does not require an admission date and changes no
membership data. The A4 landscape report includes applicant details, workplace,
total count, generated date and Board signature/decision sections.

After the Board decision, select applicants, enter the common Board Admission
Date and choose **Apply Board Approval**. This records `member_admitted_date`,
changes the status to **Approved – Pending Ledger Assignment**, audits the
approving user/date/status transition and removes the members from the pending
Board queue. Board Approval does not create a ledger or enable transactions.
The existing `/board-approvals/new/` entry uses the same service.

Open **Member Ledgers → Ledger Assignment** (`/member-ledgers/new/`). Only
Board-approved members and incoming transferred members awaiting assignment in the user's authorised zonal offices
appear. The existing Member Ledgers page also shows this pending queue. Select a
member and ledger master; optionally enter a unique member ledger number or let
the system generate it. The master supplies its configured active maintenance
officer and EPF. Retained historical ledger numbers and relationships cannot be
replaced by this initial-assignment operation. Assignment uses existing ledger
permissions and the existing approval checkpoint; it adds no new hierarchy.

Validated assignment records its date, responsible user and officer history, then
activates the member and opens the membership period. Financial saves and entry
APIs recheck Active status, Board admission and a validated current ledger.
Pending original-ledger approvals, invalid assignments, applicants, suspended and
inactive members cannot post financial transactions. This includes repayments,
interest postings and account transfers. Historical statements and draft interest
calculations remain available under existing viewing permissions.

Migration `0047` reviews legacy data without rewriting financial transactions or
ledger identities. Undated members stay Applicants. Dated members with incomplete
assignments await Ledger Assignment; retained pending ledger approvals stay
pending. Valid existing assignments can retain Active membership, while existing
inactivation/retirement restrictions remain intact. A ledger recorded without
Board Approval is retained with an explicit review flag and cannot enable further
transactions. Corrections and membership-period closures are audited. Old Board
and ledger history remain protected, and duplicate approvals/assignments are
prevented by the existing member locks and database uniqueness rules.

## Member Transfers and permanent ledgers

Run `python manage.py migrate` to apply `0022_ledgerofficerprofile_memberledger_ledgerrecord_and_more`. Existing members receive original ledger references at their currently recorded zonal offices. Existing member and financial rows retain their IDs and values; ledger records archive their saved details. Previous unrecorded transfers cannot be reconstructed. No employee EPF or original officer is guessed: those ledger pages are marked **Officer assignment required** until an administrator records the responsible employee.

1. In **Users & access**, enter the employee's **EPF number**, select their districts, and check their **Assigned zonal offices**. Multiple offices can be selected. EPF numbers are unique. Only active users with an EPF and matching office/district assignments can be chosen for ledger responsibility changes. Administrators grant **Member Ledgers** View/Add/Edit and **Member Transfers** View/Add independently. Permanent ledger/transfer histories have no Edit/Delete actions; ledger Edit means a recorded officer responsibility change.
2. Use **Member Ledgers → Ledger Assignment** after Board Approval to create or validate the original ledger. Registration creates no ledger page. Assignment uses the **Ledger Maintenance Officer** configured on the selected **Lager**; **Change officer** maintains responsibility on an already validated ledger. The dropdown lists all active officers with a recorded EPF, including officers from other primary offices; their names and EPFs are displayed. The master assignment is revalidated on the server and does not grant the officer additional district permissions. Direct imports with no known officer remain flagged for assignment.
3. Open **Member Transfers → Transfer member**, or use the member profile's **Transfer member** action. Select the existing member, review their current ledger/officer, then select the receiving district, zonal office, department/school, optional subdivision, effective date and reason. The receiving lager and officer are assigned separately in **Member Ledgers → Ledger Assignment** by the receiving branch. The transfer operator needs assigned access to both source and destination districts and zonal offices, plus the source member's assigned ledger; ledger assignment permission is separate. School and lager changes within the same zone can also use this workflow.
4. Transfers default to today. Earlier dates are allowed only on/after the current page's opening and latest recorded activity; future dates and conflicting/stale submissions are rejected. Later transfers must be after the previous transfer date. Existing same-day activity stays on its original page; subsequent postings use the new page, distinguished by permanent references and recorded timestamps.
5. Completing a transfer atomically closes the original page, freezes its balances and member information, and creates a linked receiving page awaiting lager assignment, with no receiving officer assigned. The member moves to **Approved – Pending Ledger Assignment** in the receiving branch's queue and financial transactions remain blocked. In **Member Ledgers → Ledger Assignment**, that branch selects the lager; its configured officer supplies responsibility. Assignment validates the same receiving page, retains its transfer reference and carried balances, and activates the member. Member/child/account/loan IDs, registration identifiers, plans, transactions and loan cycles remain intact. Carried amounts are ledger snapshots, not duplicate transactions or replacement member opening-balance records.
6. **Member Ledgers** shows original/receiving references, Ledger Code, assigned system user's current EPF, current/historical status, office and school, officer name/EPF at responsibility assignment, the complete ledger sequence, carried/closing balances, permanent record snapshots and officer handover history. Select **Include previous linked ledgers** to inspect predecessor activity; export permitted records to CSV. Authorized source Lager owners retain their historical pages and frozen balances. The member's current receiving Lager owner can follow preceding pages for continuity. Other district users gain no member access, and source-only owners cannot see later receiving-page transactions.

Financial sections keep their existing View permissions (Debit / Credit, Opening Balances, Payment Plan, Child Deposits, Fix Deposit, Quarterly Interest). Lager assignment does not grant module permissions automatically. Members → View additionally permits retained registration details. Current member lists and ordinary financial screens follow the member's current Lager assignment and district; historical-office reporting uses authorized permanent ledger pages instead. Debit/credit, child statements and loan repayments show their ledger references. Historical transaction edit/delete actions are hidden and blocked on the server. Posted-interest protections continue to apply.

Financial saves and deletions append ledger events with their saved values, financial date, recorded time and actor identity/EPF when known. Frozen original transactions/openings cannot be rewritten or deleted. Existing plans and account/loan servicing can continue; their earlier ledger snapshots remain available. Late annual interest credits are posted to the current ledger while retaining their financial-year date; this does not rewrite the source ledger's frozen closing snapshot. Normal new postings cannot be backdated before the current transfer date. Live integrations must use the model save/service workflows; bulk SQL updates or `bulk_create` bypass model bookkeeping and must not be used for live postings.

Changing the maintenance officer requires an active ledger, a matching receiving-office user, and a reason. The previous name/EPF, new name/EPF, actor and date are retained. Original historical pages cannot be reassigned. User-profile corrections do not rewrite earlier assignment snapshots; use **Change officer** to record a refreshed assignment when needed. Active ledgers must be reassigned before an officer is deactivated, moved to another office, or loses required district access. Users and members referenced by permanent ledger history cannot be deleted; deactivate accounts/members to retain traceability. Advanced Django administration exposes ledger/transfer audit records read-only.

## Payment Plan and configurable subaccounts

Run `python manage.py migrate` to add the Payment Plan tables and initial subaccounts: **Special Deposit**, **Fix Deposit**, **Share**, **Pension**, **Scholarship**, **Scholar**, **Funeral** and **Danaayojana**. Scholarship and Scholar are separate contributions.

1. In **Subaccounts**, choose **Add subaccount**, select its Account Type, and enter its contribution name. New subaccounts automatically use **Legacy / all branches**; no branch selection is needed. Display order controls the order of the amount fields. No code or database changes are needed for additional types.
2. Open **Payment Plan** to see the member master containing registered member numbers and names. Search by either value, then choose **Set plan**. Member identity comes directly from registration and stays current if the member is updated.
3. Enter the agreement date and monthly amount in LKR for each active subaccount. Unused amounts can be blank or zero. The form displays the total monthly deposit. Save to view the agreement, or edit it later. Each member has one current payment plan.
4. When a registration user has **Payment Plan → Add**, the registration button becomes **Register & set payment plan**, carrying the saved member number and name into the next stage. Existing members are already available through the Payment Plan master. **Set payment plan** is also available on a member profile.

New active subaccounts appear in new plans and when editing existing plans. Mark a subaccount inactive to stop offering it to new plans; previously saved agreements retain that type and amount. Used types and members with a plan are protected from deletion. Deleting a plan removes its amounts while keeping the member registered.

Administrators grant **Payment Plan** actions under **Users & access** or **Roles & permissions**, limited to the user's assigned districts. Member registration permissions do not automatically grant access to payment agreements. Add-only plan operators can select member number/name within their districts without access to the full member directory. Subaccounts is a shared master: users with View permission may read it, and administrators manage its entries.

## Reusable payment plan templates

Open **Payment Plan → Plan templates**, or **Payment Plan Templates** under Master data, to create a reusable name, description and monthly amounts from the existing subaccounts. Blank/zero amounts leave a type out. Administrators grant this shared module's separate View/Add/Edit/Delete permissions in Users & access. Templates contain no member data and are shared across districts; assigning and editing member plans still requires the existing Payment Plan action and member district access.

On a member's **Set payment plan** or **Edit payment plan** form, select an active template. Its amounts load into the draft; add or remove subaccounts using amounts, and adjust any amounts before saving. Assignment copies independent `PaymentPlanAmount` records. Changing a member agreement never changes the template or another member. Later template edits do not update assigned plans; existing member plans open with their own saved amounts. Selecting a template again explicitly replaces the draft amounts. Deleting a template retains member plans, their amounts and the recorded source template name. Inactive templates cannot be newly applied; inactive subaccounts are excluded from new template copies while existing member amounts remain available.

Run `python manage.py migrate` for migration `0021_paymentplantemplate_member_date_of_birth_and_more`. It adds template tables and member identity/retirement fields without replacing existing plans or financial entries.

## Member identity and retirement

Registration and profile editing include a separate **Title / Salutation** dropdown: Mr., Miss, Mrs., Ms. and Rev. Title is optional for existing/unspecified records. Full name remains separately stored. **Short Name** is generated automatically, including the selected title, by converting every name except the final name to initials: `Mr.` + `Krishantha Namal Spencer` → `Mr. K. N. Spencer`; a single name remains complete. Name/title changes update it in the browser and on the server, including ordinary model saves. Short Name is read-only and appears in profiles, directory identity/search and CSV export. Migration backfills existing names without inventing titles.

**Retirement age** defaults to 60 and **Expected retirement date** is calculated from **Date of birth**. Both generated fields are read-only; birth-date changes recalculate the expected date. Leap-day birthdays use the last valid day of February if the retirement year is not a leap year. Existing birth dates remain unknown until entered; future birth dates are rejected.

The expected date is planning information. It does not automatically change the member's status or pension date. Use **Member profile → Process retirement** to record actual retirement, including early retirement, and mark the member **Retired**. This requires Members → Edit and assigned-district access. Actual retirement must be today or earlier and after the recorded birth date. Accounts, plans and financial history are retained. **Recorded retirement / pension date** remains editable in the member form for existing or scheduled dates and controls the existing pension-quarter interest exclusion. Posted interest protection still applies: retirement cannot rewrite a posted year's eligibility. Profiles, Lager activity and CSV exports reflect the recorded retirement.

## Member opening balances

Run `python manage.py migrate` to add the Opening Balances module. It uses the shared **Subaccounts** master, including any additional types you create, such as Dividends.

1. Open **Opening Balances**, choose a member in **Member number / name**, and select **Show balances** to see every subaccount and its saved opening amount. Members without a record show **Not entered** and a button to set their opening balances.
2. Choose **Balance as of** and enter the opening amount in LKR for each subaccount. Blank amounts save as zero. The form shows the total before saving.
3. Save to view the member's balances by subaccount, or return later to edit them. **Set opening balances** includes members who already have balances; selecting an existing member opens their saved record for editing or viewing, according to your permissions. Each member has one opening balance record; monthly Payment Plan amounts remain separate.
4. New active subaccounts appear automatically in new and existing balance forms. On an existing record, a newly created type displays **Not entered** until its amount is saved. Inactive types retain previously saved balances and remain editable on those records.

Users with **Opening Balances → View** can also see the balances on the member profile and when selecting a member for a Payment Plan or viewing an agreement. Administrators grant separate View, Add, Edit and Delete actions through **Users & access** or **Roles & permissions**. District assignments restrict both member selection and all saved balance access. Member and Payment Plan permissions do not grant access to opening balances automatically.

Saved opening balances protect the member and subaccounts from deletion. Deleting the opening balance record removes its amounts while retaining the member and any payment plan.

## Member debit / credit entries and interest rates

Run `python manage.py migrate` to add the **Debit / Credit** module and interest settings in **Master data → Subaccounts**. Existing subaccounts start at 0.00%; administrators can set a percentage from 0 to 100 with two decimal places. **Quarterly (every 3 months)** is the default for new types and previously unset frequencies; any frequency already chosen by the bank is preserved. The bank can select **Daily (every day)**, **Monthly (every month)**, **Quarterly (every 3 months)** or **Yearly (every year)** independently for each subaccount.

Select **Custom period** for either a **Repeating interval**, such as every 45 days, 6 months or 2 years, or **Specific start and end dates** for a period chosen by the bank. A repeating interval requires a whole number from 1 to 32767 and a unit of days, months or years. A specific period requires both dates with the end on or after the start. The form shows the relevant fields and a preview of the chosen period. Switching to a standard frequency clears unused custom settings when saved. The configured period is displayed in the master list, the debit/credit entry form and the statement.

Member deposit interest uses the quarterly minimum month-end method described below. The configured rate is an annual percentage. The other frequency and custom-period fields remain available as bank reference settings; the Quarterly Interest module processes quarterly subaccounts and excludes other configured schedules, loans, and payable accounts.

1. Open **Debit / Credit → Add entry**. Search the member combo by number or name to see their saved balance immediately. The form shows the total across subaccounts and a balance breakdown; choosing a subaccount also highlights that type's balance. The interest rate and the bank's chosen calculation frequency appear beside the selection.
2. Enter the transaction date, a positive debit **or** credit in LKR, and an optional reference and description. Leave the other amount blank or zero. Save the entry; each member and subaccount can have many dated entries.
3. On **Debit / Credit**, choose the member and subaccount, then select **Show debit / credit**. Use **Single date** for one day, or **From date / To date** for an inclusive range. With no end date, the statement runs through today. Earlier amounts are brought forward into the starting balance; changing the period start does not reset the account to zero. For a future From date, also choose an appropriate To date.
4. The statement shows the **Starting balance / brought forward**, period debits and credits, and **Final balance** as of the selected end date. **Final balance = starting balance + credits − debits**. The starting balance includes the saved opening amount and earlier transactions after its opening date. For example, a Special Deposit opening balance of LKR 10,000 plus a LKR 2,000 credit shows LKR 12,000. Running balances include the starting amount and remain correct across pages. A day without transactions still shows the account's final balance.
5. **Reports → Deposit Reports** and **Debit / Credit → Member balances** show four summary cards: starting balances / brought forward, total debit, total credit and final balance. Leave member or subaccount blank to include all authorized records. Open a member's dashboard by clicking their ID or name in the directory or member reports. Its **Balances by member and subaccount** table contains only that member's accounts, including inactive subaccount history. The same single-date, date-range and subaccount filters apply. **View statement** opens that member/type's dated entries with the date filters preserved. Deposit balances require **Debit / Credit → View**; member identity/profile access alone does not reveal the balance table.

**Reports → Registration report** lists registrations across all membership status levels, including applicants, approved members awaiting ledger assignment, pending ledger approval, active, inactive, retired and legacy pending members. Search by member ID/name and filter by status, branch, zonal office or registration date. Registration dates use the record creation timestamp; admission and Board admission dates are separate columns. Status counts cover all matching registrations, and CSV export includes every matching page. Both ID and name links open the individual member dashboard. The report requires **Members → View** and uses the existing branch, office and lager access rules.

Administrators grant independent **Debit / Credit → View, Add and Edit** permissions in **Users & access** or **Roles & permissions**. Assigned districts restrict member choices and saved entries. Existing member, payment-plan and opening-balance permissions do not automatically grant transaction access. A member's profile links to the module when the user has permission.

The entry form's **Saved member balance** updates when the member or transaction date changes. It includes opening amounts effective on or before that date, plus saved credits minus debits through that date. Opening amounts are treated as starting balances on their balance date: entries before that date for types with a saved opening amount are excluded to avoid counting historical amounts twice. A type without a saved opening amount uses its complete transaction history through the selected date. Balances before the opening date use transactions only. Unsaved amounts and the saved entry being edited are excluded from the displayed balance. An account with no saved amounts shows zero; balances can be negative.

Users with **Debit / Credit → Add**, **View** or **Edit** can read these balance summaries within their assigned districts, including the opening amounts needed for the balance. This does not grant access to the Opening Balances pages or changes to opening records. Balance lookups are read-only and are not cached.

Editing an entry allows correcting its date, amounts, reference and description while retaining its original member, subaccount and creator. Inactive subaccounts retain their history and existing entries remain editable; new entries require an active type. Recorded transactions protect their member and subaccount from deletion. Debit / credit entries cannot be deleted, including by administrators. Use **Correct with opposite entry** to retain the original and post a linked opposite amount with a required reason.

## Quarterly deposit interest and annual carry-forward

**Quarterly Interest** covers both member Subaccounts and separate Child Deposits. Each member/type or child/deposit account is calculated independently from its own opening amount and dated deposits/withdrawals. Member calculations include Fix Deposit top-ups and released withdrawals. Monthly Payment Plan agreements are not deposits until the contributions are recorded in the ledger. Select both account groups or filter by member Subaccount, child, child deposit type or deposit reference.

The default financial year is January–December. Set `FINANCIAL_YEAR_START_MONTH` in `.env` to a value from 1 to 12 before starting a financial year to use a different first month. Saved years retain their actual start and end dates; overlapping posted periods are rejected.

For each quarter, the system finds the three month-end closing balances after all saved deposits and withdrawals. It excludes initial zero months, retains every later month (including a later zero or negative balance), and calculates **interest = lowest eligible monthly balance × annual rate ÷ 100 × eligible months ÷ 12**. An all-zero quarter has zero eligible months and earns no interest. The annual rate comes from the source deposit subaccount; child deposits retain their configured age-based rates. At 8%, balances of 2,000.00, 3,000.00 and 1,500.00 produce LKR 30.00. A following quarter with a 1,300.00 minimum produces LKR 26.00; accrued interest for those two quarters is LKR 56.00. Quarterly interest is rounded to cents using half-up rounding. A month before an account exists has a zero balance. A zero or negative minimum earns zero interest; incomplete quarters remain pending.

Open **Quarterly Interest**, select the financial year and optional member/type filters, and choose **Show quarterly interest**. This preview is read-only. **Calculate & save** stores each account's calculation with its month-end balances and rate. Drafts update from current bank rates while the year is open; after year-end, the last saved annual rate is retained so next year's rate cannot revalue last year's interest. If a historical year has never been saved, set the applicable bank rate before calculating it.

For deposits with a linked payable account, **Review quarterly posting → Post completed quarterly interest** credits that payable account after each completed three-month period. Main deposit principal never increases. The hourly `process_deposit_interest --post-ended` command posts completed current-year quarters as well as closing ended years. Each immutable `DepositInterestQuarter` retains monthly balances, eligible-month count, minimum, rate, amount, destination, actor, timestamps and ledger reference, including zero-interest periods. Row locks and unique period constraints prevent concurrent duplicate postings. Year-end closing reconciles the existing quarterly credits without posting an additional annual credit. Posted quarters lock earlier amounts, opening details and affected pension dates, and keep their rate snapshots after later rate changes.

For deposits without a payable account, interest accumulates without quarterly capitalization. After the last day of the financial year, **Review year-end posting** shows the calculation and allows **Post annual interest & carry forward**. This credits the annual sum once, dated on the last day of that year. The closing ledger balance plus annual interest becomes the next year's brought-forward opening balance. The original imported opening balance and all transactions are retained. **Opening Balances → select member → Show balances** also displays the annual carried-forward amounts. Posting is atomic and repeatable without duplicate credits; zero-interest years close without inserting a zero-value transaction.

Posted years and their journal entries cannot be edited or deleted. Opening amounts, opening dates and transactions on or before a closed account year are protected; new-year deposits and withdrawals remain available. A changed balance or rate between review and posting requires another review. Earlier draft years must be posted or removed before a later year is closed.

**Exclude transition quarters:** the whole calendar quarter containing a child's configured age-threshold birthday earns no interest. Other completed quarters remain eligible: earlier quarters use the below-threshold rate and later complete quarters use the from-threshold rate. The excluded quarter is not prorated and is marked **Excluded** with the birthday date. A birthday on the first or last day still belongs to that calendar quarter. Leap-day children reach the rate-change age on 1 March in non-leap years, matching the existing age calculation. This bank rule replaces the earlier selectable birthday methods; unposted drafts recalculate under the confirmed rule, while posted history remains fixed.

For member Subaccounts, enter **Pension date** when registering or editing the member. The calendar quarter containing that date earns no interest for that member's payment accounts; all other completed quarters are calculated normally. For example, a pension date of 15 May excludes Q2 (April–June); Q1, Q3 and Q4 still contribute when complete. A parent's pension date does not exclude the child's separate deposit accounts. A pension date cannot be changed if doing so would alter an already posted interest year. The annual total and next-year opening balance include only eligible quarters.

Annual child interest is credited to the child deposit's own ledger on 31 December and becomes that account's next-year brought-forward opening balance. It is not credited to the parent member's ledger. The child statement also shows saved annual interest and carried opening balances. Posted child years protect the child's member/date of birth, the account's opening details and historical amounts. Each account's old rate rules remain saved when the bank changes rates for the next year.

Grant **Quarterly Interest → View** to read reports, **Add** to calculate/save, **Edit** to post a year-end calculation, and **Delete** to remove an unposted draft. District assignments apply throughout. Debit / Credit permissions do not grant these permissions automatically.

The automatic processor can run unattended:

```bash
python manage.py process_deposit_interest --post-ended
```

It processes both member Subaccounts and Child Deposits, refreshes saved current-year calculations and posts ended years once, oldest years first. The first run starts in the current financial year; subsequent runs retain that starting year. Use `--from-year 2025` to explicitly include earlier years. Configure annual rates and record members' pension dates before closing a year. Birthday and pension quarters are automatically excluded. Run this command hourly with the operating system scheduler; it uses the application's Asia/Colombo date and will carry annual interest forward on the first run after year-end. Scheduler failures return a nonzero exit code and identify affected accounts without stopping unaffected accounts.

On a Linux host with cron and `flock`, run `python manage.py install_interest_schedule` to display the exact schedule, or `python manage.py install_interest_schedule --install` to install it for the current operating-system user while preserving other jobs. It runs at minute 15 of every hour, including while the web app is stopped, and logs to `.interest-scheduler.log`. The host and cron service must be running. Reinstall the entry after moving the project to a different directory or deploying to another server.

## Child Deposits

Run `python manage.py migrate` to add **Children**, **Child Deposits** and **Child Deposit Types**. A member can have any number of children, and each child can have any number of deposit accounts, including multiple accounts of the same type. Child deposits have their own balances and do not change the parent's separate member payment balances.

1. Open a member profile and choose **Children**, then **Add child**, or use **Children → Add child** in the workspace. Select the parent member, enter the child's **Name** and **Date of birth**, and save. Member selection stays fixed on a saved child record.
2. An administrator can configure **Master data → Child Deposit Types**, including a separate **Rate changes at age**, **Rate below this age (%)**, and **Rate from this age (%)** for each deposit type. The initial **Child Savings** type uses **8% below age 18** and **5% from the 18th birthday**. These values can all be changed; for example, another type can use 9.5% below age 21 and 6.25% from age 21.
3. On a child profile, choose **Open deposit for this child**. Select the child deposit type, opening date and opening amount. The form previews the rate for the child's age on that date. Each account receives its own deposit reference. The opening date and amount stay fixed after transactions are recorded.
4. Open an account and select **Add debit / credit**. Enter the transaction date and a positive credit or debit, leaving the other side blank or zero. The form shows the saved balance before this entry and the configured rate for that date. A transaction cannot predate the account's opening date.
5. **Child Deposits** lists each account's balance and configured rate as of a chosen date, with optional member, child and deposit-type filters. The total includes all filtered accounts across pages. Each account's statement supports single-date and inclusive date-range filters, carries forward earlier amounts, and shows dated debits, credits and running balances. Final balance equals the opening amount plus saved credits minus debits through the selected date.

Rates follow the child's completed age on the selected date, changing automatically at the type's configured birthday. Every dated entry retains the configured rate at the time it was saved. Editing an entry's note or amount preserves that rate; changing its transaction date refreshes the rate using the current type rules when the year is open. Later bank rule changes affect current rate displays and new entries while retaining existing entry rates. The Quarterly Interest module calculates and posts child deposit interest using the method above.

Administrators grant independent **Children** and **Child Deposits** View, Add, Edit and Delete permissions through **Users & access** or **Roles & permissions**. Child Deposits View/Add/Edit permissions cover accounts and dated entries; Delete applies only to unused accounts, never to dated entries. Parent member, opening-balance and member payment permissions do not grant these permissions automatically. All child and deposit records, forms, balances and lookups follow the parent member's assigned district. Child-only viewers cannot see deposit balances without Child Deposits View permission. Add-only operators can select authorized identities and save records without viewing statements. **Child Deposit Types** is a shared master managed by administrators; operators with View can read its rules.

Children, child deposit types and child accounts cannot be deleted, including unused records. Mark them inactive to preserve their history and stop new accounts or entries. Historical entries remain editable with the appropriate permission. Dated entries cannot be deleted. Use **Correct with opposite entry** to record a linked correction with the opposite amount and a reason.

## Setup on another machine

Python 3.12+, PostgreSQL 14+ and Node.js 20+ are required. Use a Python version supported by the Django release in `requirements.txt`.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set your PostgreSQL connection and a new DJANGO_SECRET_KEY in .env.
# Create the member_module PostgreSQL database using your PostgreSQL tools.
npm ci
npm run build:css
python manage.py migrate
python manage.py bootstrap_admin
python manage.py runserver
```

`bootstrap_admin` creates a random initial password only when the `admin` account does not already exist. It saves credentials to an ignored, owner-readable `.admin-credentials` file. It does not reset existing passwords.

## Member information

District, derived province, zonal office, required department, optional subdivision, member number, computer number, full name, monthly salary in LKR, office and private addresses, office/mobile/home phone numbers, admission date, gender, NIC number, and Applicant/Active Member/Inactive/Retired membership statuses are supported. Office address is required. Department is required for member registration and updates. Ledger fields are excluded; assignment follows Board Approval. Computer number, office/home phones and subdivision are optional. A department with a subdivision can be selected even when the member’s subdivision is left blank.

The hierarchy is **District → Zonal office → Lager → Members**. A lager has a name, globally unique code and a required zonal office; its district is derived from that office. Lager names must be unique within a zone and may repeat in different zones. Department and lager selections are mandatory in member forms and model validation. Registration limits lagers to the selected zonal office and rejects mismatched assignments on the server. The Lager master supports district, zone and name/code filters. Member directory zone filters narrow the lager choices, and CSV exports follow the same member filters. Lagers with members cannot change zone or be deleted. Inactive lagers remain available only for existing assignments during editing. Each zonal office also has subdivisions. A department belongs to a district and zonal office, with an optional subdivision. The member form derives district and zonal office from the selected department. Existing inactive selections remain available when editing historical records. Zonal offices, subdivisions and departments with linked records cannot move to a conflicting parent. Linked master records are protected against deletion; mark them inactive to retain history. The existing `OfficeLocation` database model and `/offices/` URLs are retained to preserve existing references, with “Zonal office” used in the interface and exports.

Run `python manage.py migrate` to move existing district lagers to zonal offices. Migration `0020_lager_zonal_office` infers zones from their registered members. A lager used across multiple zones is split by zone, preserving member IDs and all their financial records; additional copies retain the name and receive unique codes. An unused lager is assigned automatically only if its district has exactly one zone. Ambiguous unused lagers stop the migration before any data changes: supply an explicit mapping such as `LAGER_ZONAL_MIGRATION_MAP='{"12": 4}' python manage.py migrate` (lager ID 12 → zonal office ID 4 in its existing district). Historical unassigned members still need a department and lager when edited. Rolling back requires resolving lager names repeated across zones in the same district first.

Open a lager's name or **Activity** link in **Lagers** to see its members' saved activity together: opening balances by subaccount, monthly payment plans, deposit debit/credit entries, Fix Deposit accounts, loan issues/repayments/assessed interest/settlements, withdrawal requests and reviews, children and their deposit accounts/entries, and saved member/child quarterly interest calculations. Filter by member, activity type and date range; export all matching records to CSV, including records beyond the displayed page. Member profiles also link to their Lager activity.

Activity follows each member's **current Lager assignment**, including inactive members and their children. Moving a member to another valid lager carries all their existing activity into that lager's report, without changing financial records. This is a report of saved records, not an audit log of deleted records or previous edits. Account summaries use the existing opening-date and transaction balance rules: closing balances are as of the end date, debit/credit totals cover the selected dates, and loan balances remain separate. Interest snapshots and withdrawal requests/reviews do not add a second amount to the posted deposit ledger. The activity-type filter affects the records table; summaries cover all modules the user can view for the selected member(s).

Lager activity and CSV export require **Lagers → View** and assigned-district access. Each section additionally requires its existing module's **View** permission; Lager access alone grants no financial or member-record access. Both member and child interest calculations follow **Quarterly Interest → View**, as in the existing interest module. Member and child deposit summary access follows **Debit / Credit → View** and **Child Deposits → View** respectively. Add/Edit permissions do not grant report access. No separate Lager financial records are stored; all activity is selected through the authorized members currently in the lager.

For transfer history, open **Lagers → Member-wise report** (`/lagers/<id>/members/activity/`) or **Branches → Branch activity** (`/branches/<id>/activity/`). These reports use permanent member ledger ownership, with one row per member ledger period, including members who transferred out. Filter by member number/name or ledger status; branch reports also filter by lager. Source branches retain frozen closing balances and the receiving branch sees carried opening balances and current balances. Transactions posted on the same transfer date are attributed to their original ledger, and audit revisions do not increase transaction counts. Member and child deposit postings, balances and loan obligations are shown separately. Use **View activity** for individual ledger records, account balances and the linked transfer trail; the receiving ledger's **Include previous linked ledgers** filter includes accessible earlier activity.

Both reports require **Member Ledgers → View**, the location's **View** permission and existing branch/lager access. Financial columns also require their module's **View** permission. CSV exports include every matching ledger period and leave unavailable financial columns blank. Balances are current for active ledgers and frozen at the transfer date for historical ledgers; the report does not combine balances across ledger periods, which would double-count carried funds.

Member, computer and NIC numbers must be unique. NIC accepts either 12 digits or 9 digits followed by V/X. Phone numbers accept 7–15 digits with common formatting. Monthly salaries cannot be negative. Admission dates cannot be in the future. Number identifiers are normalized to uppercase. CSV exports respect directory filters and escape spreadsheet formula prefixes.

## Development and checks

Activate the virtual environment and install the development tools once:

```bash
source .venv/bin/activate
pip install -r requirements-dev.txt
npm ci
```

Format all source files and check their formatting with:

```bash
npm run format
npm run format:check
```

Black formats Python, djLint formats Django templates, and Prettier formats JavaScript, source CSS, JSON, Markdown and SVG. Editor defaults are in `.editorconfig`. Generated CSS and lockfiles are excluded from formatting; rebuild Tailwind with `npm run build:css` after changing templates or source CSS.

```bash
npm run watch:css            # Rebuild Tailwind when templates/styles change
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py test members
python manage.py test config # Session security integration tests
npm run test:session         # Browser inactivity and tab coordination tests
```

The integration suite uses a separate `test_member_module` PostgreSQL database, which Django creates and removes. The configured database user must have permission to create test databases. Tests cover registrations, identifier uniqueness, district/office matching, inactive records, protected deletions, CSRF, authentication, templates, filtering, exports, master record management, per-action permission checks, role grants/revocations, and custom account administration.

Compiled CSS is included at `static/css/tailwind.css`; the interface needs no external CDN, fonts or JavaScript framework.

## Deployment

The deployed AWS Ubuntu configuration and service commands are documented in
[deploy/README.md](deploy/README.md).

Set `DJANGO_DEBUG=false`, a strong `DJANGO_SECRET_KEY`, the actual `DJANGO_ALLOWED_HOSTS`, and PostgreSQL credentials in environment variables. Use HTTPS and a production WSGI/ASGI server. Secure cookies are enabled when debug is disabled. Run `python manage.py collectstatic` and serve `staticfiles/` through your web server. Run `python manage.py check --deploy` with production configuration before deployment. Back up PostgreSQL regularly. `.env` and `.admin-credentials` must stay private.

Province names remain stored in full. A separate `province_short_name` field is available in the District master, automatic registration and department fields, master lists, member profiles and CSV exports. The migration fills editable suggested short names for existing recognized provinces without changing their full names.

The interface uses the supplied EDCS logo with maroon and gold accents. Fields use dark labels and entered text, 2px contrasting borders, larger input text, visible keyboard outlines, and textual required/optional/error indicators. Automatically filled province fields use a dashed border and explicit labels. Department appears immediately after Subdivision and continues to fill its related location fields when selected.

The member’s office address and office phone are entered manually and remain blank on new registrations until supplied. Selecting a district, zonal office or department does not fill these contact fields. Existing saved addresses and phone numbers are preserved when editing.

## Salary contributions and payment-plan allocations

Apply migrations (`python manage.py migrate`) and open **Debit / Credit → Receive contribution**. The same action is available on a saved Payment Plan. Enter the member, received date, actual salary deduction/contribution amount, and optional reference. Choose **Preview allocation**, review the category amounts, then **Save contribution**. This records money actually received; it does not connect to or deduct funds from an external payroll.

The current plan must be effective on the receipt date and contain positive category amounts. When the received contribution equals the plan total, the configured amounts are allocated automatically. For a higher or lower receipt, enter each category's actual **Allocated amount** in the preview. No ratios are calculated. Blank/zero plan categories are excluded. A positive inactive category blocks allocation until the plan is reviewed. Optionally choose a single configured category for a category-only payment, such as Pension LKR 250 against a configured LKR 400.

For the example plan Fix Deposit 200, Special Deposit 500, Pension 400, Funeral 100 and Scholarship 300 (total LKR 1,500), receiving LKR 1,500 uses those exact amounts. Receiving LKR 3,500 instead allows a manual split, for example **200, 2,500, 400, 100 and 300**. Allocate the receipt exactly, or use **Add Another Account** to split the unallocated amount between database account types. For example, receiving LKR 3,000 and allocating LKR 1,700 through the standard plan leaves LKR 1,300: Loan 600, Danajaya 200 and Children’s Account 500. Each account row shows the balance remaining after that row, and can be edited or removed before posting. Debit / Credit entry screens show these receipt remainders for the selected member as amounts already credited, alongside their current account balances. The plan allocations plus remaining credit must equal the receipt exactly before posting; negative amounts, extra categories, incomplete entries and excess decimal places are rejected. Changing amounts requires a new preview. A category may receive zero in a manual split; its allocation is retained without inserting a zero-value ledger entry. Earlier posted receipts keep their original amounts and snapshots.

All valid contributions post immediately, including amounts below configured plan
amounts and single-category credits. Allocation previews and posting recheck the
current plan, accounts, permissions and ledger scope. All category credits post
atomically under the operator's identity. Receipt operation keys prevent duplicate
credits on repeated submissions. Changed inputs or plans require a fresh preview.

**Contribution receipts** shows posted amounts and links to the saved allocation
snapshot and statements. Historical approval records remain read-only.

Receipt-linked entries and allocations cannot be edited or deleted independently; plans referenced by posted receipts are retained, while future plan amount edits do not recalculate earlier receipts. Normal statements, balances, quarterly interest, permanent ledger events and Lager activity use the resulting category credits. Permissions reuse **Debit / Credit** Add/View and assigned districts; no separate Payment Plan management permission is granted by contribution entry access.

### Fixed monthly plan amounts

The **Fixed amount** checkbox is available only beside contribution amounts in **Payment plan templates**. Subaccounts defines account categories without a fixed setting. Member plans inherit fixed status from assigned template rows and display the lock without a separate checkbox. Different templates may use different amounts for the same subaccount.

Enter the amount and mark it fixed before saving a template; later edits cannot change the amount, remove it with zero, or unlock it. Fixed template rows remain locked when assigned to a member. Saved fixed member amounts are retained when applying another template. Variable rows and custom member-plan amounts remain editable. Changes to templates do not change existing member plans. Create a new template when a different fixed amount is needed. Migration 0027 preserves existing fixed locks before removing the earlier Subaccount setting. Server validation enforces the lock, including altered form submissions and Django administration edits.

This setting only locks plan configuration. Higher/lower receipts can still be allocated manually; below-plan amounts post immediately after validation. Posted transactions and interest calculations retain their existing behavior.

## Lager master officer and mandatory EPF

### Ledger-based member access

**Lager assignment** is the access boundary for ordinary system users. The Lager's maintenance officer links to the existing system user and their unique, current EPF profile. Member Ledger listings show **Ledger Code** and **Assigned System User's EPF Number**. Active pages show the member's current Lager and assigned EPF; historical officer/EPF snapshots remain separate for audit purposes.

Non-administrators need an assigned Lager, a valid EPF, the relevant module permission, and assigned access to both its district and zonal office. Missing any assignment or the EPF means no member/financial access. Staff status, broad module permissions and historical individual officer responsibility do not bypass this restriction. Administrators retain full access. Shared lookup data for an authorized transfer destination does not grant access to that destination's members.

Unassigned applicants and approved members can be registered/reviewed within the user’s authorised branches and zonal offices. After ledger assignment, ordinary member and financial access continues to require the assigned ledger. The boundary applies to member/child directories and detail URLs, registration and edit dropdowns, opening balances, plans, statements, debit/credit entries, child deposits, contribution receipts and allocations, loans/repayments/withdrawals/settlements, interest calculations/posting, reports, CSV exports and dashboard member totals. Posting services and request-context model writes recheck current ownership; changing the Lager assignment or moving a member takes effect in existing sessions. EPFs cannot be removed and assigned officers cannot be deactivated through user administration until their ledger masters are reassigned.

As configured for this system, **only Administrators may access historical approval requests for other users' ledgers**. Member-linked requests retain their source Lager/member identity. Historical pending requests also require current member access. Old requests cannot be executed; use the normal activity forms for new changes. Completed audit history and frozen original ledger pages remain available to the authorized source/receiving Lager owners; receiving-office updates do not expose current foreign-member data through historical filters or transfer labels.

Apply migration `0025_lager_maintenance_officer`, then open **Master data → Lagers**. Select a Ledger Maintenance Officer; all active users with a valid recorded EPF are available. The officer dropdown includes EPF and name, and the required EPF field is filled from the officer profile. Master creation/editing, including advanced Django administration, cannot save without an active officer and their EPF. Configure missing EPFs in **Users & access**. No EPF values or master assignments are guessed for existing data.

On **Ledger Assignment**, selecting the lager uses its configured officer and EPF. The server validates the master and officer before activation. Registration does not require or expose a ledger assignment. An unassigned master must be configured before assigning an approved member to it. Changing the master immediately changes access for its assigned members and supplies the officer for later ledger assignments; existing member-ledger officer snapshots and handover history remain intact. **Member Ledgers → Change officer** records individual responsibility history and does not grant access to another user's Lager.

## Member details and audit history

Migration `0029_member_branch_audit_gender_balance` changes visible District labels to **Branch** while retaining existing record IDs, URLs and integrations. **Computer number**, **Title / Salutation** and **Date of birth** are required in member registration and edit forms. **Monthly salary** is optional reference information and does not drive transactions. Existing records with missing identity details are retained and must be completed on their next edit. Member profiles show the monthly plan contribution total and the total of posted contribution receipts; pending approvals do not count as received money.

**Master data → Titles** manages salutations, stable codes, display order, and active status. Used title names are protected; mark them inactive to retain member history. Gender remains member identity data and is derived with date of birth from a new or changed Sri Lankan NIC. Existing gender-master permissions migrate to the corresponding title permissions.

**Member audit history**, also linked from each profile, records additions, edits and successful deletions from this change onward. Each event retains the timestamp, actor name/EPF when known, and before/after field values. Ordinary viewers follow their current member/branch/ledger access. Administrators can inspect retained events for deleted members. Member saves and queryset updates record audit events atomically; member bulk creation is rejected in favor of individual saves. Events cannot be edited or deleted through the application. Updates without request context record an unknown/system actor. Earlier unrecorded actors and changes cannot be reconstructed. Existing permanent ledger protections still prevent deleting members with retained ledger history.

## Multiple accounts for remaining contributions

Apply migration `0030_multiple_remaining_account_allocations`. **Receive contribution** retains its standard plan allocation behavior. Below it, **Allocate remaining balance** lets users choose active account types from the existing database, enter an amount, and use **Add Another Account** or **Remove** to adjust the split. Available balance, allocated total and running balances update immediately. All allocations must match the received amount before saving; missing accounts, nonpositive amounts, over-allocation and excess decimal places are rejected on the server as well as in the form.

Each remaining allocation creates its own receipt allocation and credit in the selected member/account ledger, even when the same account is also in the standard allocation or appears more than once. The entire receipt posts atomically, retains duplicate-submission protection, and posts immediately after the existing allocation and financial checks. The receipt history and receipt detail show the complete standard/remaining breakdown and saved running balances. Earlier receipts retain their original entries and snapshots. **Add Debit / Credit** also lists the individual remaining contribution credits already included in the member’s balances.

Run `npm run test:contributions` for the live balance calculation tests and `python manage.py test members.test_remaining_allocations` for receipt, ledger, posting and validation checks.

## Posting corrections and the central Audit Logs module

Apply migration `0031_central_audit_and_posting_corrections`. Member and child debit/credit entries cannot be deleted through workspace routes, advanced administration, instance deletion, queryset deletion or cascading deletion. The retired Debit / Credit Delete permission and existing grants are removed. Editing requires the module’s Edit permission on both HTTP requests and request-context model saves. Existing receipt, posted-interest, historical-ledger and Fix Deposit servicing protections continue to apply.

In a statement, choose **Correct with opposite entry**. A mistaken credit produces a debit for exactly the same amount; a mistaken debit produces a credit. The account and opposite amount are fixed, the operator supplies the date and correction reason, and the original stays saved. Each entry can have one direct correction; duplicate corrections are rejected. Corrections need Add permission and current member/ledger access. Linked amounts, accounts and dates cannot later be rewritten; authorized edits can amend notes/references. If another correction is needed, correct the correction. Fix Deposit entries with loan/withdrawal activity retain their servicing restrictions. A credit that reverses a debit is not treated as a newly received contribution.

**Administration → Audit Logs** uses the separate `members_auditlog` table. Filter by module, action, date range, record/reference or actor; open a log to inspect the before/after values, actor name/EPF and timestamp. Model saves/deletions and role, permission, branch and office assignment changes record business/access events. This includes user/member creation, master data, contributions and allocations, payment plans, member/child postings, loans, withdrawals, transfers, ledger officer assignments, approval decisions, sign-ins and sign-outs. Member queryset updates are audited; debit/credit bulk creation/updates are blocked in favor of individual saves. Application writes and their audit events share request transactions. Logs cannot be edited or deleted and retain source/actor identities after those records are deleted. Password values/hashes, credentials and approval request bodies are excluded; password changes are represented only by redacted markers.

Grant **Audit Logs → View** separately. Business log access also requires the relevant module’s View permission and the user’s current member/branch/office/ledger scope. Grant **User & role security audit logs → View** as well to inspect user, role and authentication history. Administrators can inspect all logs. The migration imports previously recorded member, ledger, approval and administration history with its original timestamps and actors. Earlier actions that were never recorded cannot be reconstructed. Direct SQL and unsupported bulk integration writes are outside the model audit workflow; integrations must use audited model/service saves and explicit actor context.

## Administrator financial year-end review

The system already closes member Subaccounts and child deposit accounts through **Quarterly Interest**, and the existing hourly `process_deposit_interest --post-ended` job carries ended years forward. Migration `0032_explicit_year_openings_and_closing_approvals` extends those same account-year records with a separate year opening, effective opening date, and period debit/credit totals. It does not replace the original `OpeningBalance` / `OpeningBalanceAmount` rows or the child deposit’s original opening, and it does not post principal carry-forwards as additional transactions. The pre-interest `closing_balance` retains its existing meaning; **final closing** is `closing_balance + annual_interest` for capitalized interest, or `closing_balance` when interest is credited to a payable subaccount; it must equal `next_opening_balance`.

Administrators can use **Administration → Year-end closing** to preview all established member and child accounts, including inactive accounts and zero-interest/negative balances. After the financial year ends, enter an approval reason, confirm the review checkbox, and choose **Approve & close financial year**. This is explicit administrator approval under the existing administrator-direct-processing policy. The action reuses the existing account-year posting services, revalidates reviewed balances, posts any outstanding annual interest once, and creates an immutable approval batch in `FinancialYearClosing`. Its read-only history and Audit Logs retain the administrator, reason, time, account references and matching final-closing/next-opening amounts. Failed batches roll back their calculations, journal entries and audit writes together. No financial year is closed merely by opening its preview.

For newly calculated account-years, `year_opening_balance + period_credit - period_debit` must equal the pre-interest balance. A prior posted account-year must be contiguous, and its final closing must equal the following year’s opening. Skipped years and inconsistent existing carries require review; they are not silently repaired by changing manual balances. An account first imported/opened during the year retains that original effective date and amount. Historical posted snapshots remain unchanged; where their year-opening metadata was never captured, the review displays a read-only derivation from preserved original openings and transactions.

Repeated approval of the same financial review returns its existing batch. Per-account/year uniqueness and existing posting locks prevent duplicate interest or carry-forwards. If an additional historical account is legitimately imported later, a fresh review can cover it: already-posted accounts are skipped, and only outstanding account-years close. Earlier batch snapshots stay intact. This does not introduce a global period lock or alter the existing manual opening entry workflow. Future transactions, statements, member balances, loan servicing and transfer calculations continue using the same original-opening-plus-journal accounting rules, so principal is never counted twice.

The existing scheduled processor remains responsible for automatic yearly calculation/posting and next-year draft calculations. Its already-configured starting-year and historical-rate review policy is retained; explicit `--from-year` remains the way to authorize processing earlier years. New tests are in `members.test_year_end` and verify original-data preservation, closing/opening equality, idempotency, stale reviews, atomic rollback, inactive/child accounts and non-January financial years.

## Member ledger sheets

Open **Reports → Member ledger sheets** to see every accessible member's account
closing balances and loans payable. Search by member number, name or computer
number, or filter by lager. Select a member to open their printable ledger sheet;
the same link is available on member profiles, current ledger pages and lager
member activity reports. CSV export includes all matching members and one row per
visible account, across every page of the report.

Select a member account to open its transaction statement with the saved opening
amount, posted debits and credits, and running balance. Registered accounts with
no postings show zero. Child accounts, member loans and deposit-secured loans have
separate totals. The report uses today's posted balances and existing opening
balance rules; unpaid contribution plans are not added to account balances.

Select a member loan to see principal, interest and charges still payable, overdue
amounts, remaining unpaid monthly instalments and the current repayment schedule.
Users with **View Loan Repayment** also see dated payments, source and references,
principal/interest splits, cash received or reversed, recorded repayments net of
approved reversals, and interest waived separately. Partially paid and overdue
monthly instalments remain in the remaining-month count. Disabled and settled
issued loans retain their balances and history in the report.

Access follows the existing branch, office and assigned lager scope. Each financial
section requires its existing View permission; the report creates no financial
postings, approvals or interest calculations and requires no database migration.
Run `python manage.py test members.test_member_ledger_reports` for reconciliation,
remaining months, repayment reversals, CSV safety and permission checks.

## Member balance inquiry

Open **Member Balance** in the sidebar, or **Current balance** on a member profile. Select a member and month, then choose **Check balance**. The current month ends today; past months end on their last calendar day. Future months are rejected. This read-only module requires **Debit / Credit → View** and follows the user's current branch, office and assigned ledger access. No new database migration is required.

The monthly reconciliation is **opening / brought forward + paid contribution credits + other credits + posted quarterly interest − debits = current bank balance**. Earlier movements carry forward; each account's saved opening amount replaces only that account's earlier transactions. Contribution receipt allocations and posted annual interest are classified from their existing ledger entries and counted once. Unpaid scheduled plan amounts and pending approvals never increase the balance. The current payment plan is shown as a reference, including when reviewing a historical month; posted receipts retain their original allocation amounts. Child deposit balances and outstanding loans remain separate.

The account breakdown and detailed transaction history show the final posted balance across the member's subaccounts. History can include all effective transactions through the selected date or just the selected month; running balances retain earlier amounts across pagination. Saved opening amounts appear as dated opening events in history and are listed separately from monthly credits in the reconciliation.

The quarterly interest panel uses the existing minimum month-end balance calculation, annual rate divided by four, configured financial year and pension-quarter exclusions. It shows completed quarters for the financial year containing the selected month, with unposted interest and an illustrative balance including that year's unposted interest shown separately. Partial quarters are excluded. Year-end interest already credited to the ledger is included in the bank balance without being added again as unposted interest. Historical months exclude later quarters even when the year has since been posted.

Run `python manage.py test members.test_member_balances` for the inquiry's balance arithmetic, paid-only contributions, historical dates, opening rules, pagination, quarterly interest and access checks.

## Child deposits from remaining contributions

**Receive contribution → Allocate remaining balance → Account** now includes active **Child deposit types** alongside member payment accounts. Choose a child deposit type, then the child's registered deposit account and the amount. The account list follows the selected member and selected type, including when adding more allocation rows. Register the child and deposit account in **Child Deposits** first if they do not already exist. Posting to a child account requires **Child Deposits → Add** as well as **Debit / Credit → Add** and current access to the member's assigned ledger.

Apply migration `0033_child_receipt_allocations` with `python manage.py migrate`. It adds a permanent link from each child allocation to its actual child deposit credit. Member allocations continue to use their existing payment transactions. Each allocation has exactly one destination, and a child credit must match its receipt's member, date and amount. Existing member receipts retain their original destinations and amounts.

A receipt may split the remainder across member accounts, several children, or several accounts for the same child. Child allocations create dated credits in **Child Deposits**, with the configured entry rate, receipt reference, permanent ledger history and audit record. They affect child statements, balances and quarterly interest, and are excluded from the parent's member-account balance and member remaining-credit total. Receipt details retain the child, account and type names as a snapshot and link to the child statement for users with Child Deposits View permission.

All plan allocations and remaining allocations must still equal the received amount. Below-plan receipts post their member and child allocations immediately after validation. Posting remains atomic and duplicate submissions cannot credit the child twice. Foreign-member accounts, inactive children/types/accounts, accounts opened after the receipt date and changes after preview are rejected. Receipt-linked child credits cannot be edited or deleted independently; use an opposite entry for corrections.

Run `python manage.py test members.test_child_contribution_allocations members.test_remaining_allocations` and `npm run test:contributions` for the child/member allocation, receipt, permission, posting and balance checks.

## Child accounts in Debit / Credit

**Add debit / credit entry → Account** accepts member payment accounts and active child deposit types. For a child type, select the child's registered deposit account and enter a debit or credit. The existing child entry form validates the posting, including account ownership, positive amounts on one side only, opening dates, active records and closed interest periods. Child entries require both Debit / Credit Add and Child Deposits Add permissions, retain the configured child rate, actor and audit/ledger history, and appear in Child Deposits. They do not create a second member transaction or contribution receipt. Existing member entries, edits and opposite-entry corrections keep their financial and permission checks.

The entry screen shows child accounts and their balances separately from member balances. Selecting a child account displays its latest ten transactions through the transaction date, including payments received through contribution allocations, with running balances and a link to the full statement. Changing the member, account or date refreshes the displayed amounts. Balance lookups retain the existing child View/Add/Edit permission rules; transaction history and statement links require Child Deposits View.

**Debit / Credit → Account** also includes child deposit types. Select the member, type and child account to see its full statement with single-date or date-range filtering, earlier amounts brought forward, debit/credit totals, pagination and the final balance. Inactive accounts remain available for historical statements. Authorized child edits and corrections use the existing child entry routes; receipt-linked credits remain immutable.

**Member Balance** now lists child deposit balances and full-statement links for users with Child Deposits View permission. Child totals remain separate from the member's own account total. This update uses existing child deposit tables and needs no additional migration. Run `python manage.py test members.test_child_account_entries members.test_transactions members.test_child_deposits` for posting, balance, history and access checks.

## Account types, contribution templates, and member identity

The supplied `models(1).py` was compared with this application. Existing tables and ledger IDs are retained. The reference names map to the current implementation as follows:

| Reference model                                      | Application model / behavior                                                                                        |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| Branch / ZonalOffice / SubDivision                   | District (labelled Branch) / OfficeLocation / Subdivision                                                           |
| DepartmentType / Department                          | DepartmentType / School (labelled Department)                                                                       |
| AccountType / SubAccount                             | AccountType / PaymentType; `SubAccount` is a public alias preserving existing foreign keys                          |
| InterestFrequency                                    | Subaccount frequency, interval count/unit, or start/end date fields with database validation                        |
| ContributionTemplate / ContributionTemplateItem      | PaymentPlanTemplate / PaymentPlanTemplateAmount                                                                     |
| MemberContributionPlan / MemberContributionItem      | PaymentPlan / PaymentPlanAmount; amounts and fixed flags are copied on assignment                                   |
| User, ledger assignment, transfers, lifecycle, audit | Existing Django users, officer profiles, permanent ledgers, transfers, membership-status records, and audit history |

The reference file's alternate custom user model and registration-approval design are not installed over the existing application workflows.

Account Types groups deposits, loans, shares, payable accounts, and other accounts. Create shared subaccounts under each type. Selecting **Create an interest payable account** creates a separate account type and matching subaccounts. Existing subaccounts migrate to parent account types without changing their IDs. New subaccounts are available to **Legacy / all branches** automatically, including their generated payable subaccounts. Used subaccounts retain their saved account type and branch.

Account Types, Subaccounts, Payment Plan Templates, child records and deposit types/accounts, Fix Deposit rules/accounts, and Loan Masters/accounts are retained permanently after creation. Deletion is blocked for unused records too, including direct deletion URLs, Django administration and ORM bulk/cascade deletes. Use the **Active** or **Enabled** setting in the editor to disable or enable configuration and child accounts. Template account rows remain editable so variable accounts can still be added or removed from a template.

For a member loan, open its dashboard and use **Disable account** or **Enable account** with a reason and Member Loans Edit permission. Disabled loans remain visible with their balances, schedules and history, but cannot receive new financial operations or enter new deductions. Enabling restores availability without changing the loan's repayment status or reopening settled/cancelled debt. Changes are audited. Migration `0058_loan_account_availability` adds this flag with existing loans enabled by default.

Frequency settings support monthly, quarterly, yearly, daily, repeating custom intervals, and specific date ranges. The existing automatic calculation engine remains quarterly; monthly, yearly, and custom schedules require manual interest entries. For deposits without a payable link, these schedules and loan/payable accounts are excluded from quarterly calculations. A main deposit with a linked payable always uses the required three-month rule, even if its legacy frequency setting differs; the account summary displays this effective quarterly period. Quarterly interest is credited to the generated payable subaccount after each completed quarter; the source deposit carries its principal forward without capitalizing that interest. Posted years retain their original accounting treatment.

Templates contain a name, optional description, and monthly subaccount amounts with optional fixed settings. In the template editor, select an account from the dropdown and click **Add account** to add its amount row. **Remove account** removes a variable row, makes the account available in the dropdown again, and updates the total. New accounts appear automatically; saved templates reopen with their selected rows. Saved fixed amounts remain locked. **Assign template to members** accepts selected members or all accessible members, optionally within one department. Existing plans are skipped by default. Replacing variable amounts requires change permission. Assignment is atomic and preserves normal ledger/audit events. A template containing another branch's historical subaccounts is rejected for that member.

The gender lookup table is removed; **Titles** is the new configurable master. Members retain gender as identity data. For a new or changed Sri Lankan NIC during registration, gender and date of birth are derived server-side and previewed in the browser. Existing unchanged NIC records and incomplete import drafts retain their supplied details. Retirement is date of birth plus 60 years, overridden by the recorded pension/retirement date. **Computer name** defaults to the generated short name, remains editable, and shows whether it matches; manual overrides survive later full-name changes.

**Members by department** provides scoped counts, individual members, department/status/search filters, and CSV export. Debit/credit statements label manual entries separately from contribution, interest, and withdrawal postings, including child-account entries.

Apply the schema/data updates with `.venv/bin/python manage.py migrate`. Migrations `0042` and `0043` seed titles, department types, parent account types, generated identity display fields, and the source of linked historical postings. Existing account balances and transaction IDs are preserved.

### Main/payable integrity and migration 0044

Payable account types require a main deposit type. Every generated payable subaccount has a protected `payable_for` foreign key to its main deposit subaccount and must match its branch and parent type. The existing forward links are retained and backfilled into this reverse relationship. Existing links cannot be detached or reassigned, even by turning off automatic creation. PostgreSQL constraint triggers also protect these relationships against direct SQL/bulk writes, and immutable-history triggers protect posted quarterly snapshots and their transactions. Existing posted annual calculations and journal entries are retained without recalculation or new quarterly postings for those same periods. Inconsistent orphan relationships stop the migration for review rather than being deleted or guessed.

### Loan Master, member loans and opening balances

Use **Master data → Loan Master** to configure each product's code, default principal, months, rate and monthly/annual frequency, flat/reducing calculation, eligibility options and active status. Reducing loans use equal principal: interest is calculated on each month's opening principal and payments decrease over time. Amounts use decimal arithmetic; monthly totals equal their rounded principal and interest components, and the final instalment reconciles the balance. For LKR 200,000 over 24 months at 8% annual flat interest, the first monthly payment is **LKR 9,666.66**. The final payment includes the rounding remainder.

Use **Member Loans → Assign loan** for members who have completed Board Approval and validated Ledger Assignment. The member selector shows the current ledger number. Select a product, customise the amount or months, review the preview and save a draft. Submit the draft, record loan approval, then post the approved disbursement. Existing configured loan approval levels are snapshotted at submission and enforce their assigned approvers and self-approval rules. Where no hierarchy applies, a user with **Approve member loans and opening balances** permission makes the loan decision. Product changes affect future assignments; each loan retains its own agreed terms and product snapshot.

Grant the relevant Loan Master, Member Loans, Loan Receipts, Existing Loan Migration and Monthly Loan Deduction permissions in **Users & access / Roles**. Separate permissions control approval, disbursement, rate overrides, rescheduling and settlement-interest waivers. Ordinary branch, zonal office and ledger ownership restrictions apply throughout the loan module. A rate override remains subject to loan approval. Active terms require a rescheduling request and approval; earlier schedules and receipts remain available in the loan history. Rescheduling retains unpaid due interest and approved recoveries, and recalculates future interest on the remaining principal.

Use **Existing Loan Migration → Enter verified opening balance** for manual entry, or **Import CSV / XLSX** to download the column template, upload and review all row errors. Each row represents one existing loan. Supply the original contract and verified principal, interest, remaining months and contractual monthly amounts. The original issue date may be blank when unknown. `ledger_number` may be blank to use the current validated assignment; a supplied number must match that assignment. Use ISO dates (`YYYY-MM-DD`), unformatted decimal amounts, `annual`/`monthly` and `flat`/`reducing`. Spreadsheet formulas are rejected; upload verified values. Files are limited to 2 MB and 1,000 loans. Every row must validate before confirmation; a failed import creates no loans. Reconfirming an imported file is idempotent.

Imported loans await loan approval. Approval creates only the remaining schedule and opening obligation, with a ledger audit record; it creates no new disbursement and no invented historical receipts. For an original LKR 300,000 / 18-month loan with eight instalments left, opening principal 133,333.33, opening interest 16,000.00 and monthly principal/interest 16,666.67/2,000.00, the system generates instalments 11–18 and reconciles the final principal to 16,666.64. Verified overdue amounts are carved out of the earliest remaining contractual instalments and retained as arrears within the same opening balance.

Use **Monthly Loan Deductions → Generate deduction sheet** for a month and assigned zonal office. The sheet shows each member's computer number, current ledger, individual loans and dynamic product totals, and provides summary/detail CSV exports. It retains one deduction instruction per instalment. Generating again adds newly eligible instructions to the same monthly zonal sheet; previously generated unpaid instructions stay in their source sheet. Every user sees only members within their access. Generation and export leave loan balances and received amounts unchanged.

On the loan detail page, **Record actual received repayment** requires confirmation that money was received and reconciled. The receipt is allocated to the earliest unpaid instalment, interest then approved recoveries then principal. Partial payments retain their outstanding amounts; additional payments and early settlement follow the saved product rules. A configured future-interest settlement waiver requires its separate permission. Zero outstanding principal, interest and charges settles the loan and ends further deductions. Suspension stops collection instructions while retaining the debt. Member inactivity also retains the debt and blocks financial writes until the member is eligible again. Ledger transfers retain loan obligations and the original financial records.

Received Date defaults to today in the application timezone and rejects future dates in both the browser and posting service. Entering the amount displays a decimal-based allocation preview before confirmation. Unpaid principal stays in the actual principal balance, and unpaid interest remains separate; the contractual monthly schedule, interest method, rate and term are preserved. Backdated receipts use the selected date and recalculate later receipt allocations in date/ID order, retaining prior allocations and ledger/audit snapshots. Loan Department repayments allow any past received date, including dates before the loan was entered; historical balances recognize the opening obligation before applying these receipts. Disbursed/migrated opening balances, ledger transfers and approved reschedules retain their existing financial correction and approval rules. A full early settlement cannot precede already recorded later receipts. Apply migration `0054` with `.venv/bin/python manage.py migrate` before using the updated repayment workflow.

**Receive Contribution → Allocate remaining balance** also lists each accessible active or overdue loan for the selected member, with its loan name, account number and outstanding balance. The same allocation rows can distribute the receipt across member deposits, child deposits and loans. A loan row displays the shared loan service's principal/interest due, interest-first allocation, actual closing principal and contribution balance for the contribution's Received Date. Saving posts all allocations atomically, links each loan repayment to the receipt, and keeps loan repayments out of deposit credit totals. The existing loan repayment permission, ledger scope, date restrictions and approval rules apply. Each loan may appear once per receipt; combine its amount in that row. Settled and cancelled loans are excluded from new selections, while repeated submissions of an already posted receipt remain idempotent. Migration `0055` adds the protected receipt-to-repayment link without changing existing balances. Run `.venv/bin/python manage.py test members.test_contribution_loan_allocations --noinput` and `.venv/bin/python tests/run_contribution_loans_ui.py` for integration and Chrome verification.

**Debit/Credit → Add entry** uses the same account selector for deposits, contribution/payable subaccounts, child deposits and the selected member's active loans. For a loan, enter a current or past transaction date and a positive credit, review the shared service's interest/principal allocation, confirm it and save. The transaction is stored as a loan repayment rather than a deposit credit. Normal loan debits require the authorised loan adjustment process. Both Add Debit/Credit and Add Loan Receipts permissions and current ledger access are required. Repayment source, actual date, responsible user and allocation are retained in the member ledger and audit records; all three entry paths update the same loan history. Operation keys and a reviewed-balance fingerprint protect duplicate and stale submissions. Run `.venv/bin/python manage.py test members.test_debit_credit_loans --noinput` and `.venv/bin/python tests/run_debit_credit_loans_ui.py` to verify this workflow. `tests/run_debit_credit_ui.py` continues to exercise deposit and child-account entry.

Loan schedules, approval decisions, postings and receipt allocations are retained for audit. Posting operations use transaction locks and unique operation keys to prevent repeated financial postings. The existing fixed-deposit secured-loan workflow remains available. `members.loan_services.generate_deductions` and `deduction_matrix` provide the service boundary for future combined salary deductions.

Run loan tests with `.venv/bin/python manage.py test members.test_loans members.test_loan_repayments --noinput`. Run the real Chrome workflow with `.venv/bin/python tests/run_loans_ui.py`; it uses a disposable database and verifies assignment, approval, disbursement, deduction preparation, received repayments and responsive layout.

### Navigation and loan record access

The left sidebar groups permitted modules under collapsible **Membership**, **Deposits**, **Payments & contributions**, **Loans**, **Reports**, **Organisation**, **Account setup** and **Administration** menus. Empty categories are hidden, the current page's category opens automatically, and menu headings support keyboard activation and mobile navigation. Links continue to follow the user's module permissions, including create-only and loan-approval roles.

For ordinary users, member loan records require the intersection of module permission, assigned branch, assigned zonal office and current ledger ownership. Loan lists, details, financial postings, selectors, deduction sheets, CSV exports and member-linked loan audit records follow that scope. A zonal-office assignment alone does not grant access to other ledgers in the office. Users can work across multiple assigned offices and ledgers; administrators retain full access. Existing loans follow the member's current ledger ownership after transfer. Registration's visibility exception for unassigned applicants does not grant access to any retained loan records. Board Approval retains its separate, centralised applicant visibility.

### Monthly Salary Deduction Report

Open **Reports → Monthly Salary Deduction Report → Generate Report**. Select the year, month and optional district, departments or member, then choose one or more assigned zonal offices. Each office receives its own preview and reference. The report uses each member's saved payment-plan amounts, the unpaid portions of current loan instalments due in the selected month, and effective additional deductions. Master-template defaults are never substituted for member-specific amounts. Settled, cancelled and suspended loans are excluded. Only fully active members with a valid Board Admission Date and validated ledger assignment can be included.

Users need the report's View and Generate permissions. Separate permissions control **Finalise salary deduction reports**, **Submit and email salary deduction reports**, and **Manage additional salary deductions and deduction types**; grant them through Users & access / Roles. Report access follows the existing assigned branch, zonal-office and current ledger boundaries. A sheet containing members outside a user's current access cannot be opened or exported as a partial version of the original official reference.

Use **Additional deductions** within the report to configure deduction types and member-specific amounts. Recurring deductions apply once in every month intersecting their effective date range; one-time deductions apply only in their effective month. Overlapping entries of the same type for the same member are rejected. Deactivate records to stop future deductions while retaining their history. Previously finalised sheets retain the original amounts and source breakdowns.

Review the internal account, loan and additional-deduction breakdown and verify every Computer Number (the member's payroll EPF number). Finalisation is blocked for missing Computer Numbers, changed source data and duplicate member/month instructions. Generate a fresh preview after changing a member plan, repayment schedule or additional deduction. Finalised member-wise amounts, office details and totals are retained. A member can appear in only one finalised salary sheet per month; previously finalised members are excluded from subsequent previews.

**Preview / Print Report**, **Download PDF**, **Export Excel** and **Export CSV** produce a single-office payroll schedule with the department, Computer Number, member name and final deduction amount only. Drafts are visibly identified. A4 PDF output repeats the table header, numbers pages and includes grand totals and Prepared By / Checked By / Authorised By signature areas. Each office has a separate export to prevent mixing office submissions.

For **Send via Email**, configure the recipient in **Organisation → Zonal offices → Edit → Email address** and retain the application's existing SMTP configuration. The application reads that office's current master email address and attaches only its finalised PDF. Delivery status and recipient are retained in submission history. Duplicate successful or pending sends are prevented; failed sends can be retried, while uncertain delivery must be checked before another submission. A physical submission can be recorded separately. No live emails are sent by the automated tests; those use the local-memory mail backend.

Generating, finalising, printing, exporting or submitting the report creates no deposit credits, loan repayments, receipt transactions, General Ledger entries or ledger events. Receive and reconcile the actual salary contributions separately through the existing financial workflows. Run `.venv/bin/python manage.py test members.test_salary_reports --noinput` for calculations, scope, snapshots, exports, email isolation and concurrency checks; `.venv/bin/python tests/run_salary_report_ui.py` exercises the real report workflow in Chrome with a disposable database.

The session workflow can be checked in real Chrome with `.venv/bin/python tests/run_session_ui.py`. It uses a disposable database and verifies stale-marker recovery, manual logout, a fresh login, active typing across tabs and idle expiry without redirect loops.

### Account-to-Account Transfer

Open **Payments & contributions → Account-to-Account Transfer → New transfer**. This separate module supports **Special Deposit → member loan recovery** when a member cannot pay an instalment, deposit-to-deposit transfers, and payable sources explicitly enabled by an account policy. Select the active member, current or past transfer date, source, destination and amount; review the available balance and loan allocation, enter a reason, then save and submit the draft. Source and destination must belong to that member. Future dates, insufficient funds, frozen accounts, minimum balance violations and ineligible loans are rejected. Fixed deposit withdrawals continue through their existing servicing workflow.

Every required approval level must be completed and the recovery basis verified before funds move. Administrators (Django superusers) can approve any pending transfer, including their own requests and levels assigned to other reviewers; use of these privileges is retained in an explicit administrator approval event. Ordinary users must be assigned to the current level and cannot approve their own requests. Reversal approvals continue to require an independent reviewer, including for administrators. Configure module approval levels and account policies under **Transfer policies & approvals**; pending requests retain their assigned reviewers. Existing applicable approval hierarchy records are reused. Ordinary deposits permit recovery by default; policies can restrict sources, require documents, freeze transfers or reserve a minimum balance. Policy changes require **Manage transfer policies and approval levels**. Users also need the existing financial posting permissions for the entries they approve.

Posting atomically debits the source and credits either the destination deposit or the shared loan repayment service, under a single automatic `AT-…` reference. Loan allocations pay interest first and retain unpaid principal and interest in their respective balances. All four repayment entry points share the same service. Transfers use the existing member ledger and audit services and create no contribution receipt or external cash receipt. Backdated transfers preserve later source balances, reuse accounting-period restrictions and replay affected loan allocations without changing contractual schedule amounts or terms. Approvers must refresh when reviewed balances change.

**Transfer History** supports filters, print and CSV export. Completed postings cannot be edited or deleted. Corrections require a separately requested and independently approved reversal, retaining both original and compensating entries. Loan reversals use a dated audit boundary; repayments before that boundary and reversals across approved reschedules require the existing authorised correction process. Transactions and loan allocation details appear on the permanent member ledger, with original ledger, dates, references and responsible users retained. Private supporting documents are accessible only within the user's transfer access.

Grant View, Create, Edit Draft, Submit, Approve, Reject, Reverse, History and Export permissions through **Users & access / Roles**. Existing branch, zonal-office and ledger boundaries apply. Apply migration `0056_account_to_account_transfers` before opening the module. Run `.venv/bin/python manage.py test members.test_account_transfers --noinput` for financial and concurrency checks, and `.venv/bin/python tests/run_account_transfers_ui.py` for the Chrome approval and reversal workflow in a disposable database.
