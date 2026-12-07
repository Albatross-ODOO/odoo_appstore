# -*- coding: utf-8 -*-
import hashlib
import secrets
from datetime import timedelta

import psycopg2

from odoo import api, fields, models

MAX_ATTEMPTS = 5


class PolicyOtp(models.Model):
    """One-time codes: for the secure link (employees without a login) and for the approval of a document
    (the approver's email). Only the hash is stored."""
    _name = 'policy.otp'
    _description = 'Policy One-time Code'
    _order = 'id desc'

    acknowledgement_id = fields.Many2one('policy.acknowledgement', index=True, ondelete='cascade')
    document_id = fields.Many2one('policy.document', index=True, ondelete='cascade')
    code_hash = fields.Char(required=True)
    channel = fields.Char()
    expires_at = fields.Datetime(required=True)
    attempts = fields.Integer(default=0)
    used = fields.Boolean(default=False)

    @api.model
    def _link_field(self, record):
        return 'acknowledgement_id' if record._name == 'policy.acknowledgement' else 'document_id'

    def _hash(self, record, code):
        secret = self.env['ir.config_parameter'].sudo().get_param('database.secret', '')
        key = record.token if record._name == 'policy.acknowledgement' else 'document-%d' % record.id
        return hashlib.sha256(('%s|%s|%s' % (secret, key, code)).encode()).hexdigest()

    @api.model
    def _issue(self, record, channel):
        """A fresh code for the acknowledgement or document; earlier codes are burnt."""
        minutes = record.company_id.policy_otp_minutes or 10
        link = self._link_field(record)
        self.search([(link, '=', record.id), ('used', '=', False)]).write({'used': True})
        code = '%06d' % secrets.randbelow(1000000)
        self.create({
            link: record.id,
            'code_hash': self._hash(record, code),
            'channel': channel,
            'expires_at': fields.Datetime.now() + timedelta(minutes=minutes),
        })
        return code

    @api.model
    def _verify(self, record, code):
        """Returns (ok, reason). Five wrong tries burn the code; a new one must be requested."""
        otp = self.search([(self._link_field(record), '=', record.id), ('used', '=', False)], limit=1)
        if not otp:
            return False, 'no_code'
        if otp.expires_at < fields.Datetime.now():
            otp._keep(used=True)
            return False, 'expired'
        if otp.attempts >= MAX_ATTEMPTS:
            otp._keep(used=True)
            return False, 'locked'
        code = (code or '').strip().replace(' ', '')
        if not code or not secrets.compare_digest(otp.code_hash, self._hash(record, code)):
            otp._keep(attempts=otp.attempts + 1, used=otp.attempts + 1 >= MAX_ATTEMPTS)
            return False, 'locked' if otp.used else 'wrong'
        otp.used = True
        return True, 'ok'

    def _keep(self, **vals):
        """Record a failed try so that it survives the caller's rollback: the approval wizard raises a UserError on
        a wrong code, which undoes the request's transaction.

        The row is written by a cursor of its own, and this transaction only follows in its cache. Writing the same
        row here as well would collide with that commit ("could not serialize access due to concurrent update")
        whenever the request goes on to commit, which the link page of an employee does after a wrong code."""
        self.ensure_one()
        new = {'attempts': vals.get('attempts', self.attempts), 'used': vals.get('used', self.used)}
        kept = False
        try:
            with self.pool.cursor() as cr:
                cr.execute("SELECT id FROM policy_otp WHERE id = %s FOR UPDATE NOWAIT", (self.id,))
                if cr.rowcount:
                    cr.execute("UPDATE policy_otp SET attempts = %s, used = %s WHERE id = %s",
                               (new['attempts'], new['used'], self.id))
                    kept = True
        except psycopg2.Error:
            kept = False
        if not kept:
            # the code is not visible to another cursor (issued or already changed in this very transaction)
            self.write(new)
            return
        for name, value in new.items():
            self._fields[name]._update_cache(self, value)

    @api.autovacuum
    def _gc_expired(self):
        self.search([('expires_at', '<', fields.Datetime.now() - timedelta(days=2))]).unlink()
