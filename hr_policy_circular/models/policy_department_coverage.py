# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.tools import SQL


class PolicyDepartmentCoverage(models.Model):
    """One row per department with the head count HR needs before circulating a policy, plus a first row per
    company for the employees who have no department at all. Read-only SQL view; clicking a row opens the
    employees behind the number in an editable list where HR fixes the mapping."""
    _name = 'policy.department.coverage'
    _description = 'Department Mapping'
    _auto = False
    _order = 'sequence, department_id, id'

    name = fields.Char(compute='_compute_name')
    sequence = fields.Integer(readonly=True)
    department_id = fields.Many2one('hr.department', string='Department', readonly=True)
    parent_id = fields.Many2one('hr.department', string='Parent Department', readonly=True)
    manager_id = fields.Many2one('hr.employee', string='Department Manager', readonly=True)
    company_id = fields.Many2one('res.company', readonly=True)
    employee_count = fields.Integer(string='Employees', readonly=True, aggregator='sum')
    no_manager_count = fields.Integer(string='No Manager', readonly=True, aggregator='sum',
                                      help="Employees of this department without a Manager on their record: "
                                           "nobody gets the escalation for them.")
    no_login_count = fields.Integer(string='No Login', readonly=True, aggregator='sum',
                                    help="Employees without a user login. They acknowledge through the personal "
                                         "link or a portal login.")
    no_contact_count = fields.Integer(string='No Contact', readonly=True, aggregator='sum',
                                      help="Employees with neither a work email nor a work mobile: "
                                           "the request cannot reach them.")

    @property
    def _table_query(self):
        counts = SQL("""
               COUNT(e.id) AS employee_count,
               COUNT(e.id) FILTER (WHERE e.parent_id IS NULL) AS no_manager_count,
               COUNT(e.id) FILTER (WHERE e.user_id IS NULL) AS no_login_count,
               COUNT(e.id) FILTER (WHERE NULLIF(BTRIM(e.work_email), '') IS NULL
                                     AND NULLIF(BTRIM(e.mobile_phone), '') IS NULL) AS no_contact_count""")
        return SQL("""
            SELECT d.id AS id,
                   1 AS sequence,
                   d.id AS department_id,
                   d.parent_id AS parent_id,
                   d.manager_id AS manager_id,
                   d.company_id AS company_id,
                   %(counts)s
              FROM hr_department d
         LEFT JOIN hr_version v ON v.department_id = d.id
         LEFT JOIN hr_employee e ON e.current_version_id = v.id AND e.active
             WHERE d.active
          GROUP BY d.id
         UNION ALL
            SELECT -c.id AS id,
                   0 AS sequence,
                   NULL AS department_id,
                   NULL AS parent_id,
                   NULL AS manager_id,
                   c.id AS company_id,
                   %(counts)s
              FROM res_company c
         LEFT JOIN (hr_employee e LEFT JOIN hr_version v ON v.id = e.current_version_id)
                ON e.company_id = c.id AND e.active AND v.department_id IS NULL
             WHERE c.active
          GROUP BY c.id
        """, counts=counts)

    @api.depends('department_id')
    def _compute_name(self):
        for row in self:
            row.name = row.department_id.complete_name if row.department_id else _("No department")

    def action_open_employees(self):
        """The employees behind the row, in the mapping list where HR sets department, job, manager and contact."""
        self.ensure_one()
        domain = [('company_id', '=', self.company_id.id)]
        if self.department_id:
            domain.append(('department_id', '=', self.department_id.id))
            name = _("%(department)s: %(count)s employee(s)", department=self.department_id.complete_name,
                     count=self.employee_count)
        else:
            domain.append(('department_id', '=', False))
            name = _("Employees without a department: %(count)s", count=self.employee_count)
        return self.env['hr.employee']._policy_mapping_action(
            domain, name, default_department_id=self.department_id.id, default_company_id=self.company_id.id)
