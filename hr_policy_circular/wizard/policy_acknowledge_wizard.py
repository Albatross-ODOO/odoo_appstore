# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.http import request


class PolicyAcknowledgeWizard(models.TransientModel):
    """The declaration tick inside the system (internal users)."""
    _name = 'policy.acknowledge.wizard'
    _description = 'Acknowledge a Policy Document'

    acknowledgement_id = fields.Many2one('policy.acknowledgement', required=True, ondelete='cascade')
    document_title = fields.Char(related='acknowledgement_id.document_title')
    declaration_text = fields.Text(related='acknowledgement_id.declaration_text')
    confirmed = fields.Boolean(string='I confirm')
    comment = fields.Text(string='Comment or question (optional)')

    def action_confirm(self):
        self.ensure_one()
        if not self.confirmed:
            raise UserError(_("Please tick the declaration to acknowledge the document."))
        ack = self.acknowledgement_id
        ack._check_mine()
        ip = user_agent = None
        if request:
            ip = request.httprequest.remote_addr
            user_agent = request.httprequest.user_agent.string if request.httprequest.user_agent else None
        ack._do_acknowledge(comment=self.comment, ip=ip, user_agent=user_agent, channel='web', ack_user=self.env.user)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Thank you'),
                'message': _('Your acknowledgement of "%s" has been recorded.', ack.document_title),
                'type': 'success', 'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            },
        }
