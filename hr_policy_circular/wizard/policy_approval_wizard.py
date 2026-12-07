# -*- coding: utf-8 -*-
from odoo import fields, models


class PolicyApprovalWizard(models.TransientModel):
    """HR types the code the approver received by email; a right code records the approval on the document."""
    _name = 'policy.approval.wizard'
    _description = 'Enter the Approval Code'

    document_id = fields.Many2one('policy.document', required=True, ondelete='cascade')
    approver_email = fields.Char(related='document_id.approver_email')
    code_sent_on = fields.Datetime(related='document_id.approval_code_sent_on')
    code = fields.Char(string='Code', required=True)

    def action_confirm(self):
        self.ensure_one()
        self.document_id._approval_verify(self.code)
        return {'type': 'ir.actions.act_window_close'}
