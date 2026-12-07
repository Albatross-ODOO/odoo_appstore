# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError
from odoo.tests import tagged

from .common import PolicyCommon


@tagged('post_install', '-at_install')
class TestDepartmentCoverage(PolicyCommon):
    """Department Mapping: head counts per department, the 'No department' row, and the click-through list."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Emp = cls.env['hr.employee']
        cls.dept_qa = cls.env['hr.department'].create({'name': 'PC Quality', 'manager_id': cls.carol.id})
        # Eve: no department at all. Frank: complete. Gina: no manager, no login, no email, no mobile.
        cls.eve = Emp.create({'name': 'Eve Nowhere', 'work_email': 'eve@example.com'})
        cls.frank = Emp.create({'name': 'Frank QA', 'department_id': cls.dept_qa.id, 'parent_id': cls.carol.id,
                                'work_email': 'frank@example.com', 'user_id': cls.hr_manager.id})
        cls.gina = Emp.create({'name': 'Gina QA', 'department_id': cls.dept_qa.id})

    def _rows(self, user=None):
        return self.env['policy.department.coverage'].with_user(user or self.hr_user).search([])

    def _row(self, department, rows=None):
        rows = rows if rows is not None else self._rows()
        if department:
            found = rows.filtered(lambda r: r.department_id == department)
        else:
            found = rows.filtered(lambda r: not r.department_id and r.company_id == self.company)
        self.assertEqual(len(found), 1, "exactly one row per department (and one 'No department' row per company)")
        return found

    def test_counts_per_department(self):
        qa = self._row(self.dept_qa)
        self.assertEqual((qa.employee_count, qa.no_manager_count, qa.no_login_count, qa.no_contact_count), (2, 1, 1, 1))
        self.assertEqual(qa.manager_id, self.carol)
        self.assertEqual(qa.name, 'PC Quality')
        self.assertEqual(qa.company_id, self.company)
        sales = self._row(self.dept_sales)
        self.assertEqual(sales.employee_count, 2, "Carol and Dave")
        self.assertEqual(sales.no_manager_count, 1, "Carol has no manager")
        self.assertEqual(sales.no_contact_count, 1, "Dave has neither email nor mobile")
        self.assertEqual(sales.no_login_count, 0)
        # a sub-department is its own row: Plant counts Bob, Operations counts Alice only
        self.assertEqual(self._row(self.dept_plant).employee_count, 1)
        self.assertEqual(self._row(self.dept_ops).employee_count, 1)
        self.assertEqual(self._row(self.dept_plant).parent_id, self.dept_ops)

    def test_unassigned_row_first_and_live(self):
        rows = self._rows()
        unassigned = self._row(None, rows)
        self.assertEqual(rows[0], unassigned, "the 'No department' row comes first")
        self.assertEqual(unassigned.name, 'No department')
        expected = self.env['hr.employee'].search_count([('department_id', '=', False), ('company_id', '=', self.company.id)])
        self.assertEqual(unassigned.employee_count, expected)
        self.assertGreaterEqual(expected, 1, "Eve")
        self.assertEqual(len(rows.filtered(lambda r: not r.department_id)), 1, "one such row per company the user sees")
        # HR gives Eve a department (what the click-through list does inline): the counts follow at once
        self.eve.with_user(self.hr_user).write({'department_id': self.dept_qa.id})
        self.env.invalidate_all()
        rows = self._rows()
        self.assertEqual(self._row(None, rows).employee_count, expected - 1)
        self.assertEqual(self._row(self.dept_qa, rows).employee_count, 3)
        # archived employees and archived departments drop out
        self.gina.active = False
        self.env.invalidate_all()
        self.assertEqual(self._row(self.dept_qa).employee_count, 2)
        self.dept_qa.active = False
        self.env.invalidate_all()
        self.assertFalse(self._rows().filtered(lambda r: r.department_id == self.dept_qa))

    def test_open_employees_action(self):
        rows = self._rows()
        action = self._row(self.dept_qa, rows).action_open_employees()
        self.assertEqual(action['res_model'], 'hr.employee')
        self.assertEqual(self.env['hr.employee'].search(action['domain']), self.frank | self.gina)
        self.assertIn('PC Quality', action['name'])
        self.assertIn('2', action['name'])
        self.assertEqual(action['context']['default_department_id'], self.dept_qa.id)
        self.assertEqual(action['context']['default_company_id'], self.company.id)
        self.assertEqual(action['views'][0][0], self.env.ref('hr_policy_circular.view_employee_list_policy_mapping').id)
        action = self._row(None, rows).action_open_employees()
        self.assertFalse(action['context']['default_department_id'])
        found = self.env['hr.employee'].search(action['domain'])
        self.assertIn(self.eve, found)
        self.assertNotIn(self.frank, found)
        self.assertIn('without a department', action['name'])

    def test_mapping_list_is_editable_by_hr(self):
        view = self.env.ref('hr_policy_circular.view_employee_list_policy_mapping')
        arch = self.env['hr.employee'].with_user(self.hr_user).get_views([(view.id, 'list')])['views']['list']['arch']
        self.assertIn('editable="bottom"', arch)
        self.assertIn('multi_edit="1"', arch)
        for field in ('department_id', 'job_id', 'parent_id', 'work_email', 'mobile_phone'):
            self.assertIn('name="%s"' % field, arch)
        # what the inline edit does
        self.gina.with_user(self.hr_user).write({'department_id': self.dept_sales.id, 'parent_id': self.carol.id,
                                                 'work_email': 'gina@example.com', 'mobile_phone': '+91 98765 00009'})
        self.assertEqual(self.gina.department_id, self.dept_sales)
        self.assertEqual(self.gina.parent_id, self.carol)

    def test_only_hr_users(self):
        with self.assertRaises(AccessError):
            self.env['policy.department.coverage'].with_user(self.alice_user).search([])
        # the HR Manager of the app also sees it (hr.group_hr_manager implies hr.group_hr_user)
        self.assertTrue(self._rows(self.hr_manager))

    def test_document_audience_view(self):
        doc = self._make_doc(department_ids=[(6, 0, [self.dept_sales.id])])
        self.assertEqual(doc.audience_count, 2)
        action = doc.with_user(self.hr_user).action_view_audience()
        self.assertEqual(action['res_model'], 'hr.employee')
        self.assertEqual(action['target'], 'new')
        self.assertEqual(action['views'][0][0], self.env.ref('hr_policy_circular.view_employee_list_policy_readonly').id)
        self.assertEqual(set(action['domain'][0][2]), {self.carol.id, self.dave.id})
        self.assertEqual(action['context'].get('search_default_group_department'), 1)
        self.assertIn(doc.title, action['name'])

    def test_department_picker_counts_and_button(self):
        dept = self.dept_qa.with_user(self.hr_user)
        self.assertEqual((dept.total_employee, dept.policy_no_manager_count, dept.policy_no_contact_count), (2, 1, 1))
        self.assertEqual(self.dept_sales.with_user(self.hr_user).policy_no_contact_count, 1, "Dave")
        action = dept.action_policy_open_employees()
        self.assertEqual(action['target'], 'new', "opens on top of the picker, the document stays open")
        self.assertEqual(self.env['hr.employee'].search(action['domain']), self.frank | self.gina)
        self.assertIn('PC Quality', action['display_name'])
        readonly = self.env.ref('hr_policy_circular.view_employee_list_policy_readonly')
        self.assertEqual([tuple(v) for v in action['views']], [(readonly.id, 'list')], "read-only list, no form: changes happen under Department Mapping")
        arch = self.env['hr.employee'].with_user(self.hr_user).get_views([(readonly.id, 'list')])['views']['list']['arch']
        self.assertIn('edit="false"', arch)
        self.assertNotIn('editable=', arch)
        # the picker behind the Department field uses the list with the button
        form = self.env['policy.document'].with_user(self.hr_user).get_views(
            [(self.env.ref('hr_policy_circular.view_policy_document_form').id, 'form')])['views']['form']['arch']
        self.assertIn("'list_view_ref': 'hr_policy_circular.view_department_list_policy_picker'", form)
        picker = self.env.ref('hr_policy_circular.view_department_list_policy_picker')
        arch = self.env['hr.department'].with_user(self.hr_user).get_views([(picker.id, 'list')])['views']['list']['arch']
        self.assertIn('name="action_policy_open_employees"', arch)
        self.assertIn('name="policy_no_manager_count"', arch)

    def test_document_unassigned_warning(self):
        doc = self._make_doc()
        expected = self.env['hr.employee'].search_count([('department_id', '=', False), ('company_id', '=', self.company.id)])
        self.assertGreaterEqual(expected, 1, "Eve")
        self.assertEqual(doc.unassigned_count, expected)
        action = doc.with_user(self.hr_user).action_view_unassigned()
        self.assertEqual(action['target'], 'new')
        self.assertEqual(action['views'][0][0], self.env.ref('hr_policy_circular.view_employee_list_policy_readonly').id)
        found = self.env['hr.employee'].search(action['domain'])
        self.assertIn(self.eve, found)
        self.assertNotIn(self.frank, found)
        self.eve.with_user(self.hr_user).write({'department_id': self.dept_qa.id})
        doc.invalidate_recordset(['unassigned_count'])
        self.assertEqual(doc.unassigned_count, expected - 1)
