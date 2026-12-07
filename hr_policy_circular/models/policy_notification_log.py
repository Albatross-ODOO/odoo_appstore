# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError


class PolicyNotificationLog(models.Model):
    """Every delivery attempt, so HR sees delivery and not just intent."""
    _name = 'policy.notification.log'
    _description = 'Policy Notification Log'
    _order = 'create_date desc, id desc'

    acknowledgement_id = fields.Many2one('policy.acknowledgement', required=True, index=True, ondelete='cascade')
    document_id = fields.Many2one(related='acknowledgement_id.document_id', store=True, index=True)
    employee_id = fields.Many2one(related='acknowledgement_id.employee_id', store=True)
    company_id = fields.Many2one(related='acknowledgement_id.company_id', store=True)
    kind = fields.Selection([
        ('initial', 'Request'),
        ('reminder', 'Reminder'),
        ('escalation', 'Escalation'),
        ('otp', 'Verification Code'),
        ('login', 'Login Invitation'),
    ], required=True, index=True)
    channel = fields.Selection([
        ('email', 'Email'),
        ('whatsapp', 'WhatsApp'),
        ('sms', 'SMS'),
        ('inapp', 'In-system'),
    ], required=True, index=True)
    state = fields.Selection([
        ('sent', 'Sent'),
        ('failed', 'Failed'),
        ('skipped', 'Skipped'),
    ], required=True, index=True)
    recipient = fields.Char()
    note = fields.Char()
    mail_id = fields.Many2one('mail.mail', ondelete='set null')
    mail_state = fields.Selection(related='mail_id.state', string='Email Status')
    wa_message_ref = fields.Integer(string='WhatsApp Message Id')
    sms_ref = fields.Integer(string='SMS Id')

    # ------------------------------------------------------------------
    # the log is evidence of what was sent: written by the system only
    # ------------------------------------------------------------------
    def _refuse_by_hand(self):
        if not self.env.su:
            raise AccessError(_("The delivery log is written by the system. It cannot be added to, changed or deleted by hand."))

    @api.model_create_multi
    def create(self, vals_list):
        self._refuse_by_hand()
        return super().create(vals_list)

    def write(self, vals):
        self._refuse_by_hand()
        return super().write(vals)

    def unlink(self):
        self._refuse_by_hand()
        return super().unlink()
