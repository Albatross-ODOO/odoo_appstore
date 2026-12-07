# -*- coding: utf-8 -*-
from datetime import datetime, timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import PolicyCommon

OPEN = ('pending', 'notified', 'viewed', 'overdue')


@tagged('post_install', '-at_install')
class TestPolicyFlow(PolicyCommon):

    # ---------------- step 2: document ----------------
    def test_number_and_defaults(self):
        doc = self._make_doc()
        self.assertTrue(doc.name.startswith('POL/'), doc.name)
        self.assertEqual(doc.state, 'draft')
        self.assertEqual(doc.declaration_text, self.company.policy_declaration_text)
        self.assertEqual(doc.due_days, 7)
        self.assertTrue(doc.pdf_checksum)
        circ = self._make_doc(type_id=self.env.ref('hr_policy_circular.type_circular').id)
        self.assertTrue(circ.name.startswith('CIR/'), circ.name)

    def test_locked_fields_after_circulation(self):
        doc = self._make_doc()
        self._circulate(doc)
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).write({'declaration_text': 'changed'})
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).write({'pdf_file': False})
        # the plan and the audience stay editable
        doc.with_user(self.hr_user).write({'reminder_max': 5, 'employee_ids': [(4, self.dave.id)]})
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).unlink()

    # ---------------- step 3: audience ----------------
    def test_audience_department_with_and_without_children(self):
        doc = self._make_doc()
        self.assertEqual(doc._audience_employees(), self.alice | self.bob)
        doc.include_sub_departments = False
        self.assertEqual(doc._audience_employees(), self.alice)
        self.assertEqual(doc.audience_count, 1)

    def test_audience_other_selectors(self):
        doc = self._make_doc(department_ids=[(5, 0, 0)], location_ids=[(6, 0, [self.loc_plant.id])])
        self.assertEqual(doc._audience_employees(), self.bob)
        doc.write({'location_ids': [(5, 0, 0)], 'job_ids': [(6, 0, [self.job_sales.id])]})
        self.assertEqual(doc._audience_employees(), self.carol | self.dave)
        doc.write({'job_ids': [(5, 0, 0)], 'category_ids': [(6, 0, [self.tag_field.id])]})
        self.assertEqual(doc._audience_employees(), self.bob)
        doc.write({'category_ids': [(5, 0, 0)], 'employee_ids': [(6, 0, [self.alice.id, self.dave.id])]})
        self.assertEqual(doc._audience_employees(), self.alice | self.dave)
        doc.write({'employee_ids': [(5, 0, 0)]})
        self.assertFalse(doc._audience_employees())
        doc.write({'all_employees': True, 'exclude_employee_ids': [(6, 0, [self.carol.id])]})
        everyone = doc._audience_employees()
        self.assertIn(self.alice, everyone)
        self.assertNotIn(self.carol, everyone)

    def test_circulate_creates_one_request_each_and_is_idempotent(self):
        doc = self._make_doc()
        acks = self._circulate(doc)
        self.assertEqual(doc.state, 'circulation')
        self.assertEqual(len(acks), 2)
        self.assertEqual(set(acks.mapped('employee_id')), {self.alice, self.bob})
        self.assertEqual(doc.due_date, fields.Date.context_today(doc) + timedelta(days=7))
        self.assertEqual(self._ack_of(doc, self.bob).department_id, self.dept_plant)
        self.assertEqual(self._ack_of(doc, self.bob).manager_id, self.carol)
        # refresh adds nobody
        doc.with_user(self.hr_user).action_refresh_audience()
        self.assertEqual(len(doc.ack_ids), 2)
        # widen the audience -> only the newcomer is added
        doc.with_user(self.hr_user).write({'employee_ids': [(4, self.dave.id)]})
        doc.with_user(self.hr_user).action_refresh_audience()
        self.assertEqual(len(doc.ack_ids), 3)
        self.assertEqual(doc.ack_total, 3)
        self.assertEqual(doc.ack_pending, 3)
        with self.assertRaises(UserError):
            self._circulate(doc)

    def test_circulate_needs_pdf_and_audience(self):
        doc = self._make_doc(pdf_file=False)
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).action_open_circulate_wizard()
        doc2 = self._make_doc(department_ids=[(5, 0, 0)])
        with self.assertRaises(UserError):
            doc2.with_user(self.hr_user).action_open_circulate_wizard()

    def test_circulate_wizard(self):
        doc = self._make_doc()
        action = doc.with_user(self.hr_user).action_open_circulate_wizard()
        wizard = self.env['policy.circulate.wizard'].with_user(self.hr_user).with_context(action['context']).create({})
        self.assertEqual(wizard.audience_count, 2)
        self.assertEqual(wizard.no_login_count, 1)  # Bob
        wizard.due_date = fields.Date.context_today(doc) + timedelta(days=3)
        wizard.action_confirm()
        self.assertEqual(doc.state, 'circulation')
        self.assertEqual(doc.due_date, fields.Date.context_today(doc) + timedelta(days=3))
        self.assertEqual(doc.validation_method, 'tick')

    # ---------------- step 4: notifications ----------------
    def test_notifications_logged_per_channel(self):
        doc = self._make_doc(employee_ids=[(6, 0, [self.dave.id])])
        acks = self._circulate(doc)
        alice_ack = self._ack_of(doc, self.alice)
        dave_ack = self._ack_of(doc, self.dave)
        self.assertEqual(alice_ack.state, 'notified')
        self.assertTrue(alice_ack.notified_on)
        email_logs = alice_ack.log_ids.filtered(lambda l: l.channel == 'email' and l.kind == 'initial')
        self.assertEqual(email_logs.mapped('state'), ['sent'])
        self.assertTrue(email_logs.mail_id)
        self.assertIn('alice@example.com', email_logs.mail_id.sudo().email_to)
        self.assertIn(alice_ack.token, email_logs.mail_id.sudo().body_html)
        # Dave has no email: skipped, with a reason, still a request
        dave_logs = dave_ack.log_ids.filtered(lambda l: l.channel == 'email')
        self.assertEqual(dave_logs.mapped('state'), ['skipped'])
        self.assertIn('No email', dave_logs.note)
        self.assertEqual(dave_ack.state, 'pending')
        # in-system: activity for employees with a login
        self.assertTrue(alice_ack.activity_ids.filtered(lambda a: a.user_id == self.alice_user))
        self.assertFalse(self._ack_of(doc, self.bob).activity_ids)
        if not acks._whatsapp_installed():
            self.assertFalse(acks.log_ids.filtered(lambda l: l.channel == 'whatsapp'))

    def test_personal_link(self):
        doc = self._make_doc()
        acks = self._circulate(doc)
        for ack in acks:
            self.assertTrue(ack.token and len(ack.token) > 20)
            self.assertIn('/policy/ack/%s' % ack.token, ack.ack_url)
        self.assertNotEqual(acks[0].token, acks[1].token)

    # ---------------- step 5: acknowledgement ----------------
    def test_employee_acknowledges_by_tick(self):
        doc = self._make_doc()
        self._circulate(doc)
        ack = self._ack_of(doc, self.alice)
        action = ack.with_user(self.alice_user).action_open_acknowledge_wizard()
        self.assertEqual(ack.state, 'viewed')
        wizard = self.env['policy.acknowledge.wizard'].with_user(self.alice_user).with_context(action['context']).create({})
        with self.assertRaises(UserError):
            wizard.action_confirm()  # box not ticked
        wizard.write({'confirmed': True, 'comment': 'Clear, thanks'})
        wizard.action_confirm()
        self.assertEqual(ack.state, 'acknowledged')
        self.assertTrue(ack.acknowledged_on)
        self.assertEqual(ack.ack_user_id, self.alice_user)
        self.assertEqual(ack.ack_channel, 'web')
        self.assertEqual(ack.ack_file_checksum, doc.pdf_checksum)
        self.assertEqual(ack.ack_declaration_text, doc.declaration_text)
        self.assertEqual(ack.ack_comment, 'Clear, thanks')
        self.assertFalse(ack.activity_ids)
        self.assertEqual(doc.ack_done, 1)
        self.assertEqual(doc.completion_pct, 50.0)
        with self.assertRaises(UserError):
            ack._do_acknowledge()  # once only

    def test_only_the_employee_can_acknowledge(self):
        doc = self._make_doc(employee_ids=[(6, 0, [self.dave.id])])
        self._circulate(doc)
        alice_ack = self._ack_of(doc, self.alice)
        with self.assertRaises(AccessError):
            alice_ack.with_user(self.dave_user).read(['state'])
        with self.assertRaises(AccessError):
            alice_ack.with_user(self.dave_user).action_open_acknowledge_wizard()
        with self.assertRaises(AccessError):
            alice_ack.with_user(self.alice_user).write({'state': 'acknowledged'})
        # the document itself: Alice reads hers, Dave reads his, the one without a request cannot
        doc.with_user(self.alice_user).read(['title'])
        other = self._make_doc(department_ids=[(5, 0, 0)], employee_ids=[(6, 0, [self.bob.id])])
        self._circulate(other)
        with self.assertRaises(AccessError):
            other.with_user(self.alice_user).read(['title'])

    def test_reporting_manager_sees_the_team_only(self):
        doc = self._make_doc(employee_ids=[(6, 0, [self.dave.id, self.carol.id])])
        self._circulate(doc)
        dave_ack = self._ack_of(doc, self.dave)
        # Carol manages Dave: she reads his request, cannot acknowledge it
        self.assertEqual(dave_ack.with_user(self.carol_user).read(['state'])[0]['state'], 'pending')
        with self.assertRaises(AccessError):
            dave_ack.with_user(self.carol_user).action_open_acknowledge_wizard()
        # Dave does not manage Carol
        with self.assertRaises(AccessError):
            self._ack_of(doc, self.carol).with_user(self.dave_user).read(['state'])
        team = self.env['policy.acknowledgement'].with_user(self.carol_user).search([('is_in_my_team', '=', True)])
        self.assertEqual(set(team.mapped('employee_id')), {self.alice, self.bob, self.dave})
        self.assertTrue(dave_ack.with_user(self.carol_user).is_in_my_team)
        self.assertFalse(self._ack_of(doc, self.carol).with_user(self.carol_user).is_in_my_team)
        # a user without any employee has an empty team
        self.assertFalse(self.env['policy.acknowledgement'].with_user(self.hr_user).search([('is_in_my_team', '=', True)]))
        # the window action itself opens for a plain user
        action = self.env['ir.actions.act_window'].with_user(self.carol_user)._for_xml_id(
            'hr_policy_circular.action_policy_my_team')
        self.assertEqual(action['res_model'], 'policy.acknowledgement')
        self.assertEqual(action['domain'], "[('is_in_my_team', '=', True)]")

    def test_reporting_manager_reminds_the_team_only(self):
        doc = self._make_doc(employee_ids=[(6, 0, [self.dave.id, self.carol.id])])
        self._circulate(doc)
        dave_ack, carol_ack = self._ack_of(doc, self.dave), self._ack_of(doc, self.carol)
        # Carol manages Dave: Remind Now works on his request
        dave_ack.with_user(self.carol_user).action_remind()
        self.assertEqual(dave_ack.reminder_count, 1)
        # Dave can read his own request but is not his own manager, and does not manage Carol
        with self.assertRaises(AccessError):
            dave_ack.with_user(self.dave_user).action_remind()
        with self.assertRaises(AccessError):
            carol_ack.with_user(self.dave_user).action_remind()
        self.assertEqual(carol_ack.reminder_count, 0)
        # HR reminds anyone
        carol_ack.with_user(self.hr_user).action_remind()
        self.assertEqual(carol_ack.reminder_count, 1)

    # ---------------- step 6: reminders and overdue ----------------
    def test_reminder_schedule(self):
        start = fields.Datetime.now().replace(hour=6, minute=0, second=0, microsecond=0)
        Ack = self.env['policy.acknowledgement']
        with freeze_time(start):
            doc = self._make_doc()
            self._circulate(doc)
        # the database stamps create_date with the real clock, not the frozen one: in real use both are the
        # circulation time, so give the requests that time (else the test fails from 00:00 to 05:30 IST)
        self.env.flush_all()
        self.env.cr.execute("UPDATE policy_acknowledgement SET create_date = %s WHERE id IN %s", (start, tuple(doc.ack_ids.ids)))
        doc.ack_ids.invalidate_recordset(['create_date'])
        ack = self._ack_of(doc, self.alice)
        self.assertEqual(ack.reminder_count, 0)

        def run(days):
            with freeze_time(start + timedelta(days=days)):
                today = Ack._company_local_now(self.company).date()
                Ack.sudo()._cron_reminders(self.company, today)
                Ack.sudo()._cron_mark_overdue(self.company, today)

        run(1)
        self.assertEqual(ack.reminder_count, 0)
        run(3)
        self.assertEqual(ack.reminder_count, 1)
        run(3)   # same day: no second reminder
        self.assertEqual(ack.reminder_count, 1)
        run(5)
        self.assertEqual(ack.reminder_count, 1)
        run(6)
        self.assertEqual(ack.reminder_count, 2)
        run(8)
        self.assertEqual(ack.state, 'overdue')  # due day 7 passed
        run(9)
        self.assertEqual(ack.reminder_count, 3)
        run(12)
        self.assertEqual(ack.reminder_count, 3)  # maximum reached
        reminder_logs = ack.log_ids.filtered(lambda l: l.kind == 'reminder' and l.channel == 'email')
        self.assertEqual(len(reminder_logs), 3)
        self.assertEqual(reminder_logs.mapped('state'), ['sent'] * 3)
        # acknowledged employees get nothing more
        ack._do_acknowledge(ack_user=self.alice_user)
        run(15)
        self.assertEqual(ack.reminder_count, 3)

    def test_escalation_digest_per_manager(self):
        start = fields.Datetime.now().replace(hour=6, minute=0, second=0, microsecond=0)
        self.company.policy_hr_user_ids = [(6, 0, [self.hr_user.id])]
        Ack = self.env['policy.acknowledgement']
        with freeze_time(start):
            doc = self._make_doc()  # Alice + Bob, both report to Carol
            self._circulate(doc)
        mails_before = self.env['mail.mail'].search_count([])
        with freeze_time(start + timedelta(days=8)):
            today = Ack._company_local_now(self.company).date()
            Ack.sudo()._cron_mark_overdue(self.company, today)
            Ack.sudo()._cron_escalations(self.company, today)
        mails = self.env['mail.mail'].search([], order='id desc', limit=self.env['mail.mail'].search_count([]) - mails_before)
        digests = mails.filtered(lambda m: 'pending policy acknowledgement' in (m.subject or ''))
        self.assertEqual(len(digests), 1, "one digest for Carol, not one per employee")
        self.assertIn('carol@example.com', digests.email_to)
        self.assertIn('hema@example.com', digests.email_to)
        self.assertIn('Alice Ops', digests.body_html)
        self.assertIn('Bob Plant', digests.body_html)
        acks = doc.ack_ids
        self.assertTrue(all(acks.mapped('escalated_on')))
        self.assertEqual(acks.mapped('escalation_count'), [1, 1])
        # repeat guard: next day nothing, a week later again
        with freeze_time(start + timedelta(days=9)):
            today = Ack._company_local_now(self.company).date()
            Ack.sudo()._cron_escalations(self.company, today)
        self.assertEqual(acks.mapped('escalation_count'), [1, 1])
        with freeze_time(start + timedelta(days=15)):
            today = Ack._company_local_now(self.company).date()
            Ack.sudo()._cron_escalations(self.company, today)
        self.assertEqual(acks.mapped('escalation_count'), [2, 2])

    def test_remind_now_and_due_date_propagation(self):
        doc = self._make_doc()
        self._circulate(doc)
        doc.with_user(self.hr_user).action_remind_all()
        self.assertEqual(set(doc.ack_ids.mapped('reminder_count')), {1})
        new_due = fields.Date.context_today(doc) + timedelta(days=20)
        doc.with_user(self.hr_user).write({'due_date': new_due})
        self.assertEqual(set(doc.ack_ids.mapped('due_date')), {new_due})

    # ---------------- step 7/8: exemption, closure, register ----------------
    def test_close_rules_exempt_force_close_reopen(self):
        doc = self._make_doc()
        self._circulate(doc)
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).action_close()
        bob_ack = self._ack_of(doc, self.bob)
        bob_ack.with_user(self.hr_user)._do_exempt('On long leave')
        self.assertEqual(bob_ack.state, 'exempted')
        self.assertEqual(bob_ack.exempt_reason, 'On long leave')
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).action_close()  # Alice still pending
        # force close needs the manager group
        wiz = self.env['policy.close.wizard'].with_user(self.hr_user).create(
            {'document_id': doc.id, 'mode': 'force_close', 'reason': 'Deadline passed'})
        with self.assertRaises(AccessError):
            wiz.action_confirm()
        self.company.policy_hr_user_ids = [(6, 0, [self.hr_user.id])]
        wiz = self.env['policy.close.wizard'].with_user(self.hr_manager).create(
            {'document_id': doc.id, 'mode': 'force_close', 'reason': 'Deadline passed'})
        wiz.action_confirm()
        self.assertEqual(doc.state, 'closed')
        alice_ack = self._ack_of(doc, self.alice)
        self.assertEqual(alice_ack.state, 'not_acknowledged')
        self.assertEqual(alice_ack.closure_note, 'Deadline passed')
        self.assertEqual(doc.ack_not_done, 1)
        self.assertEqual(doc.completion_pct, 0.0)
        self.assertTrue(self.env['mail.mail'].search([('subject', 'ilike', 'Closed: %s' % doc.name)], limit=1))
        with self.assertRaises(UserError):
            doc.with_user(self.hr_manager).write({'title': 'Edited after closure'})
        doc.with_user(self.hr_manager).write({'review_date': fields.Date.today()})  # still allowed
        # reopen
        wiz = self.env['policy.close.wizard'].with_user(self.hr_manager).create(
            {'document_id': doc.id, 'mode': 'reopen', 'reason': 'Audit asked for 100 %'})
        wiz.action_confirm()
        self.assertEqual(doc.state, 'circulation')
        self.assertIn(alice_ack.state, OPEN)
        alice_ack._do_acknowledge(ack_user=self.alice_user)
        doc.with_user(self.hr_user).action_close()
        self.assertEqual(doc.state, 'closed')

    def test_requests_are_never_deleted(self):
        doc = self._make_doc()
        self._circulate(doc)
        with self.assertRaises(UserError):
            doc.ack_ids[0].with_user(self.hr_manager).unlink()

    def test_cancel_and_back_to_draft(self):
        doc = self._make_doc()
        doc.with_user(self.hr_user)._do_cancel('Wrong file')
        self.assertEqual(doc.state, 'cancelled')
        doc.with_user(self.hr_user).action_set_draft()
        self.assertEqual(doc.state, 'draft')
        self._circulate(doc)
        doc.with_user(self.hr_user)._do_cancel('Withdrawn')
        self.assertEqual(set(doc.ack_ids.mapped('state')), {'not_acknowledged'})
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).action_set_draft()

    def test_register_pdf_and_employee_tab(self):
        doc = self._make_doc()
        self._circulate(doc)
        self._ack_of(doc, self.alice)._do_acknowledge(ack_user=self.alice_user)
        html = self.env['ir.actions.report']._render_qweb_html('hr_policy_circular.report_policy_register', doc.ids)[0]
        self.assertIn(b'Acknowledgement Register', html)
        self.assertIn(b'Alice Ops', html)
        self.assertIn(b'Bob Plant', html)
        # every time on the register is in the company's zone, and the zone is stated
        self.company.partner_id.tz = 'Asia/Kolkata'
        self._ack_of(doc, self.alice).sudo().acknowledged_on = datetime(2026, 11, 24, 4, 45)
        html = self.env['ir.actions.report']._render_qweb_html('hr_policy_circular.report_policy_register', doc.ids)[0]
        self.assertIn(b'24 Nov 2026 10:15', html)
        self.assertIn(b'All times are in Asia/Kolkata', html)
        self.assertEqual(self.alice.policy_ack_count, 1)
        self.assertEqual(self.alice.policy_pending_count, 0)
        self.assertEqual(self.bob.policy_pending_count, 1)

    # ---------------- employees without a login ----------------
    def test_create_portal_logins(self):
        doc = self._make_doc()
        self._circulate(doc)
        bob_ack = self._ack_of(doc, self.bob)
        self.assertFalse(self.bob.user_id)
        created, skipped = doc.ack_ids.with_user(self.hr_user)._create_portal_logins()
        self.assertEqual(created, 1)   # Bob
        self.assertEqual(skipped, 1)   # Alice already has a login
        portal_user = self.env['res.users'].search([('login', '=', 'bob@example.com')])
        self.assertTrue(portal_user)
        self.assertTrue(portal_user._is_portal())
        self.assertEqual(bob_ack.partner_id, portal_user.partner_id)
        self.assertTrue(bob_ack._is_for_user(portal_user))
        # the portal user reads his own request and nobody else's
        self.assertEqual(bob_ack.with_user(portal_user).read(['state'])[0]['id'], bob_ack.id)
        with self.assertRaises(AccessError):
            self._ack_of(doc, self.alice).with_user(portal_user).read(['state'])
        bob_ack._do_acknowledge(ack_user=portal_user, channel='portal')
        self.assertEqual(bob_ack.state, 'acknowledged')

    def test_one_time_code(self):
        doc = self._make_doc()
        self._circulate(doc)
        ack = self._ack_of(doc, self.bob)
        Otp = self.env['policy.otp'].sudo()
        code = Otp._issue(ack, 'email')
        self.assertEqual(len(code), 6)
        for _i in range(4):
            ok, reason = Otp._verify(ack, '000000')
            self.assertEqual((ok, reason), (False, 'wrong'))
        ok, reason = Otp._verify(ack, '000000')
        self.assertEqual((ok, reason), (False, 'locked'))
        ok, reason = Otp._verify(ack, code)
        self.assertEqual((ok, reason), (False, 'no_code'))  # burnt
        code = Otp._issue(ack, 'email')
        self.assertEqual(Otp._verify(ack, code), (True, 'ok'))
        self.assertEqual(Otp._verify(ack, code), (False, 'no_code'))  # single use
        # expired
        code = Otp._issue(ack, 'email')
        Otp.search([('acknowledgement_id', '=', ack.id), ('used', '=', False)]).expires_at = fields.Datetime.now() - timedelta(minutes=1)
        self.assertEqual(Otp._verify(ack, code), (False, 'expired'))
        # sending by email puts the code in the mail
        self.company.policy_secure_link = True
        channels = [c[0] for c in ack._otp_channels()]
        self.assertIn('email', channels)
        self.assertTrue(ack._otp_send('email'))
        mail = ack.log_ids.filtered(lambda l: l.kind == 'otp').sorted('id')[-1:].mail_id
        self.assertIn('code to open', mail.subject)
        self.assertFalse(mail.model or mail.res_id, "a code mail is never linked to the request (chatter)")
        self.assertTrue(ack.log_ids.filtered(lambda l: l.kind == 'otp' and l.state == 'sent'))

    def test_cron_run_end_to_end(self):
        doc = self._make_doc()
        self._circulate(doc)
        # the cron must run without error on a fresh database (hour gate included)
        self.env['policy.acknowledgement']._cron_run()
        self.assertEqual(doc.state, 'circulation')

    def test_user_form_section_name_is_xml_safe(self):
        # The web client pastes each access section name into an XML string without escaping it
        # (res_user_group_ids_field.js: <group string="${category.name}">). An "&" here made every
        # user form crash with "An error occurred while parsing" on training (2026-12-04).
        category = self.env.ref('hr_policy_circular.module_category_policy')
        sections = self.env['res.groups']._get_view_group_hierarchy()['categories']
        ours = [c for c in sections if c['id'] == category.id]
        self.assertEqual(len(ours), 1, 'the Policies section must be on the user form')
        for char in '&<>"':
            self.assertNotIn(char, ours[0]['name'])
