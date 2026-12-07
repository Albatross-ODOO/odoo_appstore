# -*- coding: utf-8 -*-
from odoo import _, api, models
from odoo.exceptions import AccessError

OPEN_STATES = ('pending', 'notified', 'viewed', 'overdue')


class IrAttachment(models.Model):
    """Instant e-signature sync without depending on the Sign app.

    When a signature request is linked to an acknowledgement (reference_doc), Sign attaches the signed
    document to that acknowledgement in the very transaction that completes the signature. Catching that
    attachment here turns the request into Acknowledged at the same moment, so HR never waits for the
    hourly job.
    """
    _inherit = 'ir.attachment'

    @api.model_create_multi
    def create(self, vals_list):
        attachments = super().create(vals_list)
        if self.env.context.get('policy_sign_syncing') or 'policy.acknowledgement' not in self.env:
            return attachments
        res_ids = {vals.get('res_id') for vals in vals_list
                   if vals.get('res_model') == 'policy.acknowledgement' and vals.get('res_id')}
        if res_ids:
            acks = self.env['policy.acknowledgement'].sudo().browse(list(res_ids)).exists().filtered(
                lambda a: a.validation_method == 'esign' and a.state in OPEN_STATES and a.sign_request_ref)
            if acks:
                acks._sign_sync()
        return attachments

    # ------------------------------------------------------------------
    # the circulated PDF and the signed copies are evidence
    # ------------------------------------------------------------------
    def _policy_refuse_evidence_change(self):
        """A person, an administrator included, cannot swap or delete the file employees acknowledged, nor the
        signed copy and its certificate. The system's own steps (superuser mode) are not concerned."""
        if self.env.su or not self or 'policy.acknowledgement' not in self.env:
            return
        mine = self.sudo().filtered(lambda a: a.res_id and a.res_model in ('policy.document', 'policy.acknowledgement'))
        if not mine:
            return
        doc_ids = mine.filtered(lambda a: a.res_model == 'policy.document' and a.res_field == 'pdf_file').mapped('res_id')
        if doc_ids and self.env['policy.document'].sudo().with_context(active_test=False).search_count(
                [('id', 'in', doc_ids), ('state', '!=', 'draft')]):
            raise AccessError(_("The PDF of a circulated document is locked. Create a new version instead."))
        signed = mine.filtered(lambda a: a.res_model == 'policy.acknowledgement')
        if signed and self.env['policy.acknowledgement'].sudo().search_count(
                ['|', ('signed_document_id', 'in', signed.ids), ('signed_attachment_ids', 'in', signed.ids)]):
            raise AccessError(_("The signed copy of an acknowledgement is kept for audit. It cannot be changed or deleted."))

    def write(self, vals):
        self._policy_refuse_evidence_change()
        return super().write(vals)

    def unlink(self):
        self._policy_refuse_evidence_change()
        return super().unlink()
