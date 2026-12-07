# -*- coding: utf-8 -*-
import base64

from odoo.tests import TransactionCase

def _minimal_pdf():
    """A one-page PDF with a correct cross-reference table (PyPDF parses it without warnings)."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << >> >>",
    ]
    stream = b"BT 72 720 Td (Leave Policy) Tj ET"
    objects.append(b"<< /Length %d >> stream\n" % len(stream) + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


MINIMAL_PDF = _minimal_pdf()


class PolicyCommon(TransactionCase):
    """Two departments (Operations with Plant below it, Sales), four employees, HR users."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        cls.company = env.company
        cls.company.write({
            'policy_due_days': 7, 'policy_reminder_first_days': 3, 'policy_reminder_every_days': 3,
            'policy_reminder_max': 3, 'policy_escalation_days': 1, 'policy_escalation_repeat_days': 7,
            'policy_send_hour': 0.0, 'policy_channel_email': True, 'policy_channel_whatsapp': True,
            'policy_channel_sms': False, 'policy_secure_link': False, 'policy_require_approval': False, 'policy_default_method': 'tick',
        })
        cls.company.partner_id.tz = 'Asia/Kolkata'
        Users = env['res.users'].with_context(no_reset_password=True, mail_create_nolog=True)
        cls.hr_user = Users.create({
            'name': 'Hema HR', 'login': 'pc_hema', 'email': 'hema@example.com',
            'group_ids': [(6, 0, [env.ref('hr_policy_circular.group_policy_officer').id, env.ref('hr.group_hr_user').id])],
        })
        cls.hr_manager = Users.create({
            'name': 'Manav HR Manager', 'login': 'pc_manav', 'email': 'manav@example.com',
            'group_ids': [(6, 0, [env.ref('hr_policy_circular.group_policy_manager').id, env.ref('hr.group_hr_manager').id])],
        })
        cls.alice_user = Users.create({'name': 'Alice Ops', 'login': 'pc_alice', 'email': 'alice@example.com',
                                       'group_ids': [(6, 0, [env.ref('base.group_user').id])]})
        cls.carol_user = Users.create({'name': 'Carol Sales Lead', 'login': 'pc_carol', 'email': 'carol@example.com',
                                       'group_ids': [(6, 0, [env.ref('base.group_user').id])]})
        cls.dave_user = Users.create({'name': 'Dave Sales', 'login': 'pc_dave', 'email': 'dave@example.com',
                                      'group_ids': [(6, 0, [env.ref('base.group_user').id])]})

        cls.dept_ops = env['hr.department'].create({'name': 'PC Operations'})
        cls.dept_plant = env['hr.department'].create({'name': 'PC Plant', 'parent_id': cls.dept_ops.id})
        cls.dept_sales = env['hr.department'].create({'name': 'PC Sales'})
        cls.loc_hq = env['hr.work.location'].create({'name': 'PC HQ', 'address_id': cls.company.partner_id.id})
        cls.loc_plant = env['hr.work.location'].create({'name': 'PC Plant Site', 'address_id': cls.company.partner_id.id})
        cls.job_eng = env['hr.job'].create({'name': 'PC Engineer'})
        cls.job_sales = env['hr.job'].create({'name': 'PC Sales Executive'})
        cls.tag_field = env['hr.employee.category'].create({'name': 'PC Field'})

        Emp = env['hr.employee']
        cls.carol = Emp.create({'name': 'Carol Sales Lead', 'user_id': cls.carol_user.id, 'department_id': cls.dept_sales.id,
                                'job_id': cls.job_sales.id, 'work_location_id': cls.loc_hq.id, 'work_email': 'carol@example.com',
                                'mobile_phone': '+91 98765 00001'})
        cls.alice = Emp.create({'name': 'Alice Ops', 'user_id': cls.alice_user.id, 'department_id': cls.dept_ops.id,
                                'job_id': cls.job_eng.id, 'work_location_id': cls.loc_hq.id, 'work_email': 'alice@example.com',
                                'mobile_phone': '+91 98765 00002', 'parent_id': cls.carol.id})
        cls.bob = Emp.create({'name': 'Bob Plant', 'department_id': cls.dept_plant.id, 'job_id': cls.job_eng.id,
                              'work_location_id': cls.loc_plant.id, 'work_email': 'bob@example.com',
                              'mobile_phone': '+91 98765 00003', 'parent_id': cls.carol.id,
                              'category_ids': [(6, 0, [cls.tag_field.id])]})
        cls.dave = Emp.create({'name': 'Dave Sales', 'user_id': cls.dave_user.id, 'department_id': cls.dept_sales.id,
                               'job_id': cls.job_sales.id, 'work_location_id': cls.loc_hq.id, 'parent_id': cls.carol.id})
        # Dave: no email, no phone on purpose (skip paths).
        cls.dave_user.email = False
        cls.type_policy = env.ref('hr_policy_circular.type_policy')

    def _make_doc(self, user=None, **vals):
        values = {
            'title': 'Leave Policy 2026',
            'type_id': self.type_policy.id,
            'pdf_file': base64.b64encode(MINIMAL_PDF).decode(),
            'pdf_filename': 'leave_policy.pdf',
            'department_ids': [(6, 0, [self.dept_ops.id])],
        }
        values.update(vals)
        return self.env['policy.document'].with_user(user or self.hr_user).create(values)

    def _circulate(self, doc, **kw):
        doc.with_user(self.hr_user)._action_circulate(**kw)
        return doc.ack_ids

    def _ack_of(self, doc, employee):
        return doc.ack_ids.filtered(lambda a: a.employee_id == employee)
