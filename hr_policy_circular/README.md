# Policy & Circular Acknowledgement

Circulate policies, circulars, notices and SOPs to employees and track their acknowledgement, with
reminders, Reporting-Manager escalation and a closure register. Works on Community and Enterprise
edition (version 20). Depends only on Employees, Mail and Portal; WhatsApp, SMS and Sign are detected
at runtime and never required.

## The workflow
1. **Prepare and approve** outside the system; record approver, date and reference on the document.
2. **Upload** the PDF with number, type, version, effective date, summary and the declaration text.
3. **Map employees**: employees, departments (with sub-departments), work locations, designations,
   employee tags or everyone, minus exclusions. *Circulate* creates one request per employee.
4. **Notify**: a personal link by email, WhatsApp (WhatsApp app, approved template) and SMS (SMS app),
   plus an activity and an inbox note for employees with a login.
5. **Acknowledge**: the employee reads the PDF and ticks the declaration, or on Enterprise signs it
   through the Sign app when HR chose *E-signature* while circulating. Time, login, device, network
   address, file fingerprint and the declaration text are recorded.
6. **Track and remind**: Pending / Notified / Viewed / Overdue / Acknowledged / Exempted; reminders on
   the document's plan (first after N days, then every M days, at most K times).
7. **Monitor and escalate**: HR dashboard and reporting; *My Team* for Reporting Managers; one
   escalation digest per manager after the due date, HR in copy.
8. **Close and keep**: close at 100 % or force close with a reason (HR Manager); the Acknowledgement
   Register as PDF and Excel; an Acknowledgements tab on every employee. Requests are never deleted.

## Approval before circulation
On by default (Settings > Approval Before Circulation). On the document's Approval tab HR enters the approver's email
and presses *Send Code*: the approver receives a 6-digit one-time code by email (valid 10 minutes, 5 tries). HR
presses *Enter Code* and types it: the document becomes *Approved* with the approver (name and address when the
address belongs to a user or employee), the date and the time, and a note is logged in the chatter. Only then does
the *Circulate* button appear. The approval cannot be typed by hand; an HR Manager can reset it while the document is
in draft. With the setting off, the Approval tab is a plain record HR fills in.

## Roles
* **Employee**: *My Acknowledgements* (own requests and history).
* **Reporting Manager** (the Manager field on the employee): *My Team*, Remind Now.
* **HR Officer**: documents, audience, circulate, remind, exempt with reason, close at 100 %.
* **HR Manager**: plus force close, reopen, document types, settings.

## Department Mapping
*Policies & Circulars > Department Mapping* (Employees > Officer rights) lists every department with its head count,
the employees without a reporting manager, without a login and without any email or mobile, and a first row
**No department** for the employees who belong to none. A click on a row opens those employees in an editable
list: HR sets department, job, manager, email and mobile right there (select several rows to set one value for
all). From a document the same lists open read-only: *View employees* on the Audience tab (who will receive it,
department-wise), the *Employees* button in the department picker (who is in a department), and the warning line
for employees without a department. *My Team* is the Reporting Manager's page: the requests of the employees whose
Manager the user is; it is empty for someone nobody reports to.

## Employees without a login
* **Create Logins** on a circulating document creates free portal logins for audience members with an
  email address and invites them. They acknowledge on the portal page *Policies & Circulars*.
* **Secure Link Without Login** (Settings): the personal link asks for a one-time code sent to the
  employee's own WhatsApp, SMS or email; after the code the employee reads and acknowledges.

## WhatsApp, SMS, Sign
* WhatsApp: the templates *Policy Acknowledgement Request*, *Policy Acknowledgement Reminder* and
  *Policy Document Code* are created on first use under WhatsApp > Templates; submit them for approval.
  Until approved the channel is skipped and the delivery log says so.
* SMS: switch the channel on in Settings when the SMS app and credits are available.
* Sign (Enterprise): with the Sign app installed, Circulate asks for the validation method. For
  E-signature the module builds a signature template from the PDF (signature, name and date boxes on
  the configured page and corner) and one signature request per employee. No Sign emails are sent for
  the request; the signed copy and its certificate are copied onto the acknowledgement. The employee
  needs an email address on the work contact for a signature request.

## Scheduled job
*Policies: reminders, escalations and signature sync* runs every hour: it syncs signatures, marks
overdue requests, and in the first run after the company's sending hour sends the reminders and
escalations that are due.

## Several databases on one server
Employees open the personal link without being logged in, so the server must know which database the
link belongs to (`dbfilter` or `db_name`), as for any public page.
