# -*- coding: utf-8 -*-
from odoo import api, fields, models


class PolicyDocumentType(models.Model):
    _name = 'policy.document.type'
    _description = 'Policy Document Type'
    _order = 'sequence, id'

    name = fields.Char(required=True, translate=True)
    code = fields.Char(required=True, size=8, help="Prefix of the document numbers, e.g. POL gives POL/2026/0001.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    sequence_id = fields.Many2one('ir.sequence', string='Number Sequence', readonly=True, copy=False, ondelete='restrict')
    document_count = fields.Integer(compute='_compute_document_count')

    _code_uniq = models.Constraint('unique (code)', 'Each document type needs its own code.')

    def _compute_document_count(self):
        data = self.env['policy.document']._read_group([('type_id', 'in', self.ids)], ['type_id'], ['__count'])
        counts = {t.id: c for t, c in data}
        for rec in self:
            rec.document_count = counts.get(rec.id, 0)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._ensure_sequence()
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'code' in vals:
            for rec in self.filtered('sequence_id'):
                rec.sequence_id.sudo().prefix = '%s/%%(year)s/' % rec.code.upper()
        return res

    def _ensure_sequence(self):
        for rec in self:
            if rec.sequence_id:
                continue
            rec.sequence_id = self.env['ir.sequence'].sudo().create({
                'name': 'Policy document: %s' % rec.name,
                'code': 'policy.document.%s' % rec.code.lower(),
                'prefix': '%s/%%(year)s/' % rec.code.upper(),
                'padding': 4,
                'company_id': False,
                'implementation': 'standard',
            })

    def _next_number(self):
        self.ensure_one()
        self._ensure_sequence()
        return self.sequence_id.sudo().next_by_id()


class PolicyDocumentTag(models.Model):
    _name = 'policy.document.tag'
    _description = 'Policy Document Category'
    _order = 'name'

    name = fields.Char(required=True, translate=True)
    color = fields.Integer(default=5)

    _name_uniq = models.Constraint('unique (name)', 'This category already exists.')
