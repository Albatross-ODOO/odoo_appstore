# -*- coding: utf-8 -*-
"""E-signature method: runs only where the Sign app (Enterprise) is installed."""
from odoo.tests import tagged

from .common import PolicyCommon

OPEN = ('pending', 'notified', 'viewed', 'overdue')


@tagged('post_install', '-at_install')
class TestPolicySign(PolicyCommon):

    def setUp(self):
        super().setUp()
        if not self.env['policy.acknowledgement']._sign_installed():
            self.skipTest("Sign app not installed")

    def test_method_asked_and_requests_created(self):
        self.company.policy_default_method = 'esign'
        doc = self._make_doc(employee_ids=[(6, 0, [self.dave.id])])
        self.assertTrue(doc.sign_available)
        action = doc.with_user(self.hr_user).action_open_circulate_wizard()
        wizard = self.env['policy.circulate.wizard'].with_user(self.hr_user).with_context(action['context']).create({})
        self.assertTrue(wizard.sign_available)
        self.assertEqual(wizard.validation_method, 'esign')
        self.assertEqual(wizard.no_email_count, 1)  # Dave
        wizard.action_confirm()
        self.assertEqual(doc.validation_method, 'esign')
        self.assertTrue(doc.sign_template_ref)
        template = self.env['sign.template'].sudo().browse(doc.sign_template_ref)
        self.assertTrue(template.exists())
        items = template.sign_item_ids
        self.assertEqual(len(items), 3)
        ref = self.env.ref
        self.assertEqual(items.type_id, ref('sign.sign_item_type_signature') | ref('sign.sign_item_type_name')
                         | ref('sign.sign_item_type_date'))
        # in this release the Date field is a text item that Sign fills with the day of signing
        self.assertEqual(set(items.type_id.mapped('item_type')), {'signature', 'text'})
        alice_ack = self._ack_of(doc, self.alice)
        bob_ack = self._ack_of(doc, self.bob)
        dave_ack = self._ack_of(doc, self.dave)
        self.assertTrue(alice_ack.sign_request_ref and alice_ack.sign_request_item_ref)
        self.assertTrue(bob_ack.sign_request_ref, "work contact created from the work email")
        self.assertFalse(dave_ack.sign_request_ref)
        self.assertIn('email', dave_ack.sign_error)
        self.assertEqual(doc.sign_error_count, 1)
        request = self.env['sign.request'].sudo().browse(alice_ack.sign_request_ref)
        self.assertEqual(request.state, 'sent')
        self.assertFalse(request.reminder_enabled)
        self.assertEqual(request.request_item_ids.partner_id, self.alice_user.partner_id)
        self.assertEqual(request.reference_doc, alice_ack, "linked so Sign attaches the signed copy to the request")
        self.assertNotIn(self.alice_user.partner_id, request.message_partner_ids, "no Sign follower mails")
        link = alice_ack._sign_link()
        self.assertTrue(link.startswith('/sign/document/%d/' % request.id))
        # the tick path is refused for an e-signature document
        with self.assertRaises(Exception):
            alice_ack._do_acknowledge(ack_user=self.alice_user)
        # Dave gets an email later: retry creates his request
        self.dave.work_email = 'dave@example.com'
        doc.with_user(self.hr_user).action_retry_sign_requests()
        self.assertTrue(dave_ack.sign_request_ref)
        self.assertFalse(dave_ack.sign_error)

    def test_signed_request_marks_acknowledged_with_signed_copy(self):
        doc = self._make_doc()
        self._circulate(doc, validation_method='esign')
        alice_ack = self._ack_of(doc, self.alice)
        request = self.env['sign.request'].sudo().browse(alice_ack.sign_request_ref)
        item = request.request_item_ids
        # Simulate Sign's completion: item completed, request signed, completed documents generated.
        item.sudo().write({'state': 'completed'})
        request.sudo().write({'state': 'signed'})
        attachment = self.env['ir.attachment'].sudo().create({
            'name': 'signed_leave_policy.pdf', 'raw': b'%PDF-1.4 signed', 'mimetype': 'application/pdf'})
        request.sudo().write({'completed_document_attachment_ids': [(6, 0, [attachment.id])]})
        log = self.env['sign.log'].sudo().create({
            'sign_request_id': request.id, 'sign_request_item_id': item.id, 'action': 'sign',
            'ip': '10.0.0.7', 'partner_id': self.alice_user.partner_id.id, 'request_state': 'sent',
        })
        self.env['policy.acknowledgement'].sudo()._cron_sign_sync()
        self.assertEqual(alice_ack.state, 'acknowledged')
        self.assertEqual(alice_ack.ack_channel, 'sign')
        # Sign fills the log's network address itself (from the request); the acknowledgement copies it
        self.assertEqual(alice_ack.ack_ip, log.ip)
        self.assertEqual(alice_ack.acknowledged_on, log.log_date)
        self.assertTrue(alice_ack.signed_document_id)
        self.assertEqual(alice_ack.signed_document_id.res_model, 'policy.acknowledgement')
        self.assertEqual(alice_ack.signed_document_id.res_id, alice_ack.id)
        self.assertEqual(alice_ack.ack_file_checksum, doc.pdf_checksum)

    def test_signature_completion_is_caught_at_once(self):
        """Sign attaches the signed copy to the linked record inside its own _sign(): that attachment
        marks the acknowledgement at the same moment, without the hourly job."""
        doc = self._make_doc()
        self._circulate(doc, validation_method='esign')
        alice_ack = self._ack_of(doc, self.alice)
        request = self.env['sign.request'].sudo().browse(alice_ack.sign_request_ref)
        item = request.request_item_ids
        item.sudo().write({'state': 'completed'})
        request.sudo().write({'state': 'signed'})
        signed_pdf = self.env['ir.attachment'].sudo().create({
            'name': 'leave_policy.pdf', 'raw': b'%PDF-1.4 signed by alice', 'mimetype': 'application/pdf'})
        certificate = self.env['ir.attachment'].sudo().create({
            'name': 'Certificate.pdf', 'raw': b'%PDF-1.4 certificate', 'mimetype': 'application/pdf'})
        request.sudo().write({'completed_document_attachment_ids': [(6, 0, [certificate.id, signed_pdf.id])]})
        self.assertEqual(alice_ack.state, 'notified')
        # what sign.request._sign() does for a reference_doc that is a mail thread:
        self.env['ir.attachment'].with_context(no_document=True).create({
            'name': 'leave_policy.pdf', 'raw': b'%PDF-1.4 signed by alice', 'type': 'binary',
            'res_model': alice_ack._name, 'res_id': alice_ack.id})
        self.assertEqual(alice_ack.state, 'acknowledged')
        self.assertEqual(alice_ack.ack_channel, 'sign')
        attachments = self.env['ir.attachment'].sudo().search([('res_model', '=', alice_ack._name), ('res_id', '=', alice_ack.id)])
        self.assertEqual(sorted(attachments.mapped('name')), ['Certificate.pdf', 'leave_policy.pdf'], "no duplicate signed copy")
        self.assertEqual(alice_ack.signed_document_id.name, 'leave_policy.pdf')
        logged = alice_ack.message_ids.filtered(lambda m: 'Acknowledged by' in (m.body or ''))
        self.assertEqual(len(logged), 1, "the acknowledgement is logged once, also when the certificate is copied")
        # a later attachment (e.g. HR uploads a note) changes nothing
        self.env['ir.attachment'].create({'name': 'note.txt', 'raw': b'hello', 'res_model': alice_ack._name, 'res_id': alice_ack.id})
        self.assertEqual(alice_ack.state, 'acknowledged')

    def test_exempt_and_force_close_cancel_requests(self):
        doc = self._make_doc()
        self._circulate(doc, validation_method='esign')
        bob_ack = self._ack_of(doc, self.bob)
        request = self.env['sign.request'].sudo().browse(bob_ack.sign_request_ref)
        bob_ack.with_user(self.hr_user)._do_exempt('Left the company')
        self.assertEqual(request.state, 'canceled')
        alice_ack = self._ack_of(doc, self.alice)
        alice_request = self.env['sign.request'].sudo().browse(alice_ack.sign_request_ref)
        wiz = self.env['policy.close.wizard'].with_user(self.hr_manager).create(
            {'document_id': doc.id, 'mode': 'force_close', 'reason': 'Deadline'})
        wiz.action_confirm()
        self.assertEqual(alice_request.state, 'canceled')
        self.assertEqual(alice_ack.state, 'not_acknowledged')

    def test_community_behaviour_when_method_forced(self):
        # Even with Sign installed, a company default of tick keeps everything on the tick path.
        self.company.policy_default_method = 'tick'
        doc = self._make_doc()
        self._circulate(doc)
        self.assertEqual(doc.validation_method, 'tick')
        self.assertFalse(doc.sign_template_ref)
        self.assertFalse(any(doc.ack_ids.mapped('sign_request_ref')))
