# -*- coding: utf-8 -*-
from odoo import _, api, models
from odoo.exceptions import AccessError


class PolicyRegisterReport(models.AbstractModel):
    """The register lists every recipient with the time, the network address and the device: it is for HR.

    A recipient can read the document itself, so without this check the address of the report would hand
    the whole register to any employee who received the document.
    """
    _name = 'report.hr_policy_circular.report_policy_register'
    _description = 'Acknowledgement Register'

    @api.model
    def _get_report_values(self, docids, data=None):
        if not (self.env.su or self.env.user.has_group('hr_policy_circular.group_policy_officer')):
            raise AccessError(_("The acknowledgement register is for HR."))
        return {
            'doc_ids': docids,
            'doc_model': 'policy.document',
            'docs': self.env['policy.document'].browse(docids),
            'data': data,
        }
