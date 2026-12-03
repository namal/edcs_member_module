# Assign Zonal Offices to a User

EDCS Member Management System

Updated 3 December 2026 · Administrator guide

Assign a user's branches first, then select the zonal offices within those branches. A user can have several zonal offices across several assigned branches. Member and financial access also requires a valid EPF, an assigned Lager and the relevant module permissions.

**Quick path:** Administration → Users & access → open the user → Branch and zonal office access → select branches and offices → Save user & access.

## 1. Assign zonal offices

**Before you start:** sign in as an active system administrator. The branch and zonal office must already exist. If an office is missing, add it under **Master data → Zonal offices** and select its correct Branch. Creating or importing an office does not assign it to a user.

1. Open **Administration → Users & access**. The users list is also available at `/admin/users/` after your application's address.
2. Search for the user by name or email. Click the user's name or the manage arrow to open the account.
3. Find **Branch and zonal office access**.
4. Under **Assigned branches**, select the branch containing the required office. Keep the user's existing branches selected if their access should continue.
5. Under **Assigned zonal offices**, check the offices the user should access. Offices are grouped under their branches. You may select more than one office.
6. To add an office from another branch, select that branch first, then check its offices. Keep existing office selections checked when adding more offices.
7. When editing an existing user, leave **New password** and **Confirm password** blank unless you intend to change the password. Keep the account active.
8. Click **Save user & access**. The application returns to the users list and confirms that access has been saved.

**For a new user:** click **Create user**, enter the account details and matching passwords, then complete the branch and office selections above. Save with **Save user & access**.

**When changing selections:** unchecking a branch hides and clears its zonal-office selections. The application rejects an office whose branch is not selected. Administrator accounts have access to all branches and offices; these selections restrict ordinary user accounts.

## 2. Enable member and financial access

A zonal-office assignment defines location access. To let an ordinary user work with members and financial records, complete the following setup as well.

1. In **Users & access**, enter the user's correct, unique **EPF number**, select the required branches and zonal offices, and keep the account active. Save the account.
2. Open **Master data → Lagers**. Edit the appropriate Lager, or add one if needed. Select the correct Branch and Zonal office.
3. Select the user as **Ledger Maintenance Officer**. The officer's EPF is filled from the saved user profile. Save the Lager. For an existing Lager, changing this officer changes access for its existing members.
4. Return to **Users & access**. Assign a suitable role or select the required actions under **Module permissions**. For example, enable **Members → View** to read member records, and **Members → Add** if registration is required. Financial modules have their own permissions.
5. Click **Save user & access**, then have the user check the appropriate member directory or financial module.

**Access rule:** the user's branch, zonal office, Lager assignment and module permission must all match. The officer also needs a valid EPF. An office assignment alone does not grant access to another officer's Lager. If the user only needs the zonal-office master list, grant **Zonal offices → View** with the appropriate location assignments; a Lager assignment is for member and financial work.

### Example setup

The following values are fictional training examples.

| Setting | Example |
| --- | --- |
| User | training_officer |
| EPF number | TRAIN-001 |
| Assigned branches | Training Branch |
| Assigned zonal offices | Training Zone A and Training Zone B |
| Assigned Lager | Training Ledger 1 in Training Zone A |
| Module permission | Members View |

This user can view members in their assigned Lager in Training Zone A. Selecting Training Zone B does not provide access to its members until a Lager there is also assigned to that user.

## 3. Verify assignments and resolve problems

After saving, confirm the user's **Zonal offices**, **Branches** and **Status** columns in the users list. Reopen the user and confirm the intended checkboxes remain selected. Check access using the user's own account, because an administrator can see all locations.

| Problem or message | What to check |
| --- | --- |
| No zonal-office choices appear | Select a branch first. Confirm the office exists under that branch in Master data. |
| The selected office is rejected | Select the office's parent branch as well, then save again. |
| The user sees no members | Check the active account, EPF, assigned branch, assigned office, Lager Maintenance Officer and Members View permission. |
| A financial module is unavailable | Grant the relevant module's View or other required actions through a role or direct permission. Location access alone does not grant module actions. |
| The user is missing from the officer dropdown | Confirm the user is active and has a saved, unique EPF number. |
| Removing an office or branch is blocked | Reassign the user's affected active member ledgers before removing location access. Use Member Ledgers → Change officer where required, then retry. |
| Clearing a permission does not remove access | Check assigned roles. A role can still grant the permission after its direct checkbox is cleared. |

### Database reference

The user form saves these relationships automatically. Use the application form to keep validation and the access audit trail together.

| Database table | Purpose |
| --- | --- |
| `members_officelocation` | Zonal-office records; `district_id` identifies the Branch. |
| `members_ledgerofficerprofile` | Links a user through `user_id` to their EPF and officer profile. |
| `members_ledgerofficerprofile_zonal_offices` | Stores office assignments using `ledgerofficerprofile_id` and `officelocation_id`. The profile ID is not necessarily the user ID. |
| `members_district_authorized_users` | Stores branch assignments using `district_id` and `user_id`. |
