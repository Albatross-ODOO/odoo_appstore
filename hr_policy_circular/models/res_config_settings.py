# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    policy_declaration_text = fields.Text(related='company_id.policy_declaration_text', readonly=False)
    policy_due_days = fields.Integer(related='company_id.policy_due_days', readonly=False)
    policy_reminder_first_days = fields.Integer(related='company_id.policy_reminder_first_days', readonly=False)
    policy_reminder_every_days = fields.Integer(related='company_id.policy_reminder_every_days', readonly=False)
    policy_reminder_max = fields.Integer(related='company_id.policy_reminder_max', readonly=False)
    policy_escalation_days = fields.Integer(related='company_id.policy_escalation_days', readonly=False)
    policy_escalation_repeat_days = fields.Integer(related='company_id.policy_escalation_repeat_days', readonly=False)
    policy_send_hour = fields.Float(related='company_id.policy_send_hour', readonly=False)
    policy_channel_email = fields.Boolean(related='company_id.policy_channel_email', readonly=False)
    policy_channel_whatsapp = fields.Boolean(related='company_id.policy_channel_whatsapp', readonly=False)
    policy_channel_sms = fields.Boolean(related='company_id.policy_channel_sms', readonly=False)
    policy_secure_link = fields.Boolean(related='company_id.policy_secure_link', readonly=False)
    policy_otp_minutes = fields.Integer(related='company_id.policy_otp_minutes', readonly=False)
    policy_require_approval = fields.Boolean(related='company_id.policy_require_approval', readonly=False)
    policy_default_method = fields.Selection(related='company_id.policy_default_method', readonly=False)
    policy_sign_page = fields.Selection(related='company_id.policy_sign_page', readonly=False)
    policy_sign_corner = fields.Selection(related='company_id.policy_sign_corner', readonly=False)
    policy_hr_user_ids = fields.Many2many(related='company_id.policy_hr_user_ids', readonly=False)
    policy_whatsapp_installed = fields.Boolean(compute='_compute_policy_installed')
    policy_sms_installed = fields.Boolean(compute='_compute_policy_installed')
    policy_sign_installed = fields.Boolean(compute='_compute_policy_installed')

    @api.depends('company_id')
    def _compute_policy_installed(self):
        Ack = self.env['policy.acknowledgement']
        for rec in self:
            rec.policy_whatsapp_installed = Ack._whatsapp_installed()
            rec.policy_sms_installed = Ack._sms_installed()
            rec.policy_sign_installed = Ack._sign_installed()
