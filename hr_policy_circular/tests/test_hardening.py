# -*- coding: utf-8 -*-
import base64
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .common import MINIMAL_PDF, PolicyCommon

REGISTER = 'hr_policy_circular.report_policy_register'


@tagged('post_install', '-at_install')
class TestHardening(PolicyCommon):
    """The record of who approved, who received and who acknowledged cannot be written by hand, not even by HR
    with a hand-made request: only the app's own steps write it."""

    def _b64(self, data):
        return base64.b64encode(data).decode()

    # ---------------- the document ----------------
    def test_context_key_from_outside_lifts_no_lock(self):
        doc = self._make_doc()
        self._circulate(doc)
        for flag in (True, 1, 'yes'):
            forged = doc.with_user(self.hr_manager).with_context(policy_force_write=flag)
            with self.assertRaises(UserError):
                forged.write({'declaration_text': 'changed'})
            with self.assertRaises(UserError):
                forged.write({'pdf_file': self._b64(MINIMAL_PDF + b'\n% another file')})
            with self.assertRaises(UserError):
                forged.write({'approval_state': 'approved'})
            with self.assertRaises(UserError):
                forged.write({'state': 'draft'})
        self.assertEqual(doc.state, 'circulation')

    def test_status_is_written_by_the_buttons_only(self):
        doc = self._make_doc()
        checksum = doc.pdf_checksum
        for vals in ({'state': 'circulation'}, {'state': 'closed'}, {'circulated_on': '2026-01-01 00:00:00'},
                     {'circulated_by_id': self.hr_user.id}, {'closed_on': '2026-01-01 00:00:00'},
                     {'closed_by_id': self.hr_user.id}, {'close_reason': 'typed'}, {'pdf_checksum': 'abc'},
                     {'sign_template_ref': 5}, {'approval_code_sent_on': '2026-01-01 00:00:00'}):
            with self.assertRaises(AccessError, msg=str(vals)):
                doc.with_user(self.hr_manager).write(vals)
        self.assertEqual((doc.state, doc.pdf_checksum), ('draft', checksum))
        for vals in ({'state': 'circulation'}, {'state': 'closed'}, {'approval_state': 'approved'},
                     {'approved_on': '2026-01-01 00:00:00'}, {'circulated_on': '2026-01-01 00:00:00'},
                     {'pdf_checksum': 'abc'}):
            with self.assertRaises(UserError, msg=str(vals)):
                self._make_doc(user=self.hr_manager, **vals)
        # what the form itself sends for a new document is accepted
        fresh = self._make_doc(state='draft', approval_state='none', close_reason=False)
        self.assertEqual((fresh.state, fresh.approval_state), ('draft', 'none'))
        # and the buttons still do their work
        self._circulate(doc)
        self.assertEqual(doc.state, 'circulation')
        doc.with_user(self.hr_user).write({'reminder_max': 4, 'due_date': '2031-01-31'})
        doc.with_user(self.hr_user)._do_close('Done')
        self.assertEqual(doc.state, 'closed')
        doc.with_user(self.hr_manager)._do_reopen('One more week')
        self.assertEqual(doc.state, 'circulation')

    def test_approval_by_code_cannot_be_typed(self):
        doc = self._make_doc()
        # without approval by code, HR records who approved by hand
        doc.with_user(self.hr_user).write({'approved_by': 'The Director', 'approval_date': '2026-01-05'})
        self.assertEqual(doc.approved_by, 'The Director')
        self.company.policy_require_approval = True
        with self.assertRaises(UserError):
            doc.with_user(self.hr_user).write({'approved_by': 'Someone Else'})
        with self.assertRaises(UserError):
            doc.with_user(self.hr_manager).write({'approval_date': '2026-02-01'})
        with self.assertRaises(UserError):
            self._make_doc(user=self.hr_manager, approved_by='Typed In')
        self.assertEqual(doc.approved_by, 'The Director')

    def test_only_a_pdf_is_accepted(self):
        with self.assertRaises(ValidationError):
            self._make_doc(pdf_file=self._b64(b'PK\x03\x04' + b'word file ' * 50), pdf_filename='policy.docx')
        doc = self._make_doc()
        with self.assertRaises(ValidationError):
            doc.with_user(self.hr_user).write({'pdf_file': self._b64(b'<html><body>not a pdf</body></html>')})
        doc.with_user(self.hr_user).write({'pdf_file': self._b64(MINIMAL_PDF + b'\n% revised'), 'pdf_filename': 'v2.pdf'})

    def test_circulated_pdf_cannot_be_swapped_underneath(self):
        doc = self._make_doc()
        admin = self.env.ref('base.user_admin')
        Attachment = self.env['ir.attachment'].sudo()
        domain = [('res_model', '=', 'policy.document'), ('res_id', '=', doc.id), ('res_field', '=', 'pdf_file')]
        self.assertEqual(len(Attachment.search(domain)), 1)
        self._circulate(doc)
        attachment = Attachment.search(domain)
        with self.assertRaises(AccessError):
            attachment.with_user(admin).write({'datas': base64.b64encode(b'%PDF-1.4 another file')})
        with self.assertRaises(AccessError):
            attachment.with_user(admin).unlink()
        self.assertEqual(Attachment.search(domain), attachment)

    # ---------------- the requests and their proof ----------------
    def test_proof_cannot_be_written_by_hand(self):
        doc = self._make_doc()
        self._circulate(doc)
        ack = self._ack_of(doc, self.alice)
        Ack = self.env['policy.acknowledgement']
        for user in (self.hr_user, self.hr_manager):
            for vals in ({'state': 'acknowledged'}, {'state': 'exempted'}, {'acknowledged_on': '2026-01-01 10:00:00'},
                         {'ack_ip': '10.9.8.7'}, {'ack_user_agent': 'typed'}, {'ack_comment': 'typed'},
                         {'ack_user_id': user.id}, {'ack_channel': 'web'}, {'ack_file_checksum': 'abc'},
                         {'token': 'x' * 40}, {'partner_id': user.partner_id.id}, {'employee_id': self.bob.id},
                         {'document_id': doc.id}, {'viewed_on': '2026-01-01 10:00:00'}, {'reminder_count': 0},
                         {'exempt_reason': 'typed'}, {'closure_note': 'typed'}):
                with self.assertRaises(AccessError, msg=str(vals)):
                    ack.with_user(user).write(vals)
            with self.assertRaises(AccessError):
                Ack.with_user(user).create({'document_id': doc.id, 'employee_id': self.dave.id})
            with self.assertRaises(UserError):
                ack.with_user(user).with_context(policy_force_unlink=True).unlink()
            # through the document as well
            with self.assertRaises(UserError):
                doc.with_user(user).write({'ack_ids': [(1, ack.id, {'ack_comment': 'typed'})]})
            with self.assertRaises(UserError):
                doc.with_user(user).write({'ack_ids': [(0, 0, {'employee_id': self.dave.id, 'state': 'acknowledged'})]})
            with self.assertRaises(UserError):
                doc.with_user(user).write({'ack_ids': [(2, ack.id)]})
        self.assertIn(ack.state, ('pending', 'notified'))
        self.assertFalse(ack.acknowledged_on)
        self.assertTrue(ack.exists())
        # HR still moves the due date of an open request
        ack.with_user(self.hr_user).write({'due_date': '2031-01-31'})
        self.assertEqual(str(ack.due_date), '2031-01-31')
        # the employee acknowledges through the app, then nothing can be re-dated
        ack.with_user(self.alice_user)._do_acknowledge(comment='Read it', ip='10.0.0.5', user_agent='Test browser')
        self.assertEqual(ack.state, 'acknowledged')
        when = ack.acknowledged_on
        for vals in ({'acknowledged_on': '2020-01-01 00:00:00'}, {'state': 'pending'}, {'ack_ip': '1.1.1.1'}):
            with self.assertRaises(AccessError):
                ack.with_user(self.hr_manager).write(vals)
        with self.assertRaises(UserError):
            ack.with_user(self.hr_user).write({'due_date': '2031-02-28'})
        self.assertEqual((ack.acknowledged_on, ack.ack_ip, ack.state), (when, '10.0.0.5', 'acknowledged'))
        # exempting is done with the button and its reason, and still works
        bob_ack = self._ack_of(doc, self.bob)
        bob_ack.with_user(self.hr_user)._do_exempt('On long leave')
        self.assertEqual(bob_ack.state, 'exempted')

    def test_delivery_log_is_written_by_the_system_only(self):
        doc = self._make_doc()
        self._circulate(doc)
        log = doc.log_ids[:1]
        self.assertTrue(log)
        Log = self.env['policy.notification.log']
        for user in (self.hr_user, self.hr_manager):
            with self.assertRaises(AccessError):
                log.with_user(user).write({'state': 'sent', 'note': 'typed'})
            with self.assertRaises(AccessError):
                log.with_user(user).unlink()
            with self.assertRaises(AccessError):
                Log.with_user(user).create({'acknowledgement_id': doc.ack_ids[0].id, 'kind': 'initial',
                                            'channel': 'email', 'state': 'sent', 'recipient': 'typed@example.com'})
        self.assertTrue(log.exists())

    # ---------------- who reads what ----------------
    def test_register_is_for_hr_only(self):
        doc = self._make_doc()
        self._circulate(doc)
        Report = self.env['ir.actions.report']
        # Alice received the document and reads it, yet the register (every name, time and network address) is not hers
        doc.with_user(self.alice_user).read(['title'])
        for user in (self.alice_user, self.carol_user, self.dave_user):
            with self.assertRaises(AccessError):
                Report.with_user(user)._render_qweb_html(REGISTER, doc.ids)
        for user in (self.hr_user, self.hr_manager):
            html = str(Report.with_user(user)._render_qweb_html(REGISTER, doc.ids)[0])
            self.assertIn('Alice Ops', html)
            self.assertIn('Bob Plant', html)
        action = self.env.ref('hr_policy_circular.action_report_policy_register')
        self.assertIn(self.env.ref('hr_policy_circular.group_policy_officer'), action.group_ids)

    def test_comment_stays_on_the_request(self):
        doc = self._make_doc()
        self._circulate(doc)
        ack = self._ack_of(doc, self.alice)
        ack.with_user(self.alice_user)._do_acknowledge(comment='I do not agree with clause 4')
        self.assertEqual(ack.ack_comment, 'I do not agree with clause 4')
        self.assertTrue(ack.message_ids.filtered(lambda m: 'clause 4' in (m.body or '')))
        # every recipient can read the document's own notes, so a colleague's comment is not copied there
        self.assertFalse(doc.message_ids.filtered(lambda m: 'clause 4' in (m.body or '')))
        html = str(self.env['ir.actions.report'].with_user(self.hr_user)._render_qweb_html(REGISTER, doc.ids)[0])
        self.assertIn('clause 4', html)

    # ---------------- people who have left ----------------
    def test_a_leaver_is_not_chased(self):
        doc = self._make_doc(reminder_first_days=0, escalation_days=0)
        self._circulate(doc)
        alice_ack, bob_ack = self._ack_of(doc, self.alice), self._ack_of(doc, self.bob)
        self.bob.active = False
        today = fields.Date.context_today(doc)
        (alice_ack | bob_ack).sudo().write({'due_date': today - timedelta(days=3)})
        Ack = self.env['policy.acknowledgement'].sudo()
        Ack._cron_mark_overdue(self.company, today)
        reminded = Ack._cron_reminders(self.company, today + timedelta(days=1))
        self.assertIn(alice_ack, reminded)
        self.assertNotIn(bob_ack, reminded)
        self.assertEqual((alice_ack.reminder_count, bob_ack.reminder_count), (1, 0))
        Ack._cron_escalations(self.company, today + timedelta(days=1))
        self.assertTrue(alice_ack.escalated_on)
        self.assertFalse(bob_ack.escalated_on)
        # the request itself stays open, for HR to exempt with a reason
        self.assertEqual(bob_ack.state, 'overdue')
        bob_ack.with_user(self.hr_user)._do_exempt('Left the company')
        self.assertEqual(bob_ack.state, 'exempted')
