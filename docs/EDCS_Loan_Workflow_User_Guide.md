# Loan Workflow User Guide

EDCS Member Management System

Prepared: 6 December 2026 · Current application workflow · Version 1.0

Configure a loan product in **Loan Master**, then assign that product to a member in **Member Loans**. **Monthly Loan Deductions** prepares instructions to collect instalments from existing loans. It does not create another loan or record money received. Record actual payments through the repayment form on the member's loan.

The screenshots use fictional training records. The worked example is a new LKR 200,000 flat-rate loan over 24 months at 8% annual interest, with no additional recoveries. Follow your society's approved terms when entering real loans.

### Contents

1. Understand the loan screens
2. Prepare the member and access
3. Create or reuse a Loan Master
4. Assign the loan to the member
5. Approve and disburse the loan
6. Prepare Monthly Loan Deductions
7. Use the combined salary deduction report
8. Record money actually received
9. Handle existing loans and later changes
10. Troubleshoot and check the workflow

## 1. Understand the loan screens

The normal sequence is **Loan Master → Member Loans → Approval → Disbursement → Actual repayment**. Prepare a loan-only or combined collection report when your collection process needs one. A master can be reused for many members. Each member receives a separate loan account, reference and repayment schedule.

| Screen                                         | What you use it for                                                                              | What it records                                                                                     |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------- |
| Loans → Loan Master                            | Define a product and its default terms once.                                                     | Product settings. No member borrowing or payment.                                                   |
| Loans → Member Loans                           | Assign the product to a member, review terms, obtain approval and disburse.                      | The member's own loan account and agreed schedule.                                                  |
| Loans → Monthly Loan Deductions                | Prepare a loan-only collection sheet for a month and zonal office.                               | Deduction instructions. Loan balances do not decrease.                                              |
| Reports → Monthly Salary Deduction Report      | Prepare a combined payroll sheet with contributions, loan instalments and additional deductions. | A salary report and, after finalisation, retained report instructions. No loan repayment is posted. |
| Member loan → Record actual received repayment | Record a payment after receiving and reconciling the money.                                      | A financial posting, allocation to instalments and reduced debt.                                    |
| Loans → Loan Receipts                          | Enquire into loan financial postings. The page heading is Loan financial postings.               | Existing disbursements, repayments and other loan postings.                                         |

**Why Monthly Loan Deductions exists:** a repayment schedule belongs to one loan; a deduction sheet collects the eligible instalments for an office into one instruction sheet. It helps the person preparing collections see each member's loans, product totals and amounts to request. Assigning a loan and preparing a collection sheet therefore serve different purposes.

You can use the combined salary deduction report without first generating a loan-only deduction sheet. Section 7 explains when each report is useful.

## 2. Prepare the member and access

Before assigning a new loan, verify that the member has completed Board Approval and a validated Ledger Assignment and is eligible for financial activity. Check the member number, Computer Number and current ledger before saving. The Computer Number is used in payroll reports.

An administrator grants the relevant permissions through **Administration → Users & access** or **Roles & permissions**. Ordinary users also need the applicable branch, zonal-office and current ledger access.

| Task                                        | Permission needed                                                                                      |
| ------------------------------------------- | ------------------------------------------------------------------------------------------------------ |
| View or configure products                  | Loan Master View, Add or Edit, as applicable.                                                          |
| Assign a member loan                        | Member Loans Add.                                                                                      |
| Review loan accounts                        | Member Loans View, or an applicable loan review permission.                                            |
| Approve a loan                              | Approve member loans and opening balances, subject to configured approval levels.                      |
| Post disbursement                           | Disburse approved member loans.                                                                        |
| Prepare or view loan-only collection sheets | Monthly Loan Deductions Add or View.                                                                   |
| Record a received repayment                 | Loan Receipts Add and access to that member.                                                           |
| Prepare the combined payroll report         | Generate salary deduction reports; review, finalisation and submission use their separate permissions. |

If a member is missing from a selector, check eligibility and access before creating a duplicate member or loan.

## 3. Create or reuse a Loan Master

Open **Loans → Loan Master** and search the list for the required product. Reuse an appropriate active product; you do not need a new master for every member.

To create a product, choose **Create Loan Master**, enter its code and name, then enter the default amount, months and interest settings. Review the repayment preview and the product options before choosing **Save**.

![Figure 1. Loan Master example showing the product code, amount, term and interest settings.](loan_workflow_assets/01-loan-master-form.png)

| Field                                                | What to enter or check                                                                                                                           |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| Code and Name                                        | A unique product code and a clear product name. The example is TRAIN-WELFARE, Staff welfare loan.                                                |
| Amount and Period months                             | Default loan amount and term. The example uses LKR 200,000 and 24 months.                                                                        |
| Interest rate and Rate frequency                     | The rate and whether it is annual or monthly. The example uses 8% Annual.                                                                        |
| Calculation method                                   | Flat rate or Reducing balance. The example uses Flat rate. Reducing balance uses equal principal and decreasing interest on the opening balance. |
| Repayment structure                                  | Equal principal, as offered by the current form.                                                                                                 |
| Allow multiple                                       | Whether the member may hold another open loan of this product.                                                                                   |
| Allow additional payments and Allow early settlement | Whether those payment actions are allowed for the product.                                                                                       |
| Waive future interest on settlement                  | The saved product rule for an early-settlement waiver. Applying a waiver also requires the relevant permission.                                  |
| Description and Is active                            | Supporting product information and availability for new assignments.                                                                             |

![Figure 2. The saved Staff welfare loan product appears in Loan Master and can be reused.](loan_workflow_assets/02-loan-master-list.png)

Changing a master changes defaults for future assignments. An existing member loan retains its saved agreed terms and product snapshot.

## 4. Assign the loan to the member

Open **Loans → Member Loans → Assign loan**. Select the member and the intended product. Confirm the current ledger displayed in the member selection. The product supplies default terms; review the member's actual approved amount and months before saving.

1. Select the correct member and product.
2. Check Amount, Period months and Interest rate. A rate change requires the applicable permission.
3. Enter the first repayment date and any notes.
4. Review the repayment preview.
5. Choose **Save**. This creates a draft loan.

![Figure 3. Assign the product to the selected member and review the member-specific terms.](loan_workflow_assets/03-assign-member-loan.png)

For this example, total flat interest is LKR 32,000 and total scheduled repayment is LKR 232,000. The first monthly principal is LKR 8,333.33 and interest is LKR 1,333.33, giving a first payment of **LKR 9,666.66**. The final instalment reconciles rounding; use the saved schedule rather than multiplying the first rounded payment by 24.

![Figure 4. The repayment preview for the example loan before saving the draft.](loan_workflow_assets/04-repayment-preview.png)

Saving the draft does not disburse money. Note the generated loan reference and review the draft before submitting it for approval.

## 5. Approve and disburse the loan

The loan moves through **Draft → Pending Approval → Approved → Active** for a normal new disbursement. Approval and disbursement are separate actions.

### Review the draft

Open the saved loan and verify the member, product, amount, rate and first repayment date. Correct draft terms when permitted. Choose **Submit for approval** when the details are ready.

![Figure 5. The saved draft loan and the action to submit it for approval.](loan_workflow_assets/05-draft-loan.png)

### Record approval

An authorised approver opens the loan, enters the approval date and any decision remarks, then chooses **Approve loan**. If approval levels are configured, follow those levels and their assigned approvers. The training screenshots use an administrator and no additional hierarchy; an ordinary user's available actions depend on their permissions and policy.

![Figure 6. The loan approval form, including approval date and remarks.](loan_workflow_assets/06-loan-approval.png)

### Post the approved disbursement

An authorised user enters the disbursement date and financial reference and chooses **Disburse loan** after the loan has been issued. Record the real reference; the training example uses TRAIN-DISBURSE-001.

![Figure 7. Record the approved disbursement date and financial reference.](loan_workflow_assets/07-approved-disbursement.png)

Verify that the loan is Active and inspect its repayment schedule. In the example, the initial amount owed is LKR 232,000, comprising LKR 200,000 principal and LKR 32,000 scheduled interest.

![Figure 8. The active loan retains its own terms, balances and approval details.](loan_workflow_assets/08-active-loan.png)

## 6. Prepare Monthly Loan Deductions

Use **Loans → Monthly Loan Deductions** when you need a loan-only collection instruction sheet. The sheet groups amounts from existing active or overdue loans by member and product for the chosen office.

1. Choose **Generate deduction sheet**.
2. Select the deduction month and zonal office.
3. Choose **Save** on the generation form.
4. Review the member totals and the individual loan breakdown.
5. Use **Export member totals CSV** or **Export individual loans CSV** as required for the authorised collection process.

![Figure 9. Generate loan-only collection instructions for a month and zonal office.](loan_workflow_assets/11-monthly-deductions-form.png)

![Figure 10. The generated sheet shows the example member and their first loan instalment.](loan_workflow_assets/12-loan-deduction-sheet.png)

**Generation does not mean payment.** The example loan still owes LKR 232,000 after the sheet is generated. An export does not connect to payroll, deduct a salary or post a repayment.

The current loan-only process considers eligible unpaid current-schedule instalments due before the end of the selected month, including earlier due instalments without an existing loan-only instruction. Each instalment receives at most one loan-only instruction. Previously generated unpaid instructions remain in their original sheet. Generating again adds newly eligible instructions to the same office/month batch; it does not copy old instructions into a new month.

The amounts and member details in a saved sheet are retained at generation. Its current payment-status column can change after a receipt. Review the live loan schedule for the current unpaid balance, particularly after a partial payment or a later loan change.

## 7. Use the combined salary deduction report

For a combined payroll submission, open **Reports → Monthly Salary Deduction Report → Generate Report**. This report combines each member's saved contribution plan, unpaid loan instalments due in the selected month, and effective additional deductions.

**You do not have to generate Monthly Loan Deductions first.** The salary report reads loan instalments directly. The training example generated the salary preview before generating the loan-only sheet.

Select the year, month and required zonal office or offices. Use the optional department or member filters when appropriate, then choose **Generate Report**. Each office receives its own preview.

![Figure 11. Select the month, office and optional member for the combined salary report.](loan_workflow_assets/09-combined-salary-report-form.png)

![Figure 12. The salary preview includes the same LKR 9,666.66 loan instalment together with the member's contribution amounts.](loan_workflow_assets/10-combined-salary-preview.png)

| When you need                                                                                          | Use                                                                          |
| ------------------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------- |
| Loan instalments only, with loan-product totals and individual loan detail                             | Monthly Loan Deductions.                                                     |
| One payroll schedule combining contributions, current-month loan instalments and additional deductions | Monthly Salary Deduction Report.                                             |
| Confirmation of money actually received against a loan                                                 | The repayment form and Loan Receipts. Neither deduction report is a receipt. |

The two reports can show the same instalment. Coordinate one authorised collection instruction for that amount; do not treat the reports as two separate amounts to collect. The loan-only process can include earlier unissued arrears, while the combined salary report selects instalments due within its selected month. Their totals can therefore differ.

For payroll submission, verify Computer Numbers and amounts, then follow **Finalise Report** and the available submission/export actions. Finalisation retains the report instructions; actual loan repayments must still be recorded when money arrives. If a source amount changes before finalisation, generate a fresh preview. The screenshot is a draft preview, not a submitted payroll sheet.

## 8. Record money actually received

After receiving and reconciling a payment, open the member's loan and find **Record actual received repayment**.

1. Enter Amount received and Received date.
2. Enter the receipt or reconciliation reference and any remarks.
3. Confirm **Payment was actually received and reconciled**.
4. Choose **Post repayment** for an ordinary payment. Use **Post full early settlement** only when settling under the product's rules.
5. Review the loan schedule and the financial posting.

![Figure 13. Record the example payment of LKR 9,666.66 after money has actually been received.](loan_workflow_assets/13-actual-repayment.png)

The payment is allocated to the earliest unpaid instalment, with interest first, then approved recoveries, then principal. For this example, LKR 1,333.33 goes to interest and LKR 8,333.33 to principal. The first instalment becomes Paid; the remaining total owed becomes **LKR 222,333.34**, with 23 unpaid scheduled months remaining.

Scroll the schedule to the right to see Outstanding, Received date and Status / financial references. The first row shows zero outstanding and Paid, with the receipt reference.

![Figure 14. The schedule scrolled right shows the first instalment as Paid and retains its receipt reference.](loan_workflow_assets/14-paid-instalment.png)

A paid instalment does not settle the entire loan. The loan remains active while further debt is owed. A partial receipt leaves the instalment partially paid and its remaining balance outstanding.

Open **Loans → Loan Receipts** to inspect the financial postings and their references. The training example contains a disbursement and the received repayment reference TRAIN-RECEIPT-001.

![Figure 15. Loan financial postings retain the disbursement and received repayment separately.](loan_workflow_assets/15-loan-financial-postings.png)

## 9. Handle existing loans and later changes

For a loan that was already issued before being entered in this system, use **Loans → Existing Loan Migration** with verified original terms, outstanding principal and interest, remaining months and the next repayment date. Approval activates the remaining schedule. This path records an opening balance rather than a new disbursement; do not enter the same obligation again as a new loan.

For an active loan, use the controlled rescheduling request and approval process when its terms must change. Earlier schedules and receipts remain in history. Editing the product master does not rewrite an existing loan.

Suspending a loan stops new collection instructions while retaining the debt. A member becoming inactive also retains the obligation and can block financial activity. A ledger transfer does not erase a loan. Settle a loan only through the applicable payment and settlement rules; retained loan and receipt history is not deleted through ordinary editing.

## 10. Troubleshoot and check the workflow

| Problem or message                                                | What to check                                                                                                                                                                                  |
| ----------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Why is Monthly Loan Deductions separate from Member Loans?        | Member Loans records borrowing; Monthly Loan Deductions prepares collection instructions for already established loans.                                                                        |
| Must I generate a loan-only sheet before the salary report?       | No. The combined salary report reads current-month loan instalments directly.                                                                                                                  |
| A saved loan is missing from deductions                           | Confirm approval and disbursement, Active or Overdue status, member eligibility, current ledger access, office and due dates. A draft or merely approved new loan is not ready for collection. |
| The loan-only sheet says no new eligible instalments              | Check whether instructions already exist in an earlier sheet. Regeneration does not move an existing instruction into the new month. Also check eligibility and due dates.                     |
| A generated sheet still shows the original amount after a receipt | Its amounts were retained at generation. Open the live loan schedule for the latest outstanding balance and payment status.                                                                    |
| Salary and loan-only totals differ                                | Check contributions and additional deductions in the salary report, the different due-date selection rules, existing instructions and the times at which reports were generated.               |
| Changing Loan Master did not change the member loan               | Existing loans retain their saved terms. Correct a draft when permitted or use controlled rescheduling for an active loan.                                                                     |
| A member or action is missing                                     | Check the module permission, approval role, assigned branch and zonal office, current ledger ownership and member eligibility.                                                                 |
| I generated a sheet but the debt did not fall                     | Generation is an instruction only. Record the actual received and reconciled repayment with its reference.                                                                                     |

Before completing a loan task, confirm the member and loan reference, saved terms, approval and disbursement status, intended collection report and month, and any actual receipt reference. Keep collection instructions and received-payment records distinct throughout the handover.
