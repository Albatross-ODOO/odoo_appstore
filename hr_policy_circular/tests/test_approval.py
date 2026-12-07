# -*- coding: utf-8 -*-
import re

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import PolicyCommon


@tagged('post_install', '-at_install')
class TestApproval(PolicyCommon):
    """Approval by one-time code: no circulation without it, the code by email, the record and the note."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.policy_require_approval = True

    def _code_mail(self, doc):
        return doc._approval_mail()

    def _code(self, mail):
        return re.search(r'>\s*(\d{6})\s*<', mail.body_html).group(1)

    def _wizard(self, doc, code):
        return self.env['policy.approval.wizard'].with_user(self.hr_user).create({'document_id': doc.id, 'code': code})

    def test_no_circulation_without_approval(self):
        doc = self._make_doc()
        self.assertEqual(doc.approval_state, 'none')
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).action_open_circulate_wizard()
        with self.assertRaises(UserError):
            self._circulate(doc)
        self.assertEqual(doc.state, 'draft')
        self.assertFalse(doc.ack_ids)

    def test_code_flow_records_approval(self):
        doc = self._make_doc()
        with self.assertRaises(UserError, msg="no approver email yet"):
            doc.with_user(self.hr_user).action_send_approval_code()
        doc.with_user(self.hr_user).write({'approver_email': 'hema@example.com'})
        doc.with_user(self.hr_user).action_send_approval_code()
        self.assertEqual(doc.approval_state, 'code_sent')
        self.assertTrue(doc.approval_code_sent_on)
        mail = self._code_mail(doc)
        self.assertTrue(mail)
        self.assertEqual(mail.email_to, 'hema@example.com')
        self.assertIn('Approval code', mail.subject)
        code = self._code(mail)
        self.assertTrue(any('Approval code sent to hema@example.com' in (m.body or '') for m in doc.message_ids))
        self.assertFalse(mail.model or mail.res_id, "the code mail is not linked to the document")
        self.assertFalse([m for m in doc.with_user(self.hr_user).message_ids if code in (m.body or '')],
                         "the code never shows in the document's chatter")
        # nor anywhere else the HR user who asked for it can read: not the author of the code mail's message
        self.assertFalse(self.env['mail.message'].with_user(self.hr_user).search([('body', 'ilike', code)]),
                         "the HR user who asked for the code cannot find it")
        self.assertFalse(self.env['mail.message'].with_user(self.hr_manager).search([('body', 'ilike', code)]),
                         "nor can another HR user")
        # a wrong code is refused, the document stays unapproved
        with self.assertRaises(UserError):
            self._wizard(doc, '000000').action_confirm()
        self.assertEqual(doc.approval_state, 'code_sent')
        with self.assertRaises(UserError, msg="still no circulation"):
            self._circulate(doc)
        # the right code approves: who, when, and the note
        self._wizard(doc, code).action_confirm()
        self.assertEqual(doc.approval_state, 'approved')
        self.assertEqual(doc.approved_by, 'Hema HR (hema@example.com)', "a known user's address shows the name")
        self.assertTrue(doc.approved_on)
        self.assertEqual(doc.approval_date, fields.Date.context_today(doc))
        note = doc.message_ids.filtered(lambda m: 'Approved by Hema HR (hema@example.com) on' in (m.body or ''))
        self.assertEqual(len(note), 1)
        self.assertEqual(note.subtype_id, self.env.ref('mail.mt_note'))
        self.assertIn('entered by Hema HR', note.body)
        # the code is single-use, the address is locked, the approval cannot be typed by hand
        with self.assertRaises(UserError):
            self._wizard(doc, code).action_confirm()
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).write({'approver_email': 'someone@example.com'})
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).write({'approval_state': 'none'})
        # now it circulates, and the approval stays locked afterwards
        self._circulate(doc)
        self.assertEqual(doc.state, 'circulation')
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).write({'approver_email': 'late@example.com'})
        self.assertEqual(doc.approved_by, 'Hema HR (hema@example.com)')

    def test_wrong_tries_then_resend(self):
        doc = self._make_doc(approver_email='boss@example.com')
        doc.with_user(self.hr_user).action_send_approval_code()
        first_code = self._code(self._code_mail(doc))
        with self.assertRaises(UserError):
            self._wizard(doc, '111111').action_confirm()
        # (in production the wrong try above is kept by policy.otp._keep through its own cursor although the wizard's
        # UserError rolls the request back; the test cursor cannot show that, so the count is exercised on the model)
        Otp = self.env['policy.otp'].sudo()
        for _i in range(4):
            self.assertEqual(Otp._verify(doc, '111111'), (False, 'wrong'))
        self.assertEqual(Otp._verify(doc, '111111'), (False, 'locked'))
        self.assertEqual(Otp._verify(doc, first_code), (False, 'no_code'), "burnt after five wrong tries")
        with self.assertRaises(UserError, msg="burnt after five wrong tries"):
            self._wizard(doc, first_code).action_confirm()
        doc.with_user(self.hr_user).action_send_approval_code()
        new_code = self._code(self._code_mail(doc))
        self.assertNotEqual(new_code, first_code)
        self._wizard(doc, new_code).action_confirm()
        self.assertEqual(doc.approval_state, 'approved')
        self.assertEqual(doc.approved_by, 'boss@example.com', "an unknown address is recorded as is")

    def test_expired_code(self):
        with freeze_time('2026-12-04 10:00:00'):
            doc = self._make_doc(approver_email='boss@example.com')
            doc.with_user(self.hr_user).action_send_approval_code()
            code = self._code(self._code_mail(doc))
        with freeze_time('2026-12-04 10:15:00'):
            with self.assertRaisesRegex(UserError, 'expired'):
                self._wizard(doc, code).action_confirm()
            self.assertEqual(doc.approval_state, 'code_sent')

    def test_reset_is_for_managers(self):
        doc = self._make_doc(approver_email='hema@example.com')
        doc.with_user(self.hr_user).action_send_approval_code()
        self._wizard(doc, self._code(self._code_mail(doc))).action_confirm()
        with self.assertRaises(AccessError):
            doc.with_user(self.hr_user).action_reset_approval()
        doc.with_user(self.hr_manager).action_reset_approval()
        self.assertEqual(doc.approval_state, 'none')
        self.assertFalse(doc.approved_by)
        self.assertFalse(doc.approved_on)
        with self.assertRaises(UserError):
            self._circulate(doc)
        doc.with_user(self.hr_user).write({'approver_email': 'other@example.com'})

    def test_live_server_keeps_no_code_email(self):
        # a live server: the code email is deleted once sent, and nobody can open it in the system
        doc = self._make_doc(approver_email='boss@example.com')
        doc.with_user(self.hr_user).action_send_approval_code()
        mail = self._code_mail(doc)
        self.assertTrue(mail.auto_delete, "deleted as soon as it is sent: the code stays in the approver's mailbox only")
        admin = self.env.ref('base.user_admin')
        self.assertFalse(doc.with_user(admin).show_sent_code_email)
        with self.assertRaises(UserError):
            doc.with_user(admin).action_open_approval_mail()

    def test_admin_opens_the_sent_email(self):
        # a test copy (training, demo) keeps the email for an administrator
        self.env['ir.config_parameter'].sudo().set_param('hr_policy_circular.keep_code_emails', 'True')
        doc = self._make_doc(approver_email='boss@example.com')
        self.assertTrue(doc.with_user(self.env.ref('base.user_admin')).show_sent_code_email)
        self.assertFalse(doc.with_user(self.hr_user).show_sent_code_email)
        with self.assertRaises(UserError, msg="nothing sent yet"):
            doc.with_user(self.env.ref('base.user_admin')).action_open_approval_mail()
        doc.with_user(self.hr_user).action_send_approval_code()
        action = doc.with_user(self.env.ref('base.user_admin')).action_open_approval_mail()
        self.assertEqual(action['res_model'], 'mail.mail')
        self.assertEqual(action['res_id'], self._code_mail(doc).id)
        self.assertFalse(self._code_mail(doc).auto_delete)
        with self.assertRaises(AccessError, msg="HR officers do not see the code"):
            doc.with_user(self.hr_user).action_open_approval_mail()

    def test_setting_off_skips_the_gate(self):
        self.company.policy_require_approval = False
        doc = self._make_doc()
        self._circulate(doc)
        self.assertEqual(doc.state, 'circulation')
        self.assertEqual(doc.approval_state, 'none')

    def test_copy_starts_unapproved(self):
        doc = self._make_doc(approver_email='hema@example.com')
        doc.with_user(self.hr_user).action_send_approval_code()
        self._wizard(doc, self._code(self._code_mail(doc))).action_confirm()
        copy = doc.copy()
        self.assertEqual(copy.approval_state, 'none')
        self.assertFalse(copy.approver_email)
        self.assertFalse(copy.approved_by)
