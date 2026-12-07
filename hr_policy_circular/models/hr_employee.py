# -*- coding: utf-8 -*-
from odoo import _, api, fields, models


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    policy_ack_ids = fields.One2many('policy.acknowledgement', 'employee_id', string='Policy Acknowledgements')
    policy_pending_count = fields.Integer(compute='_compute_policy_counts')
    policy_ack_count = fields.Integer(compute='_compute_policy_counts')

    def _compute_policy_counts(self):
        data = self.env['policy.acknowledgement']._read_group(
            [('employee_id', 'in', self.ids)], ['employee_id', 'state'], ['__count'])
        pending = {}
        total = {}
        for employee, state, count in data:
            total[employee.id] = total.get(employee.id, 0) + count
            if state in ('pending', 'notified', 'viewed', 'overdue'):
                pending[employee.id] = pending.get(employee.id, 0) + count
        for emp in self:
            emp.policy_pending_count = pending.get(emp.id, 0)
            emp.policy_ack_count = total.get(emp.id, 0)

    @api.model
    def _policy_mapping_action(self, domain, name, **context):
        """The mapping list (editable department, job, manager, email, mobile) for the given employees."""
        action = self.env['ir.actions.act_window']._for_xml_id('hr_policy_circular.action_policy_employee_mapping')
        action.update({'domain': domain, 'name': name, 'display_name': name, 'context': dict(context)})
        return action

    @api.model
    def _policy_readonly_action(self, domain, name, **context):
        """The read-only employee list in a dialog (from a document: picker, audience, no-department warning)."""
        action = self.env['ir.actions.act_window']._for_xml_id('hr_policy_circular.action_policy_employee_readonly')
        action.update({'domain': domain, 'name': name, 'display_name': name, 'context': dict(context)})
        return action

    def action_view_policy_acks(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('hr_policy_circular.action_policy_acknowledgement')
        action['domain'] = [('employee_id', '=', self.id)]
        # one employee: one line per document, no grouping
        action['context'] = {'create': False}
        action['name'] = _("Acknowledgements: %s", self.name)
        return action
