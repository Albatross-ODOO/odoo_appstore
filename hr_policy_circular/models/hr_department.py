# -*- coding: utf-8 -*-
from odoo import _, api, fields, models


class HrDepartment(models.Model):
    _inherit = 'hr.department'

    policy_no_manager_count = fields.Integer(compute='_compute_policy_counts', string='No Manager',
                                             help="Employees of this department without a Manager on their record.")
    policy_no_contact_count = fields.Integer(compute='_compute_policy_counts', string='No Contact',
                                             help="Employees with neither a work email nor a work mobile.")

    def _compute_policy_counts(self):
        rows = self.env['policy.department.coverage'].sudo().search([('department_id', 'in', self.ids)])
        by_department = {row.department_id.id: row for row in rows}
        for department in self:
            row = by_department.get(department.id)
            department.policy_no_manager_count = row.no_manager_count if row else 0
            department.policy_no_contact_count = row.no_contact_count if row else 0

    def action_policy_open_employees(self):
        """From the department picker on a document: who is in this department, read-only, in a dialog on top
        of the picker. Changes are made under Department Mapping."""
        self.ensure_one()
        count = self.env['hr.employee'].search_count([('department_id', '=', self.id)])
        return self.env['hr.employee']._policy_readonly_action(
            [('department_id', '=', self.id)],
            _("%(department)s: %(count)s employee(s)", department=self.complete_name, count=count))
