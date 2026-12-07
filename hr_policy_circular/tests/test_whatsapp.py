# -*- coding: utf-8 -*-
"""WhatsApp channel: runs only where the WhatsApp app (Enterprise) is installed."""
from odoo.tests import tagged

from .common import PolicyCommon

try:
    from odoo.addons.whatsapp.tests.common import MockOutgoingWhatsApp
except ImportError:  # Community: no WhatsApp app in the addons path
    MockOutgoingWhatsApp = object


@tagged('post_install', '-at_install')
class TestPolicyWhatsApp(PolicyCommon, MockOutgoingWhatsApp):

    def setUp(self):
        super().setUp()
        if MockOutgoingWhatsApp is object or not self.env['policy.acknowledgement']._whatsapp_installed():
            self.skipTest("WhatsApp app not installed")

    def test_hr_officer_circulates_with_whatsapp_on(self):
        # the first circulation creates the WhatsApp templates as the HR Officer (not an administrator)
        self.company.policy_channel_whatsapp = True
        self.assertFalse(self.env.ref('hr_policy_circular.wa_template_policy_request', raise_if_not_found=False))
        doc = self._make_doc(department_ids=[(5, 0, 0)], employee_ids=[(6, 0, [self.bob.id])])
        self._circulate(doc)
        ack = self._ack_of(doc, self.bob)
        self.assertEqual(ack.state, 'notified', "the email went out")
        self.assertTrue(self.env.ref('hr_policy_circular.wa_template_policy_request', raise_if_not_found=False))
        wa_log = ack.log_ids.filtered(lambda l: l.channel == 'whatsapp')
        self.assertEqual(wa_log.state, 'skipped', "the new template still waits for Meta's approval")

    def test_code_by_whatsapp_never_in_the_chatter(self):
        account = self.env['whatsapp.account'].sudo().create({
            'name': 'Policy test account', 'account_uid': 'pc_acc', 'app_secret': 'pc_secret',
            'app_uid': 'pc_app', 'phone_uid': 'pc_phone', 'token': 'pc_token',
            'notify_user_ids': [(6, 0, self.hr_manager.ids)]})
        doc = self._make_doc(department_ids=[(5, 0, 0)], employee_ids=[(6, 0, [self.bob.id])])
        self._circulate(doc)
        ack = self._ack_of(doc, self.bob)
        template = ack._get_or_create_wa_template('otp')
        template.sudo().write({'status': 'approved', 'wa_account_id': account.id})
        with self.mockWhatsappGateway():
            self.assertTrue(ack._send_whatsapp('otp', code='482913'))
        log = ack.log_ids.filtered(lambda l: l.kind == 'otp' and l.channel == 'whatsapp')
        self.assertEqual(log.state, 'sent')
        # sent with the code, but HR and the managers who read the request's chatter never see it
        self.assertFalse([m for m in ack.sudo().message_ids if '482913' in (m.body or '')])
        self.assertTrue([m for m in ack.sudo().message_ids if 'One-time code sent by WhatsApp' in (m.body or '')])
