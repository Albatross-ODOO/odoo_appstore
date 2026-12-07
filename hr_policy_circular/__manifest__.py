# -*- coding: utf-8 -*-
{
    'name': 'HR Policy & Circular Acknowledgement | E-Signature, WhatsApp, Reminders, Audit Register',
    'summary': 'Policy acknowledgement for HR: circulate company policies, circulars, notices, SOPs, the employee '
               'handbook and the code of conduct to the right employees; they read and acknowledge by a declaration '
               'tick, or read and sign with an e-signature, from email, WhatsApp, SMS, portal or phone. Approval by '
               'code, automatic reminders, manager escalation and an audit-ready acknowledgement register (PDF and '
               'Excel) for compliance, ISO and labour inspections.',
    'description': """
HR Policy & Circular Acknowledgement
====================================
Employee policy acknowledgement and read receipts for HR: circulate a policy, circular, notice, SOP or
code of conduct, collect each employee's acknowledgement, and keep the proof.

* Upload the approved PDF, pick the audience (employees, departments, work locations, designations, tags
  or everyone); one acknowledgement request per employee.
* Optional approval by a one-time code emailed to the approver before anything is circulated.
* Personal links by email, WhatsApp and SMS; in-app to-do for employees with a login; a phone-friendly page
  and a one-time code for employees without a login.
* Declaration tick, or e-signature through the Sign app (Enterprise).
* Live status, automatic reminders, escalation to the Reporting Manager, a My Team page for managers.
* Exemptions with a reason, closure (100 % or forced with a reason) and the acknowledgement register in
  PDF and Excel, with time, login, network address, device and file fingerprint.

Community and Enterprise. Depends only on Employees, Mail and Portal; WhatsApp, SMS and Sign are detected
at runtime.
    """,
    'version': '20.0.1.2.3',
    'category': 'Human Resources',
    'author': 'Albatross',
    'website': 'https://albatross.work',
    'support': 'connect@albatross.work',
    'license': 'OPL-1',
    'price': 126.0,
    'currency': 'USD',
    'depends': ['hr', 'mail', 'portal', 'base_report_wkhtmltox'],
    'data': [
        'security/security.xml',
        'security/ir.access.csv',
        'data/document_types.xml',
        'data/mail_templates.xml',
        'data/cron.xml',
        'data/portal_entry.xml',
        'wizard/policy_circulate_wizard_views.xml',
        'wizard/policy_close_wizard_views.xml',
        'wizard/policy_acknowledge_wizard_views.xml',
        'wizard/policy_exempt_wizard_views.xml',
        'wizard/policy_approval_wizard_views.xml',
        'views/policy_document_views.xml',
        'views/policy_acknowledgement_views.xml',
        'views/policy_notification_log_views.xml',
        'views/policy_document_type_views.xml',
        'views/hr_employee_views.xml',
        'views/policy_department_coverage_views.xml',
        'views/res_config_settings_views.xml',
        'views/portal_templates.xml',
        'views/public_templates.xml',
        'report/policy_register_report.xml',
        'views/menus.xml',
    ],
    # the first image is the store thumbnail: the Christmas-sale cover while the sale runs (then put banner.gif first again)
    'images': ['static/description/banner_xmas.gif', 'static/description/banner.gif', 'static/description/banner.png'],
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': True,
    'auto_install': False,
}
