# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import AccessError


class PolicyCloseWizard(models.TransientModel):
    """Force close, reopen or cancel a document; the reason is required and kept on the document."""
    _name = 'policy.close.wizard'
    _description = 'Close / Reopen / Cancel a Policy Document'

    document_id = fields.Many2one('policy.document', required=True, ondelete='cascade')
    mode = fields.Selection([
        ('force_close', 'Force Close'),
        ('reopen', 'Reopen'),
        ('cancel', 'Cancel'),
    ], required=True, default='force_close')
    reason = fields.Text(required=True)
    open_count = fields.Integer(compute='_compute_open_count')
    open_employee_ids = fields.Many2many('hr.employee', compute='_compute_open_count', string='Still Pending')

    @api.depends('document_id')
    def _compute_open_count(self):
        for wiz in self:
            acks = wiz.document_id.ack_ids.filtered(lambda a: a.state in ('pending', 'notified', 'viewed', 'overdue'))
            if wiz.mode == 'reopen':
                acks = wiz.document_id.ack_ids.filtered(lambda a: a.state == 'not_acknowledged')
            wiz.open_count = len(acks)
            wiz.open_employee_ids = acks.employee_id

    def action_confirm(self):
        self.ensure_one()
        doc = self.document_id
        if self.mode in ('force_close', 'reopen') and not self.env.user.has_group('hr_policy_circular.group_policy_manager'):
            raise AccessError(_("Only an HR Manager can force close or reopen a document."))
        if self.mode == 'force_close':
            doc.ack_ids._sign_sync()
            doc._do_close(reason=self.reason)
        elif self.mode == 'reopen':
            doc._do_reopen(reason=self.reason)
        else:
            doc._do_cancel(reason=self.reason)
        return {'type': 'ir.actions.act_window_close'}
