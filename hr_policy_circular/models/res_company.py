# -*- coding: utf-8 -*-
from odoo import fields, models


DEFAULT_DECLARATION = (
    "I confirm that I have read and understood the above document and agree to comply with it."
)


class ResCompany(models.Model):
    _inherit = 'res.company'

    policy_declaration_text = fields.Text(
        string='Default Declaration', default=DEFAULT_DECLARATION, translate=True)
    policy_due_days = fields.Integer(string='Acknowledge Within (days)', default=7)
    policy_reminder_first_days = fields.Integer(string='First Reminder After (days)', default=3)
    policy_reminder_every_days = fields.Integer(string='Then Every (days)', default=3)
    policy_reminder_max = fields.Integer(string='Maximum Reminders', default=3)
    policy_escalation_days = fields.Integer(string='Escalate (days after due date)', default=1)
    policy_escalation_repeat_days = fields.Integer(string='Repeat Escalation Every (days)', default=7)
    policy_send_hour = fields.Float(string='Send Reminders At', default=9.5,
                                    help="Company local time. Reminders and escalations go out in the first run after this hour.")
    policy_channel_email = fields.Boolean(string='Notify by Email', default=True)
    policy_channel_whatsapp = fields.Boolean(string='Notify by WhatsApp', default=True,
                                             help="Used only when the WhatsApp app is installed and its template is approved.")
    policy_channel_sms = fields.Boolean(string='Notify by SMS', default=False,
                                        help="Used only when the SMS app is installed.")
    policy_secure_link = fields.Boolean(
        string='Secure Link Without Login', default=False,
        help="Employees without a login can open their personal link after entering a one-time code sent to "
             "their own number or email. Off: the link always asks for a login.")
    policy_otp_minutes = fields.Integer(string='Code Validity (minutes)', default=10)
    policy_require_approval = fields.Boolean(
        string='Approval Before Circulation', default=True,
        help="A document can only be circulated after the approver entered the one-time code sent to their email. "
             "The approval is recorded with the approver's address, the date and the time.")
    policy_default_method = fields.Selection([
        ('tick', 'Declaration Tick'),
        ('esign', 'E-Signature'),
    ], string='Default Validation Method', default='tick')
    policy_sign_page = fields.Selection([
        ('last', 'Last page'),
        ('first', 'First page'),
    ], string='Signature Page', default='last')
    policy_sign_corner = fields.Selection([
        ('bottom_right', 'Bottom right'),
        ('bottom_left', 'Bottom left'),
        ('top_right', 'Top right'),
        ('top_left', 'Top left'),
    ], string='Signature Position', default='bottom_right')
    policy_hr_user_ids = fields.Many2many(
        'res.users', 'policy_company_hr_user_rel', 'company_id', 'user_id',
        string='HR Copies', help="Receive a copy of every escalation and the closure summary.")
