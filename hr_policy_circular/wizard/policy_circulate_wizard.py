# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.tools import email_normalize


class PolicyCirculateWizard(models.TransientModel):
    """The confirmation shown by Circulate: audience count, due date and, on Enterprise, the validation method."""
    _name = 'policy.circulate.wizard'
    _description = 'Circulate a Policy Document'

    document_id = fields.Many2one('policy.document', required=True, ondelete='cascade')
    audience_count = fields.Integer(compute='_compute_audience')
    employee_ids = fields.Many2many('hr.employee', compute='_compute_audience', string='Employees Reached')
    no_email_count = fields.Integer(compute='_compute_audience')
    no_login_count = fields.Integer(compute='_compute_audience')
    no_phone_count = fields.Integer(compute='_compute_audience')
    due_date = fields.Date(required=True)
    sign_available = fields.Boolean(compute='_compute_sign_available')
    validation_method = fields.Selection([
        ('tick', 'Declaration Tick'),
        ('esign', 'E-Signature'),
    ], required=True, default='tick')
    channels_text = fields.Char(compute='_compute_channels_text')

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        doc = self.env['policy.document'].browse(res.get('document_id') or self.env.context.get('default_document_id'))
        if doc:
            res.setdefault('due_date', doc.due_date or (fields.Date.context_today(self) + timedelta(days=doc.due_days or 7)))
            method = doc.validation_method
            if method == 'esign' and not self.env['policy.acknowledgement']._sign_installed():
                method = 'tick'
            res['validation_method'] = method
        return res

    @api.depends('document_id')
    def _compute_audience(self):
        for wiz in self:
            employees = wiz.document_id._audience_employees() if wiz.document_id else self.env['hr.employee']
            wiz.employee_ids = employees
            wiz.audience_count = len(employees)
            wiz.no_email_count = len(employees.filtered(lambda e: not email_normalize(e.work_email or '')))
            wiz.no_login_count = len(employees.filtered(lambda e: not e.user_id))
            wiz.no_phone_count = len(employees.filtered(lambda e: not (e.mobile_phone or e.work_phone)))

    @api.depends('document_id')
    def _compute_sign_available(self):
        available = self.env['policy.acknowledgement']._sign_installed()
        for wiz in self:
            wiz.sign_available = available

    @api.depends('document_id')
    def _compute_channels_text(self):
        Ack = self.env['policy.acknowledgement']
        for wiz in self:
            company = wiz.document_id.company_id or self.env.company
            parts = []
            if company.policy_channel_email:
                parts.append(_('email'))
            if company.policy_channel_whatsapp and Ack._whatsapp_installed():
                parts.append(_('WhatsApp'))
            if company.policy_channel_sms and Ack._sms_installed():
                parts.append(_('SMS'))
            parts.append(_('in-system notification'))
            wiz.channels_text = ', '.join(parts)

    def action_confirm(self):
        self.ensure_one()
        method = self.validation_method if self.sign_available else 'tick'
        self.document_id._action_circulate(validation_method=method, due_date=self.due_date)
        return {'type': 'ir.actions.act_window_close'}
