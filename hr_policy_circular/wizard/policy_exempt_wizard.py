# -*- coding: utf-8 -*-
from odoo import fields, models


class PolicyExemptWizard(models.TransientModel):
    """Exempt one or more employees from a circulation, with the reason kept on each request."""
    _name = 'policy.exempt.wizard'
    _description = 'Exempt Employees from a Policy Acknowledgement'

    acknowledgement_ids = fields.Many2many('policy.acknowledgement', string='Requests', required=True)
    reason = fields.Text(required=True, help="For example: on long leave, left the company, not applicable to this role.")

    def action_confirm(self):
        self.ensure_one()
        self.acknowledgement_ids._do_exempt(self.reason)
        return {'type': 'ir.actions.act_window_close'}
